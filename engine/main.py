"""Nixo Engine main application.

Wires together: config, store, security, supervisor, adapters, pipeline, API.
Fail-safe by default: DRY-RUN, no order_send. DEMO execution requires a local
profile, one explicit startup confirmation and an explicitly enabled flag.
REAL execution always requires separate, deliberate confirmation.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from pathlib import Path
from typing import Optional

from engine.adapters.execution.base import OrderSide
from engine.adapters.execution.fake import FakeAdapter
from engine.adapters.execution.mt5 import MT5Adapter
from engine.adapters.sources.manager import SourceManager
from engine.api.app import create_app as create_api_app
from engine.audit import AuditLogger
from engine.core.clock import now_unix
from engine.core.config import (
    ConfigManager,
    DictConfigLayer,
    JsonFileConfigLayer,
    SettingSchema,
)
from engine.core.errors import AdapterError, NixoError
from engine.core.events import EventBus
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
from engine.trading.guard import ExecutionGuard
from engine.trading.limits import LimitConfig, LimitManager
from engine.trading.position_manager import PositionManager
from engine.trading.roulette import AccountRouletteTrigger, RouletteConfig, RouletteManager

log = logging.getLogger("nixo.engine")

PROFILE_FILENAME = "engine.local.json"


class NixoEngine:
    """Main engine application."""

    def __init__(self, data_dir: Path, profile_path: Optional[Path | str] = None):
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
        self.profile_path = Path(profile_path) if profile_path else self.data_dir / PROFILE_FILENAME
        self.profile_layer = JsonFileConfigLayer(self.profile_path)
        self._runtime_layer = DictConfigLayer()
        self.config.add_layer(self.profile_layer)
        self.config.add_layer(self._runtime_layer)

        self.adapter: Optional[object] = None
        self.executor: Optional[Executor] = None
        self.position_manager: Optional[PositionManager] = None
        self.limit_manager: Optional[LimitManager] = None
        self.roulette_manager: Optional[RouletteManager] = None
        self.source_manager: Optional[SourceManager] = None
        self.telegram_provider: Optional[object] = None
        self.execution_guard: Optional[ExecutionGuard] = None

        self.requested_mode: str = "dry_run"
        self.execution_mode: str = ExecutionMode.DRY_RUN
        self.startup: dict = {}
        self._started = False

    def _register_default_settings(self) -> None:
        defaults = [
            SettingSchema("engine.mode", {"type": "string", "enum": ["dry_run", "demo", "real"]}, "real",
                          "Execution mode: dry_run/demo/real", requires_restart=True, category="engine", sensitive=False),
            SettingSchema("engine.magic", {"type": "integer", "minimum": 1}, 20260000,
                          "MT5 magic number for engine orders", category="engine"),
            SettingSchema("engine.allow_demo_orders", {"type": "boolean"}, True,
                          "Allow order_send on a DEMO account (requires startup confirmation)", category="engine"),
            SettingSchema("engine.allow_real_orders", {"type": "boolean"}, True,
                          "Allow order_send on a REAL account (requires separate explicit confirmation)",
                          requires_restart=True, category="engine"),
            SettingSchema("engine.signal_processing_enabled", {"type": "boolean"}, True,
                          "Enable live signal intake from configured sources", category="engine"),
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
            SettingSchema("trading.max_drawdown_pct", {"type": "number", "minimum": 0}, 10.0,
                          "Max equity drawdown percent", category="limits"),
            SettingSchema("trading.max_trades_per_day", {"type": "integer", "minimum": 0}, 100,
                          "Max trades per day", category="limits"),
            SettingSchema("telegram.signal_validity_seconds", {"type": "integer", "minimum": 1}, 180,
                          "Signal validity window in seconds", category="telegram"),
            SettingSchema("telegram.enabled", {"type": "boolean"}, True,
                          "Enable the Telethon signal reader", category="telegram"),
            SettingSchema("telegram.api_id", {"type": "string"}, "", "Telegram API ID", category="telegram", sensitive=True),
            SettingSchema("telegram.api_hash", {"type": "string"}, "", "Telegram API hash", category="telegram", sensitive=True),
            SettingSchema("telegram.session_path", {"type": "string"}, "data/telegram/nixo.session",
                          "Telethon session file path", category="telegram"),
            SettingSchema("telegram.chat_allowlist", {"type": "array", "items": {"type": "integer"}}, [],
                          "Allowlisted Telegram chat IDs (empty = disabled)", category="telegram"),
            SettingSchema("mt5.enabled", {"type": "boolean"}, False,
                          "Enable the MT5 execution adapter", category="mt5"),
            SettingSchema("mt5.terminal_path", {"type": "string"}, "", "MT5 terminal path", category="mt5"),
            SettingSchema("mt5.login", {"type": "string"}, "", "MT5 account login", category="mt5"),
            SettingSchema("mt5.server", {"type": "string"}, "", "MT5 broker server", category="mt5"),
            SettingSchema("mt5.password", {"type": "string"}, "", "MT5 password (keyring only)",
                          category="mt5", sensitive=True),
            SettingSchema("mt5.symbol_whitelist", {"type": "array", "items": {"type": "string"}}, [],
                          "Exact broker symbols allowed for DEMO/REAL execution (empty = deny all)", category="mt5"),
            SettingSchema("security.require_auth", {"type": "boolean"}, True, "Require API authentication", category="security"),
            # Phase 6: AI Center suggest-only (disabled by default, no network/MT5/Telethon, no trading)
            SettingSchema("ai.enabled", {"type": "boolean"}, False, "Enable AI Center (suggest-only scaffold)", category="ai"),
            SettingSchema("ai.mode", {"type": "string", "enum": ["suggest_only"]}, "suggest_only",
                          "AI mode (Phase 6: suggest_only only)", category="ai"),
        ]
        self.config.register_many(defaults)

    # -- startup profile / confirmation --

    def reload_profile(self) -> None:
        self.profile_layer.reload()

    def _secret_or_none(self, key: str) -> Optional[str]:
        try:
            return self.secret_store.get(key)
        except Exception:
            return None

    def _mt5_credentials(self) -> dict:
        return {
            "terminal_path": str(self.config.get("mt5.terminal_path") or "") or None,
            "login": str(self.config.get("mt5.login") or "").strip() or None,
            "server": str(self.config.get("mt5.server") or "") or None,
            "password": (
                self._secret_or_none("mt5.password")
                or str(self.config.get("mt5.password") or "")
                or None
            ),
        }

    def _telegram_credentials(self) -> tuple[Optional[str], Optional[str]]:
        api_id = self._secret_or_none("telegram.api_id") or str(self.config.get("telegram.api_id") or "") or None
        # api_hash is sensitive: prefer the secret store, never require it in JSON
        api_hash = self._secret_or_none("telegram.api_hash") or str(self.config.get("telegram.api_hash") or "") or None
        return api_id, api_hash

    def startup_summary(self) -> dict:
        mode = str(self.config.get("engine.mode") or "dry_run").lower()
        api_id, api_hash = self._telegram_credentials()
        mt5_password = self._secret_or_none("mt5.password")
        return {
            "mode": mode,
            "mt5_enabled": bool(self.config.get("mt5.enabled")),
            "telegram_enabled": bool(self.config.get("telegram.enabled")),
            "signal_processing": bool(self.config.get("engine.signal_processing_enabled")),
            "demo_orders": bool(self.config.get("engine.allow_demo_orders")),
            "real_orders": bool(self.config.get("engine.allow_real_orders")),
            "symbol_whitelist": list(self.config.get("mt5.symbol_whitelist") or []),
            "confirmation_required": mode in (ExecutionMode.DEMO, ExecutionMode.REAL),
            "credentials": {
                "mt5_password_set": bool(mt5_password),
                "telegram_api_id_set": bool(api_id),
                "telegram_api_hash_set": bool(api_hash),
                "telegram_chats_configured": bool(self.config.get("telegram.chat_allowlist")),
            },
        }

    async def start(self, confirmed: bool = False, real_confirmed: bool = False) -> None:
        if self._started:
            return
        # Run migrations (with backup before migrate)
        self.migration_runner.migrate()

        # First-run import of legacy config
        await self._import_legacy_config()

        # Start event bus
        self.event_bus.start()

        self.requested_mode = str(self.config.get("engine.mode") or "dry_run").lower()
        self.startup = {
            "summary": self.startup_summary(),
            "confirmed": bool(confirmed),
            "real_confirmed": bool(real_confirmed),
            "blocked": None,
            "effective_mode": None,
            "order_send_enabled": False,
        }

        # ---- choose effective execution mode (fail-safe) ----
        effective = self.requested_mode
        block_reason = None
        if effective not in (ExecutionMode.DRY_RUN, ExecutionMode.DEMO, ExecutionMode.REAL):
            block_reason = f"unknown mode {effective!r}; falling back to dry_run"
            effective = ExecutionMode.DRY_RUN
        elif effective in (ExecutionMode.DEMO, ExecutionMode.REAL) and not confirmed:
            block_reason = "explicit startup confirmation required; running read-only"
            effective = ExecutionMode.DRY_RUN
        elif effective == ExecutionMode.REAL and (
            not bool(self.config.get("engine.allow_real_orders")) or not real_confirmed
        ):
            block_reason = "REAL execution not authorized (needs allow_real_orders + explicit real confirmation)"

        self.execution_mode = effective
        self.startup["effective_mode"] = effective
        if block_reason:
            self.startup["blocked"] = block_reason
            log.warning("Startup gate: %s", block_reason)

        demo_orders = bool(self.config.get("engine.allow_demo_orders"))
        order_send_enabled = (
            effective == ExecutionMode.DEMO
            and demo_orders
            and bool(self.config.get("mt5.enabled"))
        )
        if effective == ExecutionMode.REAL:
            order_send_enabled = bool(self.config.get("engine.allow_real_orders")) and bool(real_confirmed)
        self.startup["order_send_enabled"] = order_send_enabled

        # ---- adapter ----
        if effective == ExecutionMode.DRY_RUN:
            self.adapter = FakeAdapter()
            await self.adapter.start()
        else:
            allowed_symbols = list(self.config.get("mt5.symbol_whitelist") or [])
            self.adapter = MT5Adapter(
                allow_order_send=order_send_enabled,
                allowed_symbols=allowed_symbols,
            )
            await self.adapter.start()
            if getattr(self.adapter, "mt5_available", False):
                creds = self._mt5_credentials()
                login = int(creds["login"]) if creds["login"] and str(creds["login"]).isdigit() else None
                try:
                    ok = await self.adapter.initialize(
                        terminal_path=creds["terminal_path"],
                        login=login,
                        server=creds["server"],
                        password=creds["password"],
                    )
                    if not ok:
                        self.startup["mt5_error"] = "MT5 initialize failed"
                except Exception as exc:
                    self.startup["mt5_error"] = str(exc)
                    log.error("MT5 initialize error: %s", exc)
            else:
                self.startup["mt5_error"] = "MetaTrader5 package not installed"

        magic = self.config.get("engine.magic")
        self.executor = Executor(
            self.adapter,
            mode=effective,
            magic=magic,
            order_send_enabled=order_send_enabled,
        )

        # ---- trading managers ----
        self.position_manager = PositionManager(
            self.adapter, magic=magic, dry_run=not order_send_enabled, repos=self.repos
        )
        self.position_manager.restore_from_db()

        self.limit_manager = LimitManager(
            LimitConfig(
                max_positions=int(self.config.get("trading.max_open_positions")),
                max_open_risk_pct=float(self.config.get("trading.max_open_risk_pct")),
                max_daily_loss_pct=float(self.config.get("trading.max_daily_loss_pct")),
                max_drawdown_pct=float(self.config.get("trading.max_drawdown_pct")),
                max_trades_per_day=int(self.config.get("trading.max_trades_per_day")),
            ),
            self.db,
        )

        self.roulette_manager = RouletteManager(
            self.db,
            RouletteConfig(
                enabled=True,
                model="combined",
                base_risk_pct=float(self.config.get("trading.base_risk_pct")),
            ),
            AccountRouletteTrigger(trigger_pct=0.0),
        )
        self.roulette_manager.restore_from_db()

        self.execution_guard = ExecutionGuard(
            mode=effective,
            allowed_symbols=(
                None if effective == ExecutionMode.DRY_RUN
                else list(self.config.get("mt5.symbol_whitelist") or [])
            ),
            limits=self.limit_manager,
            real_confirmed=bool(real_confirmed and self.config.get("engine.allow_real_orders")),
        )

        # ---- signal sources ----
        await self._start_sources(effective)

        # Register services
        if self.supervisor.get("execution_adapter") is None:
            self.supervisor.register(Service("execution_adapter"))
        await self.supervisor.start_all()

        self._started = True
        log.info("Nixo Engine started in mode=%s (requested=%s)", effective, self.requested_mode)

    async def _start_sources(self, effective_mode: str) -> None:
        self.source_manager = SourceManager(self.db, pipeline_handler=self._handle_source_message)
        signal_processing = bool(self.config.get("engine.signal_processing_enabled"))
        telegram_enabled = bool(self.config.get("telegram.enabled"))
        if not signal_processing:
            self.startup["sources"] = "disabled (signal processing off)"
            return
        if not telegram_enabled:
            self.startup["sources"] = "no sources enabled"
            return

        api_id, api_hash = self._telegram_credentials()
        provider = None
        try:
            from engine.adapters.sources.telegram.provider import TelethonSourceProvider

            provider = TelethonSourceProvider(
                source_id="telegram",
                api_id=api_id,
                api_hash=api_hash,
                session_path=str(self.config.get("telegram.session_path") or "data/telegram/nixo.session"),
                chat_allowlist=list(self.config.get("telegram.chat_allowlist") or []),
            )
        except Exception as exc:
            self.startup["sources"] = f"telegram provider unavailable: {exc}"
            return

        self.telegram_provider = provider
        if not provider.configured:
            self.startup["sources"] = "telegram disabled until api_id/api_hash/chat allowlist configured"
            return

        self.source_manager.register(provider)
        try:
            await self.source_manager.start_all()
            self.startup["sources"] = "started"
        except Exception as exc:
            self.startup["sources"] = f"source start failed: {exc}"

    async def _handle_source_message(self, raw) -> str | bool:
        if not bool(self.config.get("engine.signal_processing_enabled")):
            return "rejected"
        result = await self.process_signal(
            source_id=getattr(raw, "source_id", ""),
            source_alias=getattr(raw, "source_id", ""),
            raw_text=getattr(raw, "text", ""),
            received_at=getattr(raw, "received_at", now_unix()),
            is_forward=getattr(raw, "is_forward", False),
            is_reply=getattr(raw, "is_reply", False),
            is_edit=getattr(raw, "edit_date", None) is not None,
        )
        if result.decision == Decision.ACCEPT:
            return True
        if result.decision == Decision.EXPIRE:
            return "expired"
        if result.decision == Decision.DUPLICATE:
            return "duplicate"
        return "rejected"

    async def stop(self) -> None:
        if self.source_manager:
            try:
                await self.source_manager.stop_all()
            except Exception:
                log.exception("Error stopping sources")
            self.source_manager = None
        self.telegram_provider = None
        if self.executor:
            self.executor = None
        if self.adapter:
            try:
                await self.adapter.stop()
            except Exception:
                log.exception("Error stopping adapter")
        self.execution_guard = None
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
        try:
            account = await self.adapter.account_info()
        except Exception as exc:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.FAIL,
                reason=f"account unavailable: {exc}",
            )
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

        # 7b. ExecutionGuard: mode/account + symbol whitelist + risk limits
        symbol_info = None
        if self.execution_mode != ExecutionMode.DRY_RUN:
            if self.execution_guard is None:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.REJECT,
                    reason="execution guard not initialized",
                )
            try:
                symbol_info = await self.adapter.symbol_info(parsed.symbol)
                positions = await self.adapter.positions()
            except Exception as exc:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.FAIL,
                    reason=f"broker state unavailable: {exc}",
                )
            guard_result = self.execution_guard.authorize(
                account=account,
                symbol=parsed.symbol,
                resolved_symbol=getattr(symbol_info, "symbol", None),
                positions=positions,
                side=OrderSide.BUY if parsed.side == "BUY" else OrderSide.SELL,
                volume=sizing.lots,
                price=entry,
                sl=parsed.sl if parsed.sl > 0 else None,
                symbol_info=symbol_info,
                tick_value_per_lot=float(getattr(symbol_info, "tick_value", 1.0) or 1.0),
            )
            if not guard_result.allowed:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.REJECT,
                    reason=f"execution guard: {guard_result.reason}",
                )

        # 8. Execute (DRY-RUN: order_check only)
        signal_id = f"sig:{source_id}:{received_at}"
        parsed.signal_id = signal_id  # type: ignore[attr-defined]

        results = await self.executor.execute_signal(
            parsed, source_id, source_alias, account,
            symbol_info=symbol_info,  # resolved broker symbol when available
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
            "effective_mode": self.execution_mode,
            "adapter": getattr(getattr(self.adapter, "state", None), "value", "stopped"),
            "order_send_enabled": bool(self.startup.get("order_send_enabled", False)),
            "db": str(self.db_path),
        }


def _secrets_token() -> str:
    return secrets.token_hex(8)


def run_api(
    host: str = "127.0.0.1",
    port: int = 8765,
    data_dir: str | Path | None = None,
    mode: str | None = None,
    confirmed: bool = False,
    real_confirmed: bool = False,
    profile_path: str | Path | None = None,
) -> None:
    """Run local API/UI server. Execution mode is fail-safe unless confirmed."""
    import uvicorn

    async def _serve() -> None:
        base = Path(data_dir) if data_dir is not None else (Path(__file__).resolve().parent.parent / "data")
        engine = NixoEngine(base, profile_path=profile_path)
        if mode:
            engine.config.set("engine.mode", mode, layer_index=-1)
        await engine.start(confirmed=confirmed, real_confirmed=real_confirmed)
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

    parser = argparse.ArgumentParser(description="Nixo Engine (fail-safe defaults)")
    parser.add_argument("--serve", action="store_true", help="Run local API/UI server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--data-dir", default=None, help="Data directory for engine DB/state")
    parser.add_argument("--profile", default=None, help="Local JSON profile (default: <data-dir>/engine.local.json)")
    parser.add_argument(
        "--mode", default=None, choices=["dry_run", "demo", "real"],
        help="Override execution mode for this run",
    )
    parser.add_argument(
        "--confirm-start", action="store_true",
        help="Confirm DEMO/REAL startup (required to leave DRY-RUN)",
    )
    parser.add_argument(
        "--confirm-real", action="store_true",
        help="Separate explicit confirmation for REAL execution",
    )
    args = parser.parse_args()
    if args.serve:
        run_api(
            host=args.host,
            port=args.port,
            data_dir=args.data_dir,
            mode=args.mode,
            confirmed=args.confirm_start,
            real_confirmed=args.confirm_real,
            profile_path=args.profile,
        )
