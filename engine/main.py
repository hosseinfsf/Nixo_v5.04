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
from engine.core.errors import AdapterError, ConfigError, NixoError
from engine.core.events import EventBus
from engine.hub import FakeHub
from engine.pipeline.base import Classification, Decision, ParsedSignal, PipelineResult
from engine.pipeline.classify import classify_message, RepostTracker
from engine.pipeline.dedupe import DedupeStore, signal_content_hash
from engine.pipeline.execute import ExecutionMode, Executor
from engine.pipeline.expiry import is_expired
from engine.pipeline.parse import ParseContext, parse_signal
from engine.pipeline.risk import (
    DEFAULT_COMMISSION_PER_LOT,
    DEFAULT_SLIPPAGE_DISTANCE,
    DEFAULT_SPREAD_DISTANCE,
    SizingMethod,
    compute_lots,
)
from engine.pipeline.validate import (
    cost_distance,
    validate_geometry,
    validate_net_rr,
    validate_stop_distance,
)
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

        self.requested_mode: str = self._requested_mode_raw()
        self.execution_mode: str = ExecutionMode.DRY_RUN
        self.startup: dict = {}
        self._started = False

    def _register_default_settings(self) -> None:
        defaults = [
            SettingSchema("engine.mode", {"type": "string", "enum": ["dry_run", "demo", "real"]}, "dry_run",
                          "Execution mode: dry_run/demo/real", requires_restart=True, category="engine", sensitive=False),
            SettingSchema("engine.magic", {"type": "integer", "minimum": 1}, 20260000,
                          "MT5 magic number for engine orders", category="engine"),
            SettingSchema("engine.allow_demo_orders", {"type": "boolean"}, False,
                          "Allow order_send on a DEMO account (requires startup confirmation)", category="engine"),
            SettingSchema("engine.allow_real_orders", {"type": "boolean"}, False,
                          "Allow order_send on a REAL account (requires separate explicit confirmation)",
                          requires_restart=True, category="engine"),
            SettingSchema("engine.signal_processing_enabled", {"type": "boolean"}, True,
                          "Enable live signal intake from configured sources", category="engine"),
            SettingSchema("trading.sizing_method", {"type": "string", "enum": ["percent_risk", "fixed_cash", "fixed_lot"]},
                          "percent_risk", "Sizing method", category="trading"),
            SettingSchema("trading.base_risk_pct", {"type": "number", "minimum": 0, "maximum": 5}, 0.5,
                          "Base risk percent per order set (hard cap 5%)", category="trading"),
            SettingSchema("trading.fixed_cash", {"type": "number", "minimum": 0}, 0.0,
                          "Fixed cash risk per order set (sizing_method=fixed_cash; must be > 0 to use)",
                          category="trading"),
            SettingSchema("trading.fixed_lot", {"type": "number", "minimum": 0}, 0.01,
                          "Fixed lot size (sizing_method=fixed_lot)", category="trading"),
            SettingSchema("trading.commission_per_lot", {"type": "number", "minimum": 0},
                          DEFAULT_COMMISSION_PER_LOT,
                          "Round-trip commission per 1.0 lot, inside the risk cap", category="trading"),
            SettingSchema("trading.spread_distance", {"type": "number", "minimum": 0},
                          DEFAULT_SPREAD_DISTANCE,
                          "Spread approx as price distance, inside the risk cap "
                          "(live spread replaces it when wider)", category="trading"),
            SettingSchema("trading.slippage_distance", {"type": "number", "minimum": 0},
                          DEFAULT_SLIPPAGE_DISTANCE,
                          "Slippage approx as price distance, inside the risk cap", category="trading"),
            SettingSchema("trading.min_net_rr", {"type": "number", "minimum": 0}, 1.0,
                          "Minimum net risk:reward to TP1 after commission/spread/slippage (0 = off)",
                          category="trading"),
            SettingSchema("trading.default_stop_distance_xauusd", {"type": "number", "minimum": 0}, 0.0,
                          "Default stop distance for XAUUSD (price units)", category="trading"),
            SettingSchema("roulette.enabled", {"type": "boolean"}, True,
                          "Enable roulette (volume/order step progression)", category="roulette"),
            SettingSchema("roulette.model", {"type": "string", "enum": ["volume", "order", "combined", "off"]},
                          "volume", "Roulette model (volume = risk ladder)", category="roulette"),
            SettingSchema("roulette.step_size_pct", {"type": "number", "minimum": 0}, 0.5,
                          "Roulette step size percent added per step", category="roulette"),
            SettingSchema("roulette.max_steps", {"type": "integer", "minimum": 1}, 50,
                          "Roulette reset step (win here resets to step 1)", category="roulette"),
            SettingSchema("roulette.reset_after_steps", {"type": "integer", "minimum": 1}, 50,
                          "Reset ladder to base after this many steps", category="roulette"),
            SettingSchema("roulette.max_risk_pct", {"type": "number", "minimum": 0, "maximum": 5}, 2.0,
                          "Roulette risk percent cap (configurable; floor is base risk)",
                          category="roulette"),
            SettingSchema("roulette.volume_step_factor", {"type": "number", "minimum": 0}, 1.0,
                          "Volume multiplier added per step", category="roulette"),
            SettingSchema("roulette.split_risk_across_orders", {"type": "boolean"}, True,
                          "Split risk across roulette orders", category="roulette"),
            SettingSchema("roulette.initial_order_count", {"type": "integer", "minimum": 1}, 1,
                          "Initial roulette order count", category="roulette"),
            SettingSchema("roulette.max_order_count", {"type": "integer", "minimum": 1}, 8,
                          "Max roulette order count", category="roulette"),
            SettingSchema("roulette.trigger_pct", {"type": "number", "minimum": 0}, 3.0,
                          "Balance gain % vs principal that activates roulette "
                          "(0 = active immediately)", category="roulette"),
            SettingSchema("roulette.halt_pct", {"type": "number", "minimum": 0}, 5.0,
                          "Halt NEW trades at this loss % vs principal (0 = off)",
                          category="roulette"),
            SettingSchema("roulette.principal_balance", {"type": "number", "minimum": 0}, 0.0,
                          "Principal balance for trigger/halt (0 = first observed balance)",
                          category="roulette"),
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


    def _requested_mode_raw(self) -> str:
        """Requested mode exactly as configured, lower-cased.

        An invalid profile value (e.g. a typo) must not crash startup or
        silently become a live mode: return it verbatim so start() can
        fall back to dry_run with an explicit blocked reason.
        """
        try:
            return str(self.config.get("engine.mode") or "dry_run").lower()
        except ConfigError:
            for layer in (self._runtime_layer, self.profile_layer):
                value = layer.get("engine.mode")
                if value is not None:
                    return str(value).lower()
            return "dry_run"

    def startup_summary(self) -> dict:
        mode = self._requested_mode_raw()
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

        self.requested_mode = self._requested_mode_raw()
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
            effective = ExecutionMode.DRY_RUN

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
            # Initialize so account_info/symbol_info/tick work in dry-run
            # (market-entry sizing needs a live tick, never a hardcoded price).
            await self.adapter.initialize()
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
                commission_per_lot=float(self.config.get("trading.commission_per_lot")),
                spread_distance=float(self.config.get("trading.spread_distance")),
                slippage_distance=float(self.config.get("trading.slippage_distance")),
            ),
            self.db,
        )

        self.roulette_manager = RouletteManager(
            self.db,
            RouletteConfig(
                enabled=bool(self.config.get("roulette.enabled")),
                model=str(self.config.get("roulette.model") or "volume"),
                base_risk_pct=float(self.config.get("trading.base_risk_pct")),
                step_size_pct=float(self.config.get("roulette.step_size_pct")),
                max_steps=int(self.config.get("roulette.max_steps")),
                reset_after_steps=int(self.config.get("roulette.reset_after_steps")),
                max_risk_pct=float(self.config.get("roulette.max_risk_pct")),
                volume_step_factor=float(self.config.get("roulette.volume_step_factor")),
                split_risk_across_orders=bool(self.config.get("roulette.split_risk_across_orders")),
                initial_order_count=int(self.config.get("roulette.initial_order_count")),
                max_order_count=int(self.config.get("roulette.max_order_count")),
            ),
            AccountRouletteTrigger(
                baseline_equity=float(self.config.get("roulette.principal_balance") or 0.0),
                trigger_pct=float(self.config.get("roulette.trigger_pct")),
                halt_pct=float(self.config.get("roulette.halt_pct")),
            ),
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
            message_id=getattr(raw, "message_id", None) or getattr(raw, "id", None),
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
        message_id: Optional[object] = None,
    ) -> PipelineResult:
        """Run a raw message through the full pipeline.

        Edited signals with changed levels are processed (content-hash
        dedupe drops unchanged edits and reposts). Market signals
        (entry=0) are sized from the live tick; without a tick they are
        rejected, never sized from a hardcoded price.
        """
        source = self.repos.get_source(source_id)
        if source is not None:
            # DB rows store allowed_symbols/config_json as JSON text; the
            # parser needs real lists/dicts.
            import json as _json
            source = dict(source)
            for key in ("allowed_symbols", "config_json"):
                if isinstance(source.get(key), str):
                    try:
                        source[key] = _json.loads(source[key])
                    except Exception:
                        source[key] = [] if key == "allowed_symbols" else {}
            if isinstance(source.get("config_json"), dict):
                for key, value in source["config_json"].items():
                    source.setdefault(key, value)
        if source is None:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.UNKNOWN,
                decision=Decision.REJECT,
                reason="source not configured",
            )

        if self.adapter is None or self.executor is None:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.UNKNOWN,
                decision=Decision.FAIL,
                reason="engine not started",
            )

        validity = int(source.get("signal_validity_seconds", 180)) or self.config.get("telegram.signal_validity_seconds")

        # 1. Classify (genuine edits classify as SIGNAL with is_edit=True;
        #    accept EDIT too so an edited signal is never dropped here --
        #    content-hash dedupe below rejects unchanged levels).
        classification = classify_message(
            raw_text,
            is_forward=is_forward,
            is_reply=is_reply,
            is_edit=is_edit,
            message_age_seconds=message_age_seconds,
            signal_validity_seconds=validity,
        )

        if classification.classification not in (Classification.SIGNAL, Classification.EDIT):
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

        # 4. Resolve entry: explicit entry, else live tick (BUY ask / SELL bid).
        entry = parsed.entry
        if entry <= 0:
            tick = None
            if self.adapter is not None:
                try:
                    tick = await self.adapter.tick(parsed.symbol)
                except Exception:
                    tick = None
            if tick is not None:
                entry = tick.ask if parsed.side == "BUY" else tick.bid
            if not entry or entry <= 0:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.REJECT,
                    reason="market entry unavailable: no live tick for sizing",
                )

        # Default stop for market signals can only be priced now.
        if parsed.sl <= 0 and default_sl_distance and float(default_sl_distance) > 0:
            d = float(default_sl_distance)
            parsed.sl = entry - d if parsed.side == "BUY" else entry + d
        if parsed.sl <= 0:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason="no SL available for sizing",
            )

        # 5. Validate geometry against the resolved entry (TP beyond entry).
        from dataclasses import replace as _replace
        geo = validate_geometry(_replace(parsed, entry=entry), parsed.side)
        if not geo.valid:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason=geo.reason,
            )

        # 6. Validate stop distance
        default_stop = float(self.config.get("trading.default_stop_distance_xauusd") or 0.0)
        min_dist = default_stop * 0.1
        max_dist = default_stop * 10.0 if default_stop > 0 else 0.0
        sd = validate_stop_distance(parsed, entry, min_dist, max_dist)
        if not sd.valid:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason=sd.reason,
            )

        # 7. Symbol info (tick value/size, volume limits) -- required for
        #    correct sizing and the net-RR gate in every mode.
        try:
            symbol_info = await self.adapter.symbol_info(parsed.symbol)
            account = await self.adapter.account_info()
        except Exception as exc:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.FAIL,
                reason=f"broker state unavailable: {exc}",
            )

        # 8. Costs + roulette state. Spread approx is a floor: a wider
        # live spread (points x point) replaces it, never the reverse.
        commission_per_lot = float(self.config.get("trading.commission_per_lot") or 0.0)
        spread_distance = float(self.config.get("trading.spread_distance") or 0.0)
        live_spread = float(getattr(symbol_info, "spread", 0.0) or 0.0) * float(
            getattr(symbol_info, "point", 0.0) or 0.0
        )
        if live_spread > spread_distance:
            spread_distance = live_spread
        slippage_distance = float(self.config.get("trading.slippage_distance") or 0.0)

        # Roulette: principal / +3% activation / -5% halt-new-trades,
        # all vs principal on the current BALANCE (principal +
        # accumulated realized profit); floating equity only counts
        # toward the halt.
        balance = float(getattr(account, "balance", 0.0) or 0.0)
        if balance <= 0:
            balance = float(getattr(account, "equity", 0.0) or 0.0)
        roulette_risk_pct = float(self.config.get("trading.base_risk_pct") or 0.0)
        if self.roulette_manager is not None:
            sync = self.roulette_manager.sync_account(
                source_id, balance, float(getattr(account, "equity", 0.0) or 0.0) or None
            )
            if sync["halted"]:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.REJECT,
                    reason=(
                        f"roulette halt: {sync['worst_gain_pct']:.2f}% vs principal "
                        f"{sync['principal']:.2f} (halt at "
                        f"-{float(self.config.get('roulette.halt_pct') or 0.0):.2f}%); "
                        "new trades blocked, existing positions keep SL/TP"
                    ),
                )
            roulette_risk_pct = self.roulette_manager.current_risk_pct(source_id)
        min_net_rr = float(self.config.get("trading.min_net_rr") or 0.0)
        rr = validate_net_rr(
            parsed, entry, min_net_rr,
            cost_dist=cost_distance(
                commission_per_lot=commission_per_lot,
                tick_value=float(symbol_info.tick_value),
                tick_size=float(symbol_info.tick_size),
                spread_distance=spread_distance,
                slippage_distance=slippage_distance,
            ),
        )
        if not rr.valid:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.REJECT,
                reason=rr.reason,
            )

        # 9. Dedupe: message id (edits bypass it) + content hash (reposts
        #    and unchanged edits are duplicates; changed edits pass).
        dedupe = DedupeStore(self.db)
        content_hash = signal_content_hash(
            parsed.symbol, parsed.side, parsed.entry, parsed.sl,
            parsed.tp1, parsed.tp2, parsed.tp3,
        )
        ext_msg_id = f"msg:{message_id}" if message_id is not None else None
        if ext_msg_id and not is_edit and dedupe.is_processed(source_id, ext_msg_id):
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.DUPLICATE,
                reason="duplicate signal id",
            )
        if dedupe.is_content_processed(source_id, content_hash, int(received_at)):
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.DUPLICATE,
                reason="duplicate signal content (repost or unchanged edit)",
            )

        # 10. Risk sizing: roulette current risk % of current BALANCE,
        # commission/spread/slippage inside the cap, lots floored so the
        # net stop loss never exceeds the step amount.
        method = self.config.get("trading.sizing_method")
        stop_distance = abs(entry - parsed.sl)
        try:
            sizing = compute_lots(
                method=method,
                equity=balance,
                risk_pct=roulette_risk_pct,
                risk_cash=float(self.config.get("trading.fixed_cash") or 0.0),
                fixed_lot=float(self.config.get("trading.fixed_lot") or 0.0),
                stop_distance=stop_distance,
                tick_value=float(symbol_info.tick_value),
                tick_size=float(symbol_info.tick_size),
                volume_min=float(symbol_info.volume_min),
                volume_max=float(symbol_info.volume_max),
                volume_step=float(symbol_info.volume_step),
                commission_per_lot=commission_per_lot,
                spread_distance=spread_distance,
                slippage_distance=slippage_distance,
            )
        except Exception as exc:
            return PipelineResult(
                signal_id="", source_id=source_id,
                classification=Classification.SIGNAL,
                decision=Decision.FAIL,
                reason=f"sizing failed: {exc}",
            )

        log.info(
            "SIZING %s %s | balance=%.2f risk=%.3f%% step_money=%.2f | lots=%.4f | "
            "stop=%.4f spread=%.4f slippage=%.4f commission/lot=%.2f | "
            "gross_risk=%.2f costs=%.2f net_risk=%.2f",
            parsed.symbol, parsed.side, balance, roulette_risk_pct,
            balance * roulette_risk_pct / 100.0, sizing.lots,
            stop_distance, spread_distance, slippage_distance, commission_per_lot,
            sizing.risk_money_gross, sizing.cost_money, sizing.risk_money,
        )

        # 11. ExecutionGuard: mode/account + symbol whitelist + risk limits
        if self.execution_mode != ExecutionMode.DRY_RUN:
            if self.execution_guard is None:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.REJECT,
                    reason="execution guard not initialized",
                )
            try:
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
                tick_value_per_lot=float(getattr(symbol_info, "tick_value", 0.0) or 0.0),
            )
            if not guard_result.allowed:
                return PipelineResult(
                    signal_id="", source_id=source_id,
                    classification=Classification.SIGNAL,
                    decision=Decision.REJECT,
                    reason=f"execution guard: {guard_result.reason}",
                )

        # 12. Execute (DRY-RUN: order_check only)
        signal_id = f"sig:{source_id}:{received_at}:{content_hash[:8]}"
        parsed.signal_id = signal_id

        results = await self.executor.execute_signal(
            parsed, source_id, source_alias, account,
            symbol_info=symbol_info,  # resolved broker symbol when available
            lots=sizing.lots,
            count=1,
        )

        # Mark dedupe (message id + content hash)
        if ext_msg_id:
            dedupe.mark_processed(source_id, ext_msg_id, f"evt:{_secrets_token()}",
                                  unix_time=int(received_at))
        dedupe.mark_content_processed(source_id, content_hash,
                                      f"evt:{_secrets_token()}", int(received_at))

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
        def _cfg(key: str) -> bool:
            try:
                return bool(self.config.get(key))
            except ConfigError:
                return False

        provider = self.telegram_provider
        if provider is not None:
            telegram_state = "configured" if getattr(provider, "configured", False) else "not_configured"
        else:
            telegram_state = "disabled"
        return {
            "engine": "running" if self._started else "stopped",
            "mode": self._requested_mode_raw(),
            "effective_mode": self.execution_mode,
            "adapter": getattr(getattr(self.adapter, "state", None), "value", "stopped"),
            "order_send_enabled": bool(self.startup.get("order_send_enabled", False)),
            "components": {
                "mt5": "ENABLED" if _cfg("mt5.enabled") else "DISABLED",
                "telegram": telegram_state,
                "signal_processing": "ON" if self.startup.get("sources") == "started" else "OFF",
            },
            "startup": dict(self.startup),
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
