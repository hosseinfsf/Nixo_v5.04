"""Regression tests for the audit fixes:

1. tick-value formula (loss/lot = stop/tick_size * tick_value)
2. commission/spread/slippage inside the risk cap
3. TP beyond entry + net RR gate
4. rounding (floor+epsilon, re-floor after clamp, actual risk_money,
   unknown method, risk_pct cap)
5. Persian parser + thousands separator + CLOSE-not-new-signal
6. edited signals + content-hash dedupe
7. gate fail-closed (missing trade_mode, import failure, CLOSE bypass)
8. roulette combined cap + enabled flag
"""

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bridge.signal_bridge as bridge_module  # noqa: E402
from bridge.signal_bridge import Bridge, parse_signal as bridge_parse, parse_update  # noqa: E402
from engine.core.errors import ValidationError  # noqa: E402
from engine.pipeline.base import Classification, ParsedSignal  # noqa: E402
from engine.pipeline.classify import classify_message  # noqa: E402
from engine.pipeline.dedupe import DedupeStore, signal_content_hash  # noqa: E402
from engine.pipeline.parse import ParseContext, parse_signal as engine_parse  # noqa: E402
from engine.pipeline.risk import SizingMethod, compute_lots, loss_per_lot  # noqa: E402
from engine.pipeline.validate import (  # noqa: E402
    cost_distance,
    net_rr,
    validate_geometry,
    validate_net_rr,
)
from engine.store.db import Database, MigrationRunner  # noqa: E402
from engine.trading.roulette import (  # noqa: E402
    AccountRouletteTrigger,
    RouletteConfig,
    RouletteManager,
)
from shared.control_protocol import allow_new_intake, write_control, write_ea_status  # noqa: E402

SOURCE = {"id": "test", "allowed_symbols": ["XAUUSD"], "assume_single_symbol": False}
CTX = ParseContext(source=dict(SOURCE))


def _lots(**overrides):
    kwargs = dict(
        method=SizingMethod.PERCENT_RISK, equity=10000.0, risk_pct=0.5,
        risk_cash=0.0, fixed_lot=0.0, stop_distance=10.0, tick_value=1.0,
        tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
    )
    kwargs.update(overrides)
    return compute_lots(**kwargs)


# --- 1. tick-value formula ---------------------------------------------------

def test_tick_formula_gold():
    # $10 stop on gold = 1000 ticks * $1 = $1000/lot, not $10/lot.
    assert loss_per_lot(10.0, tick_value=1.0, tick_size=0.01) == 1000.0
    r = _lots()  # 0.5% of 10000 = $50 budget
    assert r.lots == 0.05
    assert r.risk_money == 50.0


# --- 2. commission / spread / slippage in the cap ----------------------------

def test_commission_inside_risk_cap():
    without = _lots()
    with_commission = _lots(commission_per_lot=14.6)
    # loss/lot 1014.6 -> raw 0.04928 -> floored 0.04, actual risk <= budget
    assert with_commission.lots == 0.04
    assert with_commission.lots < without.lots
    assert with_commission.risk_money <= 50.0
    assert with_commission.risk_money == pytest.approx(0.04 * 1014.6)


def test_spread_and_slippage_inside_risk_cap():
    r = _lots(spread_distance=0.30, slippage_distance=0.20)
    # effective stop 10.5 -> loss/lot 1050 -> raw 0.0476 -> 0.04
    assert r.effective_stop_distance == pytest.approx(10.5)
    assert r.lots == 0.04
    assert r.risk_money <= 50.0


def test_negative_costs_rejected():
    with pytest.raises(ValidationError):
        _lots(commission_per_lot=-1.0)
    with pytest.raises(ValidationError):
        _lots(spread_distance=-0.1)
    with pytest.raises(ValidationError):
        _lots(slippage_distance=-0.1)
    # Fixed-lot branch validates commission too.
    with pytest.raises(ValidationError):
        _lots(method=SizingMethod.FIXED_LOT, risk_pct=0.0, fixed_lot=0.1,
              commission_per_lot=-14.6)


# --- 4. rounding / validation -------------------------------------------------

def test_floor_with_epsilon():
    # Raw lots exactly 0.29 must not floor to 0.28 on float error.
    r = _lots(method=SizingMethod.FIXED_CASH, risk_pct=0.0, risk_cash=580.0,
              stop_distance=20.0)
    assert r.lots == 0.29


def test_refloor_after_max_clamp():
    r = _lots(method=SizingMethod.FIXED_LOT, risk_pct=0.0, fixed_lot=10.0,
              volume_max=0.255)
    assert r.lots == 0.25  # clamped to 0.255 then re-floored to step 0.01


def test_unknown_method_and_risk_pct_cap():
    with pytest.raises(ValidationError):
        _lots(method="martingale")
    with pytest.raises(ValidationError):
        _lots(risk_pct=5.01)
    with pytest.raises(ValidationError):
        _lots(risk_pct=-0.5)
    assert _lots(risk_pct=5.0, stop_distance=20.0).lots == 0.25


# --- 3. TP beyond entry + net RR ----------------------------------------------

def test_tp_below_entry_rejected_both_parsers():
    assert bridge_parse("BUY XAUUSD ENTRY 4050 SL 4040 TP 4045", SOURCE) is None
    assert engine_parse("BUY XAUUSD ENTRY 4050 SL 4040 TP 4045", CTX) is None
    assert bridge_parse("SELL XAUUSD ENTRY 4050 SL 4060 TP 4055", SOURCE) is None
    assert engine_parse("SELL XAUUSD ENTRY 4050 SL 4060 TP 4055", CTX) is None
    # TP exactly at entry is also rejected.
    assert bridge_parse("BUY XAUUSD ENTRY 4050 SL 4040 TP 4050", SOURCE) is None


def test_validate_geometry_tp_beyond_entry():
    buy = ParsedSignal(symbol="XAUUSD", side="BUY", entry=4050.0, sl=4040.0, tp1=4045.0)
    assert validate_geometry(buy, "BUY").valid is False
    sell = ParsedSignal(symbol="XAUUSD", side="SELL", entry=4050.0, sl=4060.0, tp1=4055.0)
    assert validate_geometry(sell, "SELL").valid is False
    ok = ParsedSignal(symbol="XAUUSD", side="BUY", entry=4050.0, sl=4040.0, tp1=4070.0)
    assert validate_geometry(ok, "BUY").valid is True


def test_net_rr_gate_rejects():
    # Gross RR 0.5 (TP 5 away, SL 10 away) < 1.0 minimum.
    sig = ParsedSignal(symbol="XAUUSD", side="BUY", entry=4050.0, sl=4040.0, tp1=4055.0)
    assert validate_net_rr(sig, 4050.0, 1.0).valid is False
    sig.tp1 = 4070.0  # RR 2.0
    assert validate_net_rr(sig, 4050.0, 1.0).valid is True
    # Gate off.
    sig.tp1 = 4055.0
    assert validate_net_rr(sig, 4050.0, 0.0).valid is True
    # Gate on but entry unknown -> fail closed.
    assert validate_net_rr(sig, 0.0, 1.0).valid is False


def test_net_rr_includes_costs():
    # Commission $14.6/lot on gold = 0.146 price distance.
    cd = cost_distance(commission_per_lot=14.6, tick_value=1.0, tick_size=0.01)
    assert cd == pytest.approx(0.146)
    # Gross RR 0.9, net (0.9-0.146)/(1+0.146) = 0.658.
    rr = net_rr(4050.0, 4049.0, 4050.9, "BUY", cd)
    assert rr == pytest.approx(0.658, abs=0.001)
    sig = ParsedSignal(symbol="XAUUSD", side="BUY", entry=4050.0, sl=4049.0, tp1=4050.9)
    assert validate_net_rr(sig, 4050.0, 0.8, cost_dist=cd).valid is False
    assert validate_net_rr(sig, 4050.0, 0.8, cost_dist=0.0).valid is True


# --- 5. Persian parser / thousands / close -------------------------------------

PERSIAN_BUY = "خرید طلا\nورود: ۴۰۵۰\nحد ضرر: ۴۰۴۰\nحد سود: ۴۰۷۰\nهدف دوم: ۴۰۸۰"


def test_persian_signal_both_parsers():
    for parsed in (bridge_parse(PERSIAN_BUY, SOURCE), engine_parse(PERSIAN_BUY, CTX)):
        assert parsed is not None
        assert parsed.symbol == "XAUUSD"
        assert parsed.side == "BUY"
        assert parsed.entry == 4050.0
        assert parsed.sl == 4040.0
        assert (parsed.tp1, parsed.tp2) == (4070.0, 4080.0)


def test_persian_sell_and_long_short():
    sell = bridge_parse("فروش طلا ورود 4050 حد ضرر 4060 هدف 4030", SOURCE)
    assert sell.side == "SELL" and sell.tp1 == 4030.0
    long_ = engine_parse("لانگ طلا حد ضرر 4040 حد سود 4060", CTX)
    assert long_.side == "BUY" and long_.order_kind == "MARKET"
    short = bridge_parse("شورت طلا\nحد‌ضرر: ۴۰۶۰\nهدف اول: ۴۰۳۰", SOURCE)
    assert short.side == "SELL" and short.sl == 4060.0 and short.tp1 == 4030.0


def test_thousands_separator():
    for parsed in (
        bridge_parse("BUY GOLD @ 4,050\nSL 4,040\nTP1 4,070", SOURCE),
        engine_parse("BUY GOLD @ 4,050\nSL 4,040\nTP1 4,070", CTX),
    ):
        assert parsed.entry == 4050.0  # not 4.05
        assert parsed.sl == 4040.0
        assert parsed.tp1 == 4070.0
    assert bridge_module.norm_num("4,050") == 4050.0
    assert bridge_module.norm_num("1,25") == 1.25  # decimal comma preserved


def test_close_buy_is_not_new_signal():
    text = "CLOSE BUY XAUUSD SL 4040 TP 4060"
    assert bridge_parse(text, SOURCE) is None
    assert engine_parse(text, CTX) is None
    current = {"symbol": "XAUUSD", "side": "BUY", "order_kind": "MARKET",
               "entry": 0.0, "sl": 4040.0, "tp1": 4060.0, "tp2": 0.0, "tp3": 0.0}
    action, _ = parse_update("CLOSE BUY XAUUSD", current)
    assert action == "CLOSE"


# --- 6. edited signals / dedupe -------------------------------------------------

def test_classify_genuine_edit_is_signal():
    r = classify_message("BUY XAUUSD NOW SL 4045 TP1 4060", is_edit=True)
    assert r.classification == Classification.SIGNAL
    assert r.is_edit is True
    unchanged = classify_message("SL: 4040 TP1: 4060", is_edit=True, prior_levels_match=True)
    assert unchanged.classification == Classification.EDIT


def test_content_hash_dedupe_store(tmp_path):
    db = Database(tmp_path / "dedupe.db")
    MigrationRunner(db).migrate()
    store = DedupeStore(db)
    h = signal_content_hash("XAUUSD", "BUY", 0.0, 4040.0, 4060.0, 0.0, 0.0)
    assert store.is_content_processed("src", h, now_unix=1000) is False
    store.mark_content_processed("src", h, "evt:1", unix_time=1000)
    assert store.is_content_processed("src", h, now_unix=1100) is True
    # Changed levels (edit) -> different hash -> not a duplicate.
    h2 = signal_content_hash("XAUUSD", "BUY", 0.0, 4045.0, 4060.0, 0.0, 0.0)
    assert store.is_content_processed("src", h2, now_unix=1100) is False
    # Expires after the window.
    assert store.is_content_processed("src", h, now_unix=1000 + 3601) is False
    db.close()


def _make_bridge(tmp_path, monkeypatch, gate):
    monkeypatch.setattr(bridge_module, "STATE_FILE", tmp_path / "bridge_state.json")
    monkeypatch.setattr(bridge_module, "allow_new_intake", gate)
    bridge = object.__new__(Bridge)
    bridge.common_files = tmp_path
    bridge.inbox = tmp_path / "inbox"
    bridge.review = tmp_path / "review"
    bridge.events_log = tmp_path / "bridge_events.csv"
    bridge.inbox.mkdir(parents=True, exist_ok=True)
    bridge.review.mkdir(parents=True, exist_ok=True)
    bridge.state = {"last_signal": {}, "signals": {}, "feed_seen": {},
                    "feed_initialized": {}, "processed": {}, "content_hashes": {}}
    return bridge


def _actions(bridge):
    out = []
    for path in sorted(bridge.inbox.glob("*.sig")):
        out.append(path.read_text(encoding="ascii").strip().split("|")[4])
    return out


def test_bridge_edited_signal_and_repost_dedupe(tmp_path, monkeypatch):
    bridge = _make_bridge(tmp_path, monkeypatch, lambda common: (True, "ok"))
    now = int(time.time())
    text = "BUY XAUUSD NOW\nSL: 4040\nTP1: 4060"
    bridge.handle_message(SOURCE, 1, text, now)
    assert _actions(bridge) == ["NEW"]
    # Repost of identical signal under a new message id -> duplicate.
    bridge.handle_message(SOURCE, 2, text, now)
    assert _actions(bridge) == ["NEW"]
    # Edit of the original message with changed SL -> EDIT, not blocked
    # by the already-processed original id.
    bridge.handle_message(SOURCE, 1, "BUY XAUUSD NOW\nSL: 4045\nTP1: 4060", now, edited=True)
    assert _actions(bridge) == ["EDIT", "NEW"]
    # Same edit again (unchanged levels) -> ignored.
    bridge.handle_message(SOURCE, 1, "BUY XAUUSD NOW\nSL: 4045\nTP1: 4060", now, edited=True)
    assert _actions(bridge) == ["EDIT", "NEW"]


def test_bridge_gate_closed_blocks_new_but_allows_close(tmp_path, monkeypatch):
    bridge = _make_bridge(tmp_path, monkeypatch, lambda common: (True, "ok"))
    now = int(time.time())
    bridge.handle_message(SOURCE, 1, "BUY XAUUSD NOW\nSL: 4040\nTP1: 4060", now)
    assert _actions(bridge) == ["NEW"]
    # Gate closes: NEW is blocked, CLOSE still goes through.
    monkeypatch.setattr(bridge_module, "allow_new_intake",
                        lambda common: (False, "master_armed is OFF"))
    bridge.handle_message(SOURCE, 2, "BUY XAUUSD NOW\nSL: 4030\nTP1: 4050", now)
    assert _actions(bridge) == ["NEW"]
    bridge.handle_message(SOURCE, 3, "CLOSE BUY XAUUSD", now)
    assert _actions(bridge) == ["CLOSE", "NEW"]


def test_bridge_gate_import_failure_is_closed(tmp_path, monkeypatch):
    # allow_new_intake=None simulates the shared-module import failing.
    bridge = _make_bridge(tmp_path, monkeypatch, None)
    now = int(time.time())
    bridge.handle_message(SOURCE, 1, "BUY XAUUSD NOW\nSL: 4040\nTP1: 4060", now)
    assert _actions(bridge) == []


# --- 7. gate fail-closed ---------------------------------------------------------

def test_gate_missing_trade_mode_fail_closed(tmp_path):
    write_control(tmp_path, {"master_armed": True, "sources": []})
    write_ea_status(tmp_path, {"symbol": "XAUUSD"})  # no trade_mode
    ok, _ = allow_new_intake(tmp_path)
    assert ok is False
    write_ea_status(tmp_path, {"trade_mode": "", "symbol": "XAUUSD"})
    ok, _ = allow_new_intake(tmp_path)
    assert ok is False
    write_ea_status(tmp_path, {"trade_mode": "REAL", "symbol": "XAUUSD"})
    ok, _ = allow_new_intake(tmp_path)
    assert ok is False
    write_ea_status(tmp_path, {"trade_mode": "DEMO", "symbol": "XAUUSD"})
    ok, reason = allow_new_intake(tmp_path)
    assert ok is True, reason


# --- 8. roulette ------------------------------------------------------------------

def _roulette(tmp_path, config):
    db = Database(tmp_path / "roulette.db")
    MigrationRunner(db).migrate()
    mgr = RouletteManager(db, config, AccountRouletteTrigger(trigger_pct=0.0))
    return db, mgr


def test_roulette_combined_reaches_max_order_count(tmp_path):
    # Clarified rules: win = +1 step (never doubling), loss = -1 step.
    db, mgr = _roulette(tmp_path, RouletteConfig(
        enabled=True, model="combined", max_steps=50, max_order_count=8))
    mgr.activate_source("src")
    steps = []
    for _ in range(9):
        res = mgr.on_batch_result("src", net_profit=100.0, risk_money=50.0)
        steps.append(res["step_after"])
    assert steps == [2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert mgr.order_count("src") == 8  # order count capped separately
    # Risk % capped at max_risk_pct=2.0, so volume ratio caps at 2.0/0.5=4.
    assert mgr.current_risk_pct("src") == 2.0
    assert mgr.volume_multiplier("src") == 4.0
    db.close()


def test_engine_process_signal_market_edit_and_rr(tmp_path):
    """End-to-end dry-run: market entry from tick, repost/edit dedupe, RR gate."""
    pytest.importorskip("fastapi")
    pytest.importorskip("keyring")
    import asyncio
    import json

    from engine.main import NixoEngine
    from engine.pipeline.base import Decision

    async def run():
        profile = tmp_path / "engine.local.json"
        profile.write_text(json.dumps({
            "engine.mode": "dry_run", "telegram.enabled": False,
            "engine.signal_processing_enabled": True,
        }))
        eng = NixoEngine(tmp_path / "data", profile_path=str(profile))
        await eng.start()
        try:
            # Config wiring: defaults present.
            assert eng.config.get("trading.commission_per_lot") == 14.6
            assert eng.config.get("trading.min_net_rr") == 1.0
            assert eng.config.get("trading.fixed_lot") == 0.01
            assert eng.config.get("roulette.max_order_count") == 8
            eng.repos.upsert_source({
                "id": "src1", "name": "S", "source_type": "telegram",
                "enabled": True, "allowed_symbols": ["XAUUSD"],
                "signal_validity_seconds": 180,
            })
            now = int(time.time())

            async def ps(text, mid, edit=False):
                return await eng.process_signal(
                    "src1", "src1", text, now, is_edit=edit, message_id=mid)

            # Market signal sized from the live tick (fake ask 4052).
            r = await ps("BUY XAUUSD NOW\nSL: 4040\nTP1: 4070", 1)
            assert r.decision == Decision.ACCEPT, r.reason
            # Repost -> duplicate; edit with changed SL -> accepted;
            # unchanged edit -> duplicate.
            r = await ps("BUY XAUUSD NOW\nSL: 4040\nTP1: 4070", 2)
            assert r.decision == Decision.DUPLICATE
            r = await ps("BUY XAUUSD NOW\nSL: 4045\nTP1: 4070", 1, edit=True)
            assert r.decision == Decision.ACCEPT, r.reason
            r = await ps("BUY XAUUSD NOW\nSL: 4045\nTP1: 4070", 1, edit=True)
            assert r.decision == Decision.DUPLICATE
            # Net RR below 1.0 -> rejected.
            r = await ps("BUY XAUUSD ENTRY 4050 SL 4040 TP 4055", 4)
            assert r.decision == Decision.REJECT
            assert "net RR" in r.reason
            # No tick -> market signal rejected, no hardcoded entry fallback.
            eng.adapter._ticks.clear()
            r = await ps("BUY XAUUSD NOW\nSL: 4030\nTP1: 4080", 7)
            assert r.decision == Decision.REJECT
            assert "tick" in r.reason
        finally:
            await eng.stop()

    asyncio.run(run())


def test_roulette_disabled_flag_checked(tmp_path):
    db, mgr = _roulette(tmp_path, RouletteConfig(
        enabled=False, model="combined", base_risk_pct=0.5))
    mgr.activate_source("src")
    mgr.get_state("src").step = 4
    assert mgr.volume_multiplier("src") == 1.0
    assert mgr.order_count("src") == 1
    assert mgr.current_risk_pct("src") == 0.5
    res = mgr.on_batch_result("src", net_profit=100.0, risk_money=50.0)
    assert res["action"] == "disabled"
    assert res["step_after"] == 4
    db.close()
