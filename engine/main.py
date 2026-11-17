"""Nixo Engine main application.

Wires together: config, store, security, supervisor, adapters, pipeline, API.
DRY-RUN by default. No order_send in DRY-RUN.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from pathlib import Path
from typing import Optional

from engine.adapters.execution.fake import FakeAdapter
from engine.api.app import create_app as create_api_app
from engine.audit import AuditLogger
from engine.core.clock import now_unix
from engine.core.config import ConfigManager, DictConfigLayer, SettingSchema
from engine.core.events import EventBus
from engine.core.errors import NixoError
from engine.hub import FakeHub
from engine.pipeline.base import Classification, Decision, ParsedSignal, PipelineResult
from engine.pipeline.classify import classify_message, RepostTracker
from engine.pipeline.dedupe import DedupeStore
from engine.pipeline.execute import ExecutionMode, Executor
from engine.pipeline.expiry import is_expired
from engine.pipeline.parse import ParseContext, parse_signal
from engine.pipeline.risk import SizingMethod, compute_lots
from engine.pipeline.validate import validate_geometry, validate_stop_distance
from engine.security import AuthManager, SecretStore
from engine.store.db import Database, MigrationRunner, Repositories
from engine.supervisor.service import Service, Supervisor
from engine.trading.limits import LimitConfig, LimitManager
from engine.trading.position_manager import PositionManager
from engine.trading.roulette import AccountRouletteTrigger, RouletteConfig, RouletteManager

log = logging.getLogger("nixo.engine")


class NixoEngine:
    """Main engine application."""

    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.db_path = self.data_dir / "nixo_engine.db"
        self.db = Database(self.db_path)
        self.repos = Repositories(self.db)
        self.migration_runner = MigrationRunner(self.db)

        self.event_bus = EventBus()
        self.secret_store = SecretStore()
        self.auth_manager = AuthManager(self.secret_store)
        self.audit = AuditLogger(self.db)
        self.hub = FakeHub()
        self.supervisor = Supervisor()

        self.config = ConfigManager()
        self._register_default_settings()

        self.adapter: Optional[FakeAdapter] = None
        self.executor: Optional[Executor] = None
        self.position_manager: Optional[PositionManager] = None
        self.limit_manager: Optional[LimitManager] = None
        self.roulette_manager: Optional[RouletteManager] = None

        self._started = False

    def _register_default_settings(self) -> None:
        defaults = [
            SettingSchema("engine.mode", {"type": "string", "enum": ["dry_run", "demo", "real"]}, "dry_run",
                          "Execution mode: dry_run/demo/real", requires_restart=True, category="engine", sensitive=False),
            SettingSchema("engine.magic", {"type": "integer", "minimum": 1}, 20260000,
                          "MT5 magic number for engine orders", category="engine"),
            SettingSchema("trading.sizing_method", {"type": "string", "enum": ["percent_risk", "fixed_cash", "fixed_lot"]},
                          "percent_risk", "Sizing method", category="trading"),
            SettingSchema("trading.base_risk_pct", {"type": "number", "minimum": 0}, 0.5,
                          "Base risk percent per order set", category="trading"),
            SettingSchema("trading.default_stop_distance_xauusd", {"type": "number", "minimum": 0}, 0.0,
                          "Default stop distance for XAUUSD (price units)", category="trading"),
            SettingSchema("trading.max_open_positions", {"type": "integer", "minimum": 0}, 50,
                          "Max open positions", category="limits"),
            SettingSchema("trading.max_open_risk_pct", {"type": "number", "minimum": 0}, 5.0,
                          "Max open risk percent", category="limits"),
            SettingSchema("trading.max_daily_loss_pct", {"type": "number", "minimum": 0}, 2.0,
                          "Max daily loss percent", category="limits"),
            SettingSchema("telegram.signal_validity_seconds", {"type": "integer", "minimum": 1}, 180,
                          "Signal validity window in seconds", category="telegram"),
            SettingSchema("telegram.api_id", {"type": "string"}, "", "Telegram API ID", category="telegram", sensitive=True),
            SettingSchema("telegram.api_hash", {"type": "string"}, "", "Telegram API hash", category="telegram", sensitive=True),
            SettingSchema("security.require_auth", {"type": "boolean"}, True, "Require API authentication", category="security"),
        ]
        self.config.register_many(defaults)
        # Add runtime layer on top of defaults
        self.config.add_layer(DictConfigLayer())

    async def start(self) -> None:
        if self._started:
            return
        # Run migrations (with backup before migrate)
        self.migration_runner.migrate()

        # First-run import of legacy config
        await self._import_legacy_config()

        # Start event bus
        self.event_bus.start()

        # Start FakeAdapter (DRY-RUN)
        self.adapter = FakeAdapter()
        await self.adapter.start()

        # Create executor
        mode = self.config.get("engine.mode")
        magic = self.config.get("engine.magic")
        self.executor = Executor(self.adapter, mode=mode, magic=magic)

        # Trading managers (DRY-RUN by default, read-only API snapshots available)
        self.position_manager = PositionManager(
            self.adapter, magic=magic, dry_run=True, repos=self.repos
        )
        self.position_manager.restore_from_db()

        self.limit_manager = LimitManager(
            LimitConfig(
                max_positions=int(self.config.get("trading.max_open_positions")),
                max_open_risk_pct=float(self.config.get("trading.max_open_risk_pct")),
                max_daily_loss_pct=float(self.config.get("trading.max_daily_loss_pct")),
            ),
            self.db,
        )

        self.roulette_manager = RouletteManager(
            self.db,
            RouletteConfig(base_risk_pct=float(self.config.get("trading.base_risk_pct"))),
            AccountRouletteTrigger(),
        )
        self.roulette_manager.restore_from_db()

        # Register services
        self.supervisor.register(Service("execution_adapter"))
        await self.supervisor.start_all()

        self._started = True
        log.info("Nixo Engine started in mode=%s", mode)

    async def stop(self) -> None:
        if self.executor:
            self.executor = None
        if self.adapter:
            await self.adapter.stop()
        await self.supervisor.stop_all()
        self.event_bus.stop()
        self.db.close()
        self._started = False
        log.info("Nixo Engine stopped")

    async def _import_legacy_config(self) -> None:
        """Import config/sources.json and bridge_state.json on first run."""
        sources_path = Path("config/sources.json")
        if sources_path.exists():
            import json
            cfg = json.loads(sources_path.read_text(encoding="utf-8"))
            for src in cfg.get("sources", []):
                self.repos.upsert_source(src)
            log.info("Imported %d sources from config/sources.json", len(cfg.get("sources", [])))
        # bridge_state.json import (dedupe seed)
        state_path = Path("bridge/bridge_state.json")
        if state_path.exists():
            log.info("bridge_state.json found; dedupe state will be seeded on signal processing")

    async def process_signal(
        self,
        source_id: str,
        source_alias: str,
        raw_text: str,
        received_at: int,
        message_age_seconds: Optional[int] = None,
        is_forward: bool = False,
        is_reply: bool = False,
        is_edit: bool = False,
    ) -> PipelineResult:
        """Run a raw message through the full pipeline."""
        source = self.repos.get_source(source_id)
        if source is None:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.UNKNOWN,
                decision=Decision.REJECT,
                reason="source not configured",
            )

        validity = int(source.get("signal_validity_seconds", 180)) or self.config.get("telegram.signal_validity_seconds")

        # 1. Classify
        classification = classify_message(
            raw_text,
            is_forward=is_forward,
            is_reply=is_reply,
            is_edit=is_edit,
            message_age_seconds=message_age_seconds,
            signal_validity_seconds=validity,
        )

        if classification.classification != Classification.SIGNAL:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=classification.classification,
                decision=Decision.REJECT,
                reason=classification.reason,
            )

        # 2. Expiry check
        if is_expired(received_at, validity):
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.EXPIRE,
                reason="signal past validity window",
            )

        # 3. Parse
        default_sl_distance = source.get("default_sl_distance")
        if default_sl_distance is None:
            default_sl_distance = self.config.get("trading.default_stop_distance_xauusd")

        context = ParseContext(
            source=dict(source),
            default_sl_distance=default_sl_distance,
        )
        parsed = parse_signal(raw_text, context)
        if parsed is None:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason="failed to parse signal (missing SL/TP, bad geometry, unknown symbol)",
            )

        # 4. Validate geometry
        geo = validate_geometry(parsed, parsed.side)
        if not geo.valid:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason=geo.reason,
            )

        # 5. Validate stop distance
        entry = parsed.entry if parsed.entry > 0 else 4050.0  # fallback tick mid
        min_dist = self.config.get("trading.default_stop_distance_xauusd") * 0.1
        max_dist = self.config.get("trading.default_stop_distance_xauusd") * 10.0 if self.config.get("trading.default_stop_distance_xauusd") > 0 else 0.0
        sd = validate_stop_distance(parsed, entry, min_dist, max_dist)
        if not sd.valid and parsed.sl > 0:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason=sd.reason,
            )

        # 6. Dedupe
        dedupe = DedupeStore(self.db)
        ext_msg_id = f"msg:{received_at}"
        if dedupe.is_processed(source_id, ext_msg_id):
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.DUPLICATE,
                reason="duplicate signal id",
            )

        # 7. Risk sizing
        method = self.config.get("trading.sizing_method")
        risk_pct = self.config.get("trading.base_risk_pct")
        account = await self.adapter.account_info()
        equity = account.equity

        stop_distance = abs(entry - parsed.sl) if parsed.sl > 0 else (default_sl_distance or 10.0)
        try:
            sizing = compute_lots(
                method=method,
                equity=equity,
                risk_pct=risk_pct,
                risk_cash=0.0,
                fixed_lot=0.01,
                stop_distance=stop_distance,
                tick_value=1.0,
                tick_size=0.01,
                volume_min=0.01,
                volume_max=1000.0,
                volume_step=0.01,
            )
        except Exception as exc:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.FAIL,
                reason=f"sizing failed: {exc}",
            )

        # 8. Execute (DRY-RUN: order_check only)
        signal_id = f"sig:{source_id}:{received_at}"
        parsed.signal_id = signal_id  # type: ignore[attr-defined]

        results = await self.executor.execute_signal(
            parsed, source_id, source_alias, account,
            symbol_info=None,  # will be fetched inside
            lots=sizing.lots,
            count=1,
        )

        # Mark dedupe
        dedupe.mark_processed(source_id, ext_msg_id, f"evt:{_secrets_token()}")

        decision = Decision.ACCEPT if results and results[0].success else Decision.REJECT
        return PipelineResult(
            signal_id=signal_id,
            source_id=source_id,
            classification=Classification.SIGNAL,
            decision=decision,
            reason="executed" if decision == Decision.ACCEPT else "rejected by adapter",
            parsed=parsed,
            default_stop_applied=bool(context.default_sl_distance and parsed.sl > 0),
            orders=[str(r.ticket) for r in results if r.ticket],
        )

    def health(self) -> dict:
        return {
            "engine": "running" if self._started else "stopped",
            "mode": self.config.get("engine.mode"),
            "adapter": self.adapter.state.value if self.adapter else "stopped",
            "db": str(self.db_path),
        }


def _secrets_token() -> str:
    return secrets.token_hex(8)


def run_api(
    host: str = "127.0.0.1",
    port: int = 8765,
    data_dir: str | Path | None = None,
) -> None:
    """Run local read-only API/UI server (DRY-RUN). No order_send."""
    import uvicorn

    async def _serve() -> None:
        base = Path(data_dir) if data_dir is not None else (Path(__file__).resolve().parent.parent / "data")
        engine = NixoEngine(base)
        await engine.start()
        app = create_api_app(
            auth_manager=engine.auth_manager,
            secret_store=engine.secret_store,
            event_bus=engine.event_bus,
            supervisor=engine.supervisor,
            engine=engine,
        )
        config = uvicorn.Config(app, host=host, port=port, log_level="info")
        server = uvicorn.Server(config)
        try:
            await server.serve()
        finally:
            await engine.stop()

    asyncio.run(_serve())


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Nixo Engine (DRY-RUN)")
    parser.add_argument("--serve", action="store_true", help="Run local read-only API/UI server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--data-dir", default=None, help="Data directory for engine DB/state")
    args = parser.parse_args()
    if args.serve:
        run_api(host=args.host, port=args.port, data_dir=args.data_dir)

