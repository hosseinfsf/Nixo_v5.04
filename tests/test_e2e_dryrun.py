"""End-to-end DRY-RUN test: fake Telegram message through full pipeline.

Flow: classify -> parse -> defaults -> validate -> expiry -> dedupe -> limits ->
      sizing -> roulette -> position manager -> FakeAdapter order_check.

All DRY-RUN: no order_send, no real broker, no real Telegram, no live network.
"""

import sys
import asyncio
from pathlib import Path
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from engine.pipeline.classify import classify_message, Classification  # noqa: E402
from engine.pipeline.parse import parse_signal, ParseContext  # noqa: E402
from engine.pipeline.defaults import apply_defaults  # noqa: E402
from engine.pipeline.validate import validate_geometry, validate_stop_distance  # noqa: E402
from engine.pipeline.expiry import is_expired  # noqa: E402
from engine.pipeline.dedupe import DedupeStore  # noqa: E402
from engine.pipeline.base import ParsedSignal  # noqa: E402
from engine.pipeline.risk import compute_lots, SizingMethod  # noqa: E402
from engine.adapters.execution.base import (  # noqa: E402
    OrderSide, OrderType, OrderRequest, SymbolInfo, AccountInfo, Tick, PositionInfo,
)
from engine.adapters.execution.fake import FakeAdapter  # noqa: E402
from engine.store.db import Database, MigrationRunner, Repositories  # noqa: E402
from engine.trading.limits import LimitConfig, LimitManager  # noqa: E402
from engine.trading.position_manager import PositionManager  # noqa: E402
from engine.trading.roulette import RouletteConfig, RouletteManager, AccountRouletteTrigger  # noqa: E402
from engine.trading.reconciliation import EAConflictGuard, Reconciler  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    return Path(path)


def _cleanup(path: Path):
    for suffix in ["", "-wal", "-shm"]:
        p = Path(str(path) + suffix)
        try:
            p.unlink(missing_ok=True)
        except PermissionError:
            pass


def _init_db(path: Path) -> Database:
    db = Database(path)
    runner = MigrationRunner(db)
    runner.migrate()
    return db


def _symbol_info():
    return SymbolInfo(
        symbol="XAUUSD", base_symbol="XAUUSD", suffix="", digits=2, point=0.01,
        tick_size=0.01, tick_value=1.0, contract_size=100.0,
        volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        trade_mode="full", visible=True, tradable=True, market_open=True,
        spread=2.0, stops_level=0.0, freeze_level=0.0,
        filling_modes=[1, 2], margin_mode="retail_hedging",
    )


def _account(equity=10000.0, login=123456):
    return AccountInfo(
        login=login, trade_mode="demo", trade_allowed=True, trade_expert=True,
        balance=equity, equity=equity, margin=0.0, free_margin=equity,
        margin_level=0.0, currency="USD", server="FakeServer", name="Fake Account",
    )


# ---------------------------------------------------------------------------
# End-to-end DRY-RUN test
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_e2e_dryrun_full_pipeline():
    """Full pipeline: classify -> parse -> defaults -> validate -> expiry ->
    dedupe -> limits -> sizing -> roulette -> position manager -> order_check."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)

        # Source config
        source = {
            "id": "src_gold",
            "name": "Gold Signals",
            "source_type": "telegram",
            "enabled": True,
            "allowed_symbols": ["XAUUSD"],
            "default_sl_distance": 20.0,
            "signal_validity_seconds": 180,
        }

        # 1. Fake Telegram message
        raw_text = "BUY XAUUSD NOW\nSL: 4040\nTP1: 4060\nTP2: 4070\nTP3: 4080"

        # 2. Classify
        classification = classify_message(
            raw_text, is_forward=False, is_reply=False, is_edit=False,
            message_age_seconds=10, signal_validity_seconds=180,
        )
        assert classification.classification == Classification.SIGNAL

        # 3. Parse
        context = ParseContext(
            source=source,
            default_sl_distance=source["default_sl_distance"],
            tick_size=0.01,
        )
        parsed = parse_signal(raw_text, context)
        assert parsed is not None
        assert parsed.symbol == "XAUUSD"
        assert parsed.side == "BUY"
        assert parsed.sl == 4040.0
        assert parsed.tp1 == 4060.0
        assert parsed.tp2 == 4070.0
        assert parsed.tp3 == 4080.0
        assert "sl" in parsed.filled_fields
        assert "tp" in parsed.filled_fields

        # 4. Validate geometry
        vres = validate_geometry(parsed, parsed.side)
        assert vres.valid, vres.reason

        # 5. Expiry check
        assert not is_expired(received_at=1000, validity_seconds=180, now=1010)

        # 6. Dedupe check (not processed yet)
        dedupe = DedupeStore(db)
        signal_id = f"src_gold:msg_001"
        assert not dedupe.is_processed("src_gold", "msg_001")

        # 7. Apply defaults (SL default not needed since SL present;
        #    TP 1:3 not needed since TPs present)
        parsed_with_defaults = apply_defaults(parsed, default_sl_distance=20.0, tp_ratio=3.0)
        assert parsed_with_defaults.sl == 4040.0

        # Assign a signal_id
        parsed_with_defaults.signal_id = signal_id

        # 8. Limits check (use tiny volume to avoid exposure limit)
        limit_cfg = LimitConfig(
            enabled=True, max_positions=10, max_open_risk_pct=5.0,
            max_daily_loss_pct=3.0, max_drawdown_pct=10.0,
            max_trades_per_day=100, max_exposure_per_symbol_pct=2000.0,
            max_total_exposure_pct=2000.0,
        )
        lm = LimitManager(limit_cfg, db)
        res = lm.evaluate_new_position(
            _account(), [], [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0,
            _symbol_info(), tick_value_per_lot=1.0,
        )
        assert res.allowed, res.reason

        # 9. Sizing
        sizing = compute_lots(
            method=SizingMethod.PERCENT_RISK, equity=10000.0, risk_pct=0.5,
            risk_cash=0.0, fixed_lot=0.0, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        # loss/lot = (10 / 0.01) * 1.0 = 1000; lots = 50 / 1000 = 0.05
        assert sizing.lots == 0.05

        # 10. Roulette (per source)
        roulette_cfg = RouletteConfig(
            enabled=True, model="volume", base_risk_pct=0.5,
            max_steps=3, volume_step_factor=1.0,
        )
        trigger = AccountRouletteTrigger(baseline_equity=10000.0)
        rm = RouletteManager(db, roulette_cfg, trigger)
        rm.activate_source("src_gold")
        mult = rm.volume_multiplier("src_gold")
        order_count = rm.order_count("src_gold")
        assert mult == 1.0  # step 1 -> 1x
        assert order_count == 1

        # 11. Position manager -> expand to sub-orders
        pm = PositionManager(
            FakeAdapter(), magic=20260000, dry_run=True, repos=repos,
        )
        # Restore any persisted state (none on fresh DB)
        pm.restore_from_db()

        order_set = pm.expand_signal_to_sub_orders(
            parsed_with_defaults, "src_gold", "GoldAlias", sizing,
            count=order_count, reuse_last_tp=True,
        )
        assert order_set.signal_id == signal_id
        assert order_set.source_id == "src_gold"
        assert order_set.source_alias == "GoldAlias"
        assert order_set.magic == 20260000
        assert len(order_set.sub_orders) == 1

        sub = order_set.sub_orders[0]
        assert sub.magic == 20260000
        assert sub.sl == 4040.0  # broker-side SL
        assert sub.tp == 4060.0  # broker-side TP (TP1)
        assert sub.comment.startswith("NX|")
        assert len(sub.comment) <= 31, f"comment too long: {sub.comment} ({len(sub.comment)} chars)"
        # alias truncated to 8 chars: "GoldAlias" -> "GoldAlia"
        assert sub.comment == f"NX|GoldAlia|{sub.comment.split('|')[2]}|1"

        # Persist the order_set and sub_orders
        pm._persist_order_set(order_set)

        # 12. FakeAdapter order_check (DRY-RUN: validates but does not send)
        adapter = FakeAdapter()
        await adapter.initialize()
        tick = Tick(symbol="XAUUSD", bid=4050.0, ask=4052.0, last=4051.0, volume=0.0, time=1000)
        adapter._ticks["XAUUSD"] = tick

        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        check = await adapter.order_check(req)
        assert check.allowed, f"order_check rejected: {getattr(check, 'message', 'unknown')}"

        # Verify persisted state can be restored
        pm2 = PositionManager(
            FakeAdapter(), magic=20260000, dry_run=True, repos=repos,
        )
        restored = pm2.restore_from_db()
        assert restored == 1
        restored_set = pm2.get_order_set(signal_id)
        assert restored_set is not None
        assert len(restored_set.sub_orders) == 1
        assert restored_set.sub_orders[0].sl == 4040.0
        assert restored_set.sub_orders[0].tp == 4060.0

        # Mark signal as processed in dedupe
        dedupe.mark_processed("src_gold", "msg_001", "evt_001")
        assert dedupe.is_processed("src_gold", "msg_001")

        # Also record signal decision in DB
        repos.upsert_signal_decision({
            "signal_id": signal_id,
            "source_id": "src_gold",
            "decision": "accept",
            "reason": "passed all checks",
            "default_stop_applied": False,
            "tp_filled": True,
            "filled_fields": parsed_with_defaults.filled_fields,
            "signal_json": {"symbol": parsed_with_defaults.symbol, "side": parsed_with_defaults.side},
        })
        decision = repos.get_signal_decision(signal_id)
        assert decision is not None
        assert decision["decision"] == "accept"
        assert decision["default_stop_applied"] == 0
        assert decision["tp_filled"] == 1

        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_e2e_dryrun_sl_default_and_tp_1_3():
    """Signal with no SL and no TP: SL default applied, TP computed at 1:3."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)

        source = {
            "id": "src_gold2", "name": "Gold Signals 2", "source_type": "telegram",
            "enabled": True, "allowed_symbols": ["XAUUSD"],
            "default_sl_distance": 20.0,
        }

        # Build a ParsedSignal directly with entry but no SL/TP, then apply defaults
        # (parse requires at least one TP, so we test apply_defaults directly)
        parsed = ParsedSignal(
            signal_id=None,
            symbol="XAUUSD",
            side="BUY",
            order_kind="MARKET",
            entry=4050.0,
            sl=0.0,
            tp1=0.0,
            tp2=0.0,
            tp3=0.0,
            confidence=1.0,
            raw_text="BUY XAUUSD @ 4050",
            parser="standard",
            filled_fields=[],
        )

        # Apply defaults: SL from default_sl_distance (4050 - 20 = 4030), TP 1:3
        parsed_with_defaults = apply_defaults(
            parsed, default_sl_distance=20.0, tp_ratio=3.0,
        )
        assert parsed_with_defaults.sl == 4030.0  # 4050 - 20
        assert "sl_default" in parsed_with_defaults.filled_fields
        # TP = entry + sl_distance * 3 = 4050 + 20 * 3 = 4110
        assert parsed_with_defaults.tp1 == 4110.0
        assert "tp_default_1:3" in parsed_with_defaults.filled_fields

        # Geometry valid
        vres = validate_geometry(parsed_with_defaults, "BUY")
        assert vres.valid, vres.reason

        # Position manager expansion
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)

        sizing = compute_lots(
            method=SizingMethod.PERCENT_RISK, equity=10000.0, risk_pct=0.5,
            risk_cash=0.0, fixed_lot=0.0, stop_distance=20.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        # loss/lot = (20 / 0.01) * 1.0 = 2000; raw 0.025 -> floored 0.02
        assert sizing.lots == 0.02

        parsed_with_defaults.signal_id = "src_gold2:sig1"
        order_set = pm.expand_signal_to_sub_orders(
            parsed_with_defaults, "src_gold2", "Alias", sizing, count=1,
            reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        assert sub.sl == 4030.0  # broker-side SL from default
        assert sub.tp == 4110.0  # broker-side TP from 1:3 default
        assert sub.comment.startswith("NX|")
        assert len(sub.comment) <= 31

        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_e2e_dryrun_magic_base_plus_source_index():
    """Magic = base + source_index (source_index derived from source_id hash)."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)

        base_magic = 20260000

        # Two different sources should get different magics
        for source_idx, (source_id, alias) in enumerate([("src_a", "AliasA"), ("src_b", "AliasB")]):
            source = {
                "id": source_id, "name": source_id, "source_type": "telegram",
                "enabled": True, "allowed_symbols": ["XAUUSD"],
                "default_sl_distance": 20.0,
            }
            raw_text = "SELL XAUUSD @ 4060 SL: 4070 TP1: 4050"
            context = ParseContext(source=source, default_sl_distance=20.0, tick_size=0.01)
            parsed = parse_signal(raw_text, context)
            assert parsed is not None
            assert parsed.side == "SELL"

            # Derive source_index from source_id hash (simple deterministic mapping)
            import hashlib
            source_index = int(hashlib.sha256(source_id.encode()).hexdigest()[:8], 16) % 1000
            expected_magic = base_magic + source_index

            pm = PositionManager(FakeAdapter(), magic=expected_magic, dry_run=True, repos=repos)
            sizing = compute_lots(
                method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
                risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
                tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
            )

            parsed.signal_id = f"{source_id}:sig1"
            order_set = pm.expand_signal_to_sub_orders(
                parsed, source_id, alias, sizing, count=1, reuse_last_tp=True,
            )
            assert order_set.magic == expected_magic
            assert order_set.sub_orders[0].magic == expected_magic

        db.close()
    finally:
        _cleanup(path)


# ---------------------------------------------------------------------------
# Failure injection tests (spec A6)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_failure_requote():
    """Requote: order_send returns failure, no order placed."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter.failures.requote = True
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id="sig-requote", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, "src", "Alias", sizing, count=1, reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        result = await adapter.order_send(req)
        assert result.success is False
        assert result.retcode == 10036  # requote
        # No ticket assigned (DRY-RUN, no order placed)
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_failure_off_quotes():
    """Off quotes: order_send returns failure."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter.failures.off_quotes = True
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id="sig-offquotes", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, "src", "Alias", sizing, count=1, reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        result = await adapter.order_send(req)
        assert result.success is False
        assert result.retcode == 10026  # off quotes
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_failure_invalid_stops():
    """Invalid stops: order_check rejects before order_send."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter.failures.invalid_stops = True
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id="sig-invalidstops", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, "src", "Alias", sizing, count=1, reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        check = await adapter.order_check(req)
        # invalid_stops flag is checked in order_send, order_check validates geometry
        result = await adapter.order_send(req)
        assert result.success is False
        assert result.retcode == 10013  # invalid stops
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_failure_no_money():
    """No money: order_send returns failure."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter.failures.no_money = True
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id="sig-nomoney", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, "src", "Alias", sizing, count=1, reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        result = await adapter.order_send(req)
        assert result.success is False
        assert result.retcode == 10019  # no money
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_failure_market_closed():
    """Market closed: order_check rejects (no order_send attempted)."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter.failures.market_closed = True
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id="sig-marketclosed", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, "src", "Alias", sizing, count=1, reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        check = await adapter.order_check(req)
        assert check.allowed is False
        assert "market closed" in getattr(check, "message", "").lower()
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_failure_disconnect_mid_order():
    """Disconnect mid-order: adapter enters reconnecting state, no partial fill."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter.failures.disconnect_mid_order = True
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id="sig-disconnect", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, "src", "Alias", sizing, count=1, reuse_last_tp=True,
        )
        sub = order_set.sub_orders[0]
        req = OrderRequest(
            symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET,
            volume=sub.volume, price=sub.price, sl=sub.sl, tp=sub.tp,
            comment=sub.comment, magic=sub.magic, signal_id=sub.signal_id,
        )
        result = await adapter.order_send(req)
        assert result.success is False
        assert adapter.state.value == "reconnecting"
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_crash_between_decision_and_order_send():
    """Crash between decision and order_send: persisted decision but no order.
    On restart, no duplicate order is placed because order_sets/sub_orders are
    persisted but ticket is None."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)

        # Persist a signal decision (accepted) but NO order_set/order_send yet
        repos.upsert_signal_decision({
            "signal_id": "sig-crash-1",
            "source_id": "src",
            "decision": "accept",
            "reason": "passed all checks",
            "default_stop_applied": False,
            "tp_filled": True,
            "filled_fields": ["sl", "tp"],
            "signal_json": {"symbol": "XAUUSD", "side": "BUY"},
        })
        decision = repos.get_signal_decision("sig-crash-1")
        assert decision is not None
        assert decision["decision"] == "accept"

        # No order_set exists -> restart should not re-send
        order_sets = repos.list_order_sets(limit=100)
        assert len(order_sets) == 0

        # Restart: new PositionManager, restore_from_db finds nothing to resend
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        restored = pm.restore_from_db()
        assert restored == 0
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_crash_between_order_send_and_persistence():
    """Crash between order_send and persistence: ticket assigned by broker but
    not recorded in engine. On restart, reconciliation detects orphan broker
    position (ticket exists on broker but not in engine records)."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()

        # Simulate broker placed an order (ticket 70001) but engine crashed
        # before recording it. The broker position exists but engine has no record.
        adapter._positions[70001] = PositionInfo(
            ticket=70001,
            symbol="XAUUSD",
            type=OrderSide.BUY,
            volume=0.1,
            price_open=4050.0,
            sl=4040.0,
            tp=4060.0,
            price_current=4055.0,
            profit=50.0,
            swap=0.0,
            comment="NX|Alias|abcd1234|1",
            magic=20260000,
            time=1000,
        )

        # Restart reconciliation
        from engine.trading.reconciliation import Reconciler
        rec = Reconciler(adapter, db, magic=20260000)
        result = await rec.reconcile()

        # Orphan: broker position not in engine records
        assert result.matched_count == 0
        assert len(result.orphans) == 1
        assert result.orphans[0].ticket == 70001
        assert result.orphans[0].status == "orphan"
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_restart_reconciliation_no_duplicate_no_orphan():
    """Restart reconciliation: matched positions are not duplicated, orphans
    are reported but not auto-closed (default safe behavior)."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()

        # Broker position with our magic
        adapter._positions[80001] = PositionInfo(
            ticket=80001,
            symbol="XAUUSD",
            type=OrderSide.BUY,
            volume=0.1,
            price_open=4050.0,
            sl=4040.0,
            tp=4060.0,
            price_current=4055.0,
            profit=50.0,
            swap=0.0,
            comment="NX|Alias|abcd1234|1",
            magic=20260000,
            time=1000,
        )

        # Engine order referencing same ticket
        repos.upsert_order({
            "id": "ord-80001", "signal_id": "sig-80001", "magic": 20260000,
            "source_alias": "Alias", "ticket": 80001, "symbol": "XAUUSD",
            "type": "BUY", "volume": 0.1, "price": 4050.0, "sl": 4040.0,
            "tp": 4060.0, "comment": "NX|Alias|abcd1234|1",
            "status": "filled", "dry_run": True,
        })

        from engine.trading.reconciliation import Reconciler
        rec = Reconciler(adapter, db, magic=20260000)
        result = await rec.reconcile()

        # Matched (not duplicated)
        assert result.matched_count == 1
        assert len(result.orphans) == 0
        assert len(result.engine_orphans) == 0

        # Actions: no auto-close (default)
        actions = await rec.apply_reconciliation_actions(result)
        assert len(actions["closed_orphans"]) == 0
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_duplicate_delivery_same_signal():
    """Duplicate delivery: same signal_id processed twice -> dedupe blocks
    the second, no duplicate order_set created."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        dedupe = DedupeStore(db)

        signal_id = "sig-dup"
        source_id = "src"
        external_message_id = "msg-dup"

        # First delivery: not processed
        assert not dedupe.is_processed(source_id, external_message_id)
        dedupe.mark_processed(source_id, external_message_id, "evt-dup-1")
        assert dedupe.is_processed(source_id, external_message_id)

        # Second delivery: already processed -> blocked
        assert dedupe.is_processed(source_id, external_message_id)

        # Persist one order_set for this signal
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )
        parsed = ParsedSignal(
            signal_id=signal_id, symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        order_set = pm.expand_signal_to_sub_orders(
            parsed, source_id, "Alias", sizing, count=1, reuse_last_tp=True,
        )
        pm._persist_order_set(order_set)

        # Restart: order_set restored once (not duplicated)
        pm2 = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        restored = pm2.restore_from_db()
        assert restored == 1
        restored_set = pm2.get_order_set(signal_id)
        assert restored_set is not None
        assert len(restored_set.sub_orders) == 1
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_same_signal_from_two_sources():
    """Same signal from two sources: each source gets its own order_set
    (different signal_id scoping) but same underlying signal levels."""
    path = _make_db()
    try:
        db = _init_db(path)
        repos = Repositories(db)
        adapter = FakeAdapter()
        await adapter.initialize()

        base_signal = ParsedSignal(
            signal_id=None, symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        sizing = compute_lots(
            method=SizingMethod.FIXED_LOT, equity=10000.0, risk_pct=0.0,
            risk_cash=0.0, fixed_lot=0.1, stop_distance=10.0, tick_value=1.0,
            tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        )

        pm = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)

        # Source A
        s1 = ParsedSignal(
            signal_id="srcA:sigX", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        os_a = pm.expand_signal_to_sub_orders(s1, "srcA", "AliasA", sizing, count=1, reuse_last_tp=True)
        pm._persist_order_set(os_a)

        # Source B (same levels, different signal_id)
        s2 = ParsedSignal(
            signal_id="srcB:sigX", symbol="XAUUSD", side="BUY", order_kind="MARKET",
            entry=4050.0, sl=4040.0, tp1=4060.0, tp2=0.0, tp3=0.0,
            filled_fields=["sl", "tp"],
        )
        os_b = pm.expand_signal_to_sub_orders(s2, "srcB", "AliasB", sizing, count=1, reuse_last_tp=True)
        pm._persist_order_set(os_b)

        # Two independent order_sets
        assert len(pm.list_order_sets()) == 2
        assert os_a.signal_id != os_b.signal_id
        assert os_a.source_id != os_b.source_id

        # Restore: both restored
        pm2 = PositionManager(adapter, magic=20260000, dry_run=True, repos=repos)
        restored = pm2.restore_from_db()
        assert restored == 2
        assert pm2.get_order_set("srcA:sigX") is not None
        assert pm2.get_order_set("srcB:sigX") is not None
        db.close()
    finally:
        _cleanup(path)


# ---------------------------------------------------------------------------
# EA conflict guard tests (expanded: signal intake / EXTERNAL / system_enabled)
# ---------------------------------------------------------------------------

def test_ea_conflict_guard_signal_intake_enabled(tmp_path):
    """Block when EA signal_intake is true, even with different magic."""
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({
        "magic": 99999, "state": "running", "login": 1,
        "signal_intake": True,
    }), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is True
    conflict = guard.conflict()
    assert conflict is not None
    assert "ea_signal_intake_enabled" in conflict["reasons"]


def test_ea_conflict_guard_external_mode(tmp_path):
    """Block when EA trade_mode is EXTERNAL."""
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({
        "magic": 99999, "state": "running", "login": 1,
        "trade_mode": "EXTERNAL",
    }), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is True
    conflict = guard.conflict()
    assert conflict is not None
    assert "ea_external_mode" in conflict["reasons"]


def test_ea_conflict_guard_system_enabled(tmp_path):
    """Block when EA system_enabled is true."""
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({
        "magic": 99999, "state": "stopped", "login": 1,
        "system_enabled": True,
    }), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is True
    conflict = guard.conflict()
    assert conflict is not None
    assert "ea_system_enabled" in conflict["reasons"]


def test_ea_conflict_guard_mode_external(tmp_path):
    """Block when EA mode is 'external'."""
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({
        "magic": 99999, "state": "stopped", "login": 1,
        "mode": "external",
    }), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is True
    conflict = guard.conflict()
    assert conflict is not None
    assert "ea_external_mode" in conflict["reasons"]


def test_ea_conflict_guard_no_conflict_when_ea_inactive(tmp_path):
    """No conflict when EA is stopped and no conflicting flags set."""
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({
        "magic": 99999, "state": "stopped", "login": 1,
        "signal_intake": False, "system_enabled": False,
        "trade_mode": "DEMO", "mode": "internal",
    }), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is False
    assert guard.conflict() is None


def test_ea_conflict_guard_multiple_reasons(tmp_path):
    """Multiple conflict reasons are all reported."""
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({
        "magic": 20260000, "state": "running", "login": 1,
        "signal_intake": True, "system_enabled": True,
        "trade_mode": "EXTERNAL",
    }), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is True
    conflict = guard.conflict()
    assert conflict is not None
    assert "same_magic_active" in conflict["reasons"]
    assert "ea_signal_intake_enabled" in conflict["reasons"]
    assert "ea_external_mode" in conflict["reasons"]
    assert "ea_system_enabled" in conflict["reasons"]


@pytest.mark.asyncio
async def test_reconcile_blocks_on_ea_signal_intake(tmp_path):
    """Reconciliation reports conflict when EA signal_intake is enabled."""
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        ea_status = tmp_path / "ea_status.json"
        ea_status.write_text(__import__('json').dumps({
            "magic": 99999, "state": "running", "login": 1,
            "signal_intake": True,
        }), encoding="utf-8")
        guard = EAConflictGuard(ea_status, engine_magic=20260000)
        rec = Reconciler(adapter, db, magic=20260000, ea_guard=guard)
        result = await rec.reconcile()
        assert len(result.conflicts) == 1
        assert "ea_signal_intake_enabled" in result.conflicts[0]
        db.close()
    finally:
        _cleanup(path)

