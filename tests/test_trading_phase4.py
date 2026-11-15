"""Phase 4 trading module tests: position manager, roulette, limits, reconciliation."""

import sys
import asyncio
from pathlib import Path
import tempfile
import os

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from engine.adapters.execution.base import (  # noqa: E402
    AccountInfo,
    OrderSide,
    OrderType,
    OrderRequest,
    PositionInfo,
    SymbolInfo,
    Tick,
)
from engine.adapters.execution.fake import FakeAdapter  # noqa: E402
from engine.pipeline.base import ParsedSignal  # noqa: E402
from engine.pipeline.risk import SizingResult, SizingMethod  # noqa: E402
from engine.store.db import Database, MigrationRunner, Repositories  # noqa: E402
from engine.trading.limits import LimitConfig, LimitManager  # noqa: E402
from engine.trading.position_manager import (  # noqa: E402
    PositionManager,
    PositionSnapshot,
    SubOrder,
    OrderSet,
)
from engine.trading.roulette import (  # noqa: E402
    RouletteConfig,
    RouletteManager,
    AccountRouletteTrigger,
)
from engine.trading.reconciliation import (  # noqa: E402
    EAConflictGuard,
    Reconciler,
)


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


def _parsed_signal(symbol="XAUUSD", side="BUY", entry=4050.0, sl=4040.0, tp1=4060.0, tp2=4070.0, tp3=4080.0, signal_id="sig-1"):
    return ParsedSignal(
        signal_id=signal_id,
        symbol=symbol,
        side=side,
        order_kind="MARKET",
        entry=entry,
        sl=sl,
        tp1=tp1,
        tp2=tp2,
        tp3=tp3,
    )


def _sizing(lots=0.5, risk_money=50.0, stop_distance=10.0):
    return SizingResult(
        lots=lots,
        risk_money=risk_money,
        stop_distance=stop_distance,
        method=SizingMethod.PERCENT_RISK,
    )


def _symbol_info(symbol="XAUUSD", contract_size=100.0, tick_value=1.0, point=0.01, digits=2):
    return SymbolInfo(
        symbol=symbol,
        base_symbol=symbol,
        suffix="",
        digits=digits,
        point=point,
        tick_size=0.01,
        tick_value=tick_value,
        contract_size=contract_size,
        volume_min=0.01,
        volume_max=1000.0,
        volume_step=0.01,
        trade_mode="full",
        visible=True,
        tradable=True,
        market_open=True,
        spread=2.0,
        stops_level=0.0,
        freeze_level=0.0,
        filling_modes=[1, 2],
        margin_mode="retail_hedging",
    )


def _account(equity=10000.0, balance=10000.0, login=123456):
    return AccountInfo(
        login=login,
        trade_mode="demo",
        trade_allowed=True,
        trade_expert=True,
        balance=balance,
        equity=equity,
        margin=0.0,
        free_margin=equity,
        margin_level=0.0,
        currency="USD",
        server="FakeServer",
        name="Fake Account",
    )


def _position(ticket, symbol="XAUUSD", side=OrderSide.BUY, volume=0.1, price_open=4050.0, sl=4040.0, tp=4060.0, profit=10.0, magic=20260000, time=None):
    import time as _t
    return PositionInfo(
        ticket=ticket,
        symbol=symbol,
        type=side,
        volume=volume,
        price_open=price_open,
        sl=sl,
        tp=tp,
        price_current=price_open + profit,
        profit=profit,
        swap=0.0,
        comment="",
        magic=magic,
        time=time or int(_t.time()),
    )


# ---------------------------------------------------------------------------
# PositionManager tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_position_manager_expand_signal_single_order():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=20260000, dry_run=True)
        signal = _parsed_signal()
        sizing = _sizing(lots=1.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "src-1", "SrcAlias", sizing, count=1)
        assert order_set.signal_id == "sig-1"
        assert order_set.source_id == "src-1"
        assert order_set.source_alias == "SrcAlias"
        assert order_set.symbol == "XAUUSD"
        assert order_set.total_volume == 1.0
        assert len(order_set.sub_orders) == 1
        sub = order_set.sub_orders[0]
        assert isinstance(sub, SubOrder)
        assert sub.volume == 1.0
        assert sub.side == OrderSide.BUY
        assert sub.tp == 4060.0
        assert sub.sl == 4040.0
        assert sub.magic == 20260000
        assert sub.comment.startswith("NX|")
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_expand_signal_multi_order_split_tps():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=20260000, dry_run=True)
        signal = _parsed_signal(tp1=4060.0, tp2=4070.0, tp3=4080.0)
        sizing = _sizing(lots=3.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "src-1", "Alias", sizing, count=3)
        assert len(order_set.sub_orders) == 3
        # volumes split equally
        vols = sorted([o.volume for o in order_set.sub_orders])
        assert vols == [1.0, 1.0, 1.0]
        # TPs assigned in order
        tps = [o.tp for o in order_set.sub_orders]
        assert tps == [4060.0, 4070.0, 4080.0]
        # comments unique per index
        comments = [o.comment for o in order_set.sub_orders]
        assert len(set(comments)) == 3
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_expand_signal_count_exceeds_tps_reuses_last_tp():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=1, dry_run=True)
        signal = _parsed_signal(tp1=4060.0, tp2=0.0, tp3=0.0)  # only one TP
        sizing = _sizing(lots=1.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "s", "a", sizing, count=5)
        assert len(order_set.sub_orders) == 5
        assert all(o.tp == 4060.0 for o in order_set.sub_orders)
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_apply_break_even_tightens_buy_sl():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=1, dry_run=True)
        signal = _parsed_signal(entry=4050.0, sl=4040.0, tp1=4060.0)
        sizing = _sizing(lots=1.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "s", "a", sizing, count=1)
        sub = order_set.sub_orders[0]
        sub.status = "filled"
        sub.ticket = 50001
        sub.price = 4050.0

        info = _symbol_info()
        # Price moved up by more than trigger (1 pip = 0.01); trigger 10 pips => 4050 + 0.10 = 4050.10
        reqs = pm.apply_break_even(order_set, info, current_price=4051.0, be_trigger_pips=10.0)
        assert len(reqs) == 1
        assert sub.sl == 4050.0  # moved to entry
        assert reqs[0].sl == 4050.0
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_apply_break_even_no_tighten_below_trigger():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=1, dry_run=True)
        signal = _parsed_signal(entry=4050.0, sl=4040.0, tp1=4060.0)
        sizing = _sizing(lots=1.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "s", "a", sizing, count=1)
        sub = order_set.sub_orders[0]
        sub.status = "filled"
        sub.ticket = 50001
        sub.price = 4050.0

        info = _symbol_info()
        # Price only moved 1 pip, trigger is 10 pips -> no change
        reqs = pm.apply_break_even(order_set, info, current_price=4050.01, be_trigger_pips=10.0)
        assert len(reqs) == 0
        assert sub.sl == 4040.0  # unchanged
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_apply_atr_trailing_tightens_buy_sl():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=1, dry_run=True)
        signal = _parsed_signal(entry=4050.0, sl=4040.0, tp1=4060.0)
        sizing = _sizing(lots=1.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "s", "a", sizing, count=1)
        sub = order_set.sub_orders[0]
        sub.status = "filled"
        sub.ticket = 50001
        sub.price = 4050.0

        info = _symbol_info()
        atr = 5.0
        # price 4060, entry 4050 => profit 10 pips >= lock_in 0
        # candidate = 4060 - 5*1.2 = 4054 > sl 4040 -> tighten to 4054
        reqs = pm.apply_atr_trailing(order_set, info, current_price=4060.0, atr=atr, trail_multiplier=1.2, lock_in_pips=0.0)
        assert len(reqs) == 1
        assert sub.sl == 4054.0
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_apply_atr_trailing_never_loosens():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=1, dry_run=True)
        signal = _parsed_signal(entry=4050.0, sl=4045.0, tp1=4060.0)
        sizing = _sizing(lots=1.0)
        order_set = pm.expand_signal_to_sub_orders(signal, "s", "a", sizing, count=1)
        sub = order_set.sub_orders[0]
        sub.status = "filled"
        sub.ticket = 50001
        sub.price = 4050.0

        info = _symbol_info()
        atr = 1.0
        # candidate = 4060 - 1.2 = 4058.8, which is > sl 4045 -> tighten
        reqs = pm.apply_atr_trailing(order_set, info, current_price=4060.0, atr=atr, trail_multiplier=1.2, lock_in_pips=0.0)
        assert sub.sl == 4058.8
        # Now price drops but sl stays (never loosens)
        reqs2 = pm.apply_atr_trailing(order_set, info, current_price=4055.0, atr=atr, trail_multiplier=1.2, lock_in_pips=0.0)
        # candidate = 4055 - 1.2 = 4053.8 < sl 4058.8 -> no tighten
        assert sub.sl == 4058.8
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_position_manager_record_and_list_positions():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        pm = PositionManager(adapter, magic=1, dry_run=True)
        snap = PositionSnapshot(
            ticket=1001,
            symbol="XAUUSD",
            side=OrderSide.BUY,
            volume=0.1,
            price_open=4050.0,
            sl=4040.0,
            tp=4060.0,
            price_current=4055.0,
            profit=50.0,
            magic=1,
            comment="test",
            time=1000,
        )
        pm.record_position(snap)
        assert pm.get_position(1001) is not None
        assert pm.get_position(1001).profit == 50.0
        assert len(pm.list_positions()) == 1
        assert pm.remove_position(1001) is True
        assert pm.get_position(1001) is None
        db.close()
    finally:
        _cleanup(path)


# ---------------------------------------------------------------------------
# Roulette tests
# ---------------------------------------------------------------------------

def _make_roulette(db_path: Path, config=None, equity=10000.0):
    db = _init_db(db_path)
    repos = Repositories(db)
    config = config or RouletteConfig()
    trigger = AccountRouletteTrigger(baseline_equity=equity)
    mgr = RouletteManager(db, config, trigger)
    return db, mgr, trigger


def test_roulette_volume_multiplier_inactive_defaults_one():
    path = _make_db()
    try:
        db, mgr, _ = _make_roulette(path)
        # not activated
        assert mgr.volume_multiplier("src-a") == 1.0
        assert mgr.order_count("src-a") == 1
        db.close()
    finally:
        _cleanup(path)


def test_roulette_volume_multiplier_activated_steps():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume", base_risk_pct=0.5, max_steps=3, volume_step_factor=1.0))
        mgr.activate_source("src-a")
        # step 1 -> multiplier 1.0
        assert mgr.volume_multiplier("src-a") == 1.0
        mgr.get_state("src-a").step = 2
        assert mgr.volume_multiplier("src-a") == 2.0  # 1 + 1*(2-1)
        mgr.get_state("src-a").step = 3
        assert mgr.volume_multiplier("src-a") == 3.0
        db.close()
    finally:
        _cleanup(path)


def test_roulette_order_count_steps():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="order", max_steps=3))
        mgr.activate_source("src-b")
        assert mgr.order_count("src-b") == 1
        mgr.get_state("src-b").step = 2
        assert mgr.order_count("src-b") == 2
        mgr.get_state("src-b").step = 4  # above max, clamped in on_batch_result; direct set just reads
        assert mgr.order_count("src-b") == 4  # getter reads raw step
        db.close()
    finally:
        _cleanup(path)


def test_roulette_on_batch_result_win_increases_step():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume", base_risk_pct=0.5, max_steps=3, volume_step_factor=1.0))
        mgr.activate_source("src-w")
        res = mgr.on_batch_result("src-w", net_profit=100.0, risk_money=50.0)
        assert res["action"] == "win"
        assert res["step_after"] == 2  # 1 -> 2
        assert res["step_before"] == 1
        db.close()
    finally:
        _cleanup(path)


def test_roulette_on_batch_result_loss_decreases_step():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume", base_risk_pct=0.5, max_steps=3))
        mgr.activate_source("src-l")
        mgr.get_state("src-l").step = 3
        res = mgr.on_batch_result("src-l", net_profit=-100.0, risk_money=50.0)
        assert res["action"] == "loss"
        assert res["step_after"] == 2  # 3 -> 2
        db.close()
    finally:
        _cleanup(path)


def test_roulette_on_batch_result_flat_no_change():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume", base_risk_pct=0.5, max_steps=3))
        mgr.activate_source("src-f")
        mgr.get_state("src-f").step = 2
        # profit 5 < 0.15 * 50 = 7.5 -> flat
        res = mgr.on_batch_result("src-f", net_profit=5.0, risk_money=50.0)
        assert res["action"] == "flat"
        assert res["step_after"] == 2  # unchanged
        db.close()
    finally:
        _cleanup(path)


def test_roulette_not_activated_no_change():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume"))
        res = mgr.on_batch_result("src-na", net_profit=100.0, risk_money=50.0)
        assert res["activated"] is False
        assert res["action"] == "not_activated"
        db.close()
    finally:
        _cleanup(path)


def test_roulette_current_risk_pct_capped():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume", base_risk_pct=0.5, max_risk_pct=1.0, max_steps=10))
        mgr.activate_source("src-r")
        mgr.get_state("src-r").step = 5
        # base 0.5 * 5 = 2.5, capped at 1.0
        assert mgr.current_risk_pct("src-r") == 1.0
        db.close()
    finally:
        _cleanup(path)


def test_roulette_account_trigger_activates_on_gain():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True))
        # baseline 10000, trigger 3%
        assert trigger.activated is False
        assert trigger.check_activate(10200.0) is False  # 2% < 3%
        assert trigger.check_activate(10300.0) is True   # 3% >= 3%
        assert trigger.activated is True
        assert trigger.activated_at is not None
        db.close()
    finally:
        _cleanup(path)


def test_roulette_account_trigger_reset_epoch():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True))
        trigger.reset_epoch(12000.0)
        assert trigger.baseline_equity == 12000.0
        assert trigger.activated is False
        assert trigger.check_activate(12300.0) is False  # 2.5% < 3%
        assert trigger.activated is False
        assert trigger.check_activate(12360.0) is True  # exactly 3%
        db.close()
    finally:
        _cleanup(path)


def test_roulette_deactivate_resets_step():
    path = _make_db()
    try:
        db, mgr, trigger = _make_roulette(path, config=RouletteConfig(enabled=True, model="volume", max_steps=3))
        mgr.activate_source("src-d")
        mgr.get_state("src-d").step = 3
        mgr.deactivate_source("src-d")
        state = mgr.get_state("src-d")
        assert state.activated is False
        assert state.step == 1
        db.close()
    finally:
        _cleanup(path)


# ---------------------------------------------------------------------------
# Limits tests
# ---------------------------------------------------------------------------

def _limits_db_with_history(path: Path, trades_today=None):
    db = _init_db(path)
    # create trade_history table if not present (limits references it)
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS trade_history (
            id TEXT PRIMARY KEY,
            login INTEGER NOT NULL,
            symbol TEXT NOT NULL,
            type TEXT NOT NULL,
            volume REAL NOT NULL,
            price REAL NOT NULL,
            profit REAL NOT NULL,
            time INTEGER NOT NULL
        )
        """
    )
    db.commit()
    if trades_today:
        import time as _t
        now = int(_t.time())
        for idx, t in enumerate(trades_today):
            db.execute(
                "INSERT INTO trade_history (id, login, symbol, type, volume, price, profit, time) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (f"th-{idx}", 123456, "XAUUSD", "BUY", t["volume"], t["price"], t["profit"], now - 100),
            )
        db.commit()
    return db


def test_limits_new_position_ok():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True, max_positions=10, max_open_risk_pct=5.0, max_daily_loss_pct=3.0, max_drawdown_pct=10.0, max_trades_per_day=100, max_exposure_per_symbol_pct=20.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = []
        info = _symbol_info()
        res = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.001, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res.allowed is True
        assert res.reason == "ok"
        db.close()
    finally:
        _cleanup(path)


def test_limits_blocks_max_positions():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True, max_positions=2, max_open_risk_pct=50.0, max_daily_loss_pct=50.0, max_drawdown_pct=50.0, max_trades_per_day=1000, max_exposure_per_symbol_pct=100.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = [_position(1, magic=1), _position(2, magic=1)]
        info = _symbol_info()
        res = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res.allowed is False
        assert res.reason == "max_positions"
        db.close()
    finally:
        _cleanup(path)


def test_limits_blocks_max_open_risk():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True, max_positions=100, max_open_risk_pct=1.0, max_daily_loss_pct=50.0, max_drawdown_pct=50.0, max_trades_per_day=1000, max_exposure_per_symbol_pct=100.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = []
        info = _symbol_info()
        # volume 1.0, stop distance 10, tick_value 1 => risk = 10 cash = 0.1% of equity -> ok
        # volume 100 => risk = 1000 cash = 10% > 1% -> blocked
        res = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 100.0, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res.allowed is False
        assert res.reason == "max_open_risk"
        db.close()
    finally:
        _cleanup(path)


def test_limits_blocks_max_daily_loss():
    path = _make_db()
    try:
        db = _limits_db_with_history(path, trades_today=[{"volume": 0.1, "price": 4050.0, "profit": -500.0}])  # 5% loss
        cfg = LimitConfig(enabled=True, max_positions=100, max_open_risk_pct=50.0, max_daily_loss_pct=3.0, max_drawdown_pct=50.0, max_trades_per_day=1000, max_exposure_per_symbol_pct=1000.0, max_total_exposure_pct=1000.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = []
        info = _symbol_info()
        res = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res.allowed is False
        assert res.reason == "max_daily_loss"
        db.close()
    finally:
        _cleanup(path)


def test_limits_blocks_max_drawdown():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True, max_positions=100, max_open_risk_pct=50.0, max_daily_loss_pct=50.0, max_drawdown_pct=5.0, max_trades_per_day=1000, max_exposure_per_symbol_pct=100.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=9000.0)  # peak will be set to 9000 then...
        positions = []
        info = _symbol_info()
        # First call sets peak to 9000, dd=0. Second call with lower equity -> dd
        lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        account_low = _account(equity=8000.0)
        res = lm.evaluate_new_position(account_low, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        # dd = (9000-8000)/9000 = 11.1% > 5% -> blocked
        assert res.allowed is False
        assert res.reason == "max_drawdown"
        db.close()
    finally:
        _cleanup(path)


def test_limits_blocks_max_trades_per_day():
    path = _make_db()
    try:
        db = _limits_db_with_history(path, trades_today=[{"volume": 0.1, "price": 4050.0, "profit": 0.0}] * 150)
        cfg = LimitConfig(enabled=True, max_positions=100, max_open_risk_pct=50.0, max_daily_loss_pct=50.0, max_drawdown_pct=50.0, max_trades_per_day=100, max_exposure_per_symbol_pct=100.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = []
        info = _symbol_info()
        res = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res.allowed is False
        assert res.reason == "max_trades_per_day"
        db.close()
    finally:
        _cleanup(path)


def test_limits_blocks_exposure_per_symbol():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True, max_positions=100, max_open_risk_pct=50.0, max_daily_loss_pct=50.0, max_drawdown_pct=50.0, max_trades_per_day=1000, max_exposure_per_symbol_pct=10.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        # existing exposure: volume 1.0 * price 4050 * contract 100 = 405000 = 405% of equity -> already over
        positions = [_position(1, volume=1.0, price_open=4050.0, magic=1)]
        info = _symbol_info()
        res = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res.allowed is False
        assert res.reason == "max_exposure_per_symbol"
        db.close()
    finally:
        _cleanup(path)


def test_limits_reducing_only_blocks_new_allows_close():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True, allow_reducing_only=True, max_positions=100, max_open_risk_pct=50.0, max_daily_loss_pct=50.0, max_drawdown_pct=50.0, max_trades_per_day=1000, max_exposure_per_symbol_pct=100.0, max_total_exposure_pct=100.0)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = []
        info = _symbol_info()
        res_new = lm.evaluate_new_position(account, positions, [], "XAUUSD", OrderSide.BUY, 0.1, 4050.0, 4040.0, info, tick_value_per_lot=1.0)
        assert res_new.allowed is False
        assert res_new.reason == "reducing_only_mode"
        res_close = lm.evaluate_close(1)
        assert res_close.allowed is True
        db.close()
    finally:
        _cleanup(path)


def test_limits_snapshot():
    path = _make_db()
    try:
        db = _limits_db_with_history(path)
        cfg = LimitConfig(enabled=True)
        lm = LimitManager(cfg, db)
        account = _account(equity=10000.0)
        positions = [_position(1, volume=0.1, price_open=4050.0, magic=1)]
        info_map = {"XAUUSD": _symbol_info()}
        snap = lm.snapshot(account, positions, info_map, {"XAUUSD": 1.0})
        assert snap.positions_count == 1
        assert "XAUUSD" in snap.exposure_per_symbol
        assert snap.total_exposure_pct >= 0
        db.close()
    finally:
        _cleanup(path)


# ---------------------------------------------------------------------------
# Reconciliation / EA conflict guard tests
# ---------------------------------------------------------------------------

def test_ea_conflict_guard_no_file_no_conflict(tmp_path):
    p = tmp_path / "ea_status.json"
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is False
    assert guard.conflict() is None


def test_ea_conflict_guard_ea_stopped_no_conflict(tmp_path):
    p = tmp_path / "ea_status.json"
    p.write_text(json_dumps := __import__('json').dumps({"magic": 20260000, "state": "stopped", "login": 1}), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is False


def test_ea_conflict_guard_same_magic_active_conflict(tmp_path):
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({"magic": 20260000, "state": "running", "login": 1}), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is True
    conflict = guard.conflict()
    assert conflict is not None
    assert conflict["conflict"] is True
    assert conflict["ea_magic"] == 20260000


def test_ea_conflict_guard_different_magic_no_conflict(tmp_path):
    p = tmp_path / "ea_status.json"
    p.write_text(__import__('json').dumps({"magic": 99999, "state": "running", "login": 1}), encoding="utf-8")
    guard = EAConflictGuard(p, engine_magic=20260000)
    assert guard.is_blocked() is False


@pytest.mark.asyncio
async def test_reconcile_matches_broker_positions_to_engine_orders():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        # seed a broker position with our magic
        adapter._positions[90001] = PositionInfo(
            ticket=90001,
            symbol="XAUUSD",
            type=OrderSide.BUY,
            volume=0.1,
            price_open=4050.0,
            sl=4040.0,
            tp=4060.0,
            price_current=4055.0,
            profit=50.0,
            swap=0.0,
            comment="NX|SrcAlias|abcd1234|1",
            magic=20260000,
            time=1000,
        )
        # seed an engine order referencing ticket 90001
        repos = Repositories(db)
        repos.upsert_order({
            "id": "ord-1",
            "signal_id": "sig-1",
            "magic": 20260000,
            "source_alias": "SrcAlias",
            "ticket": 90001,
            "symbol": "XAUUSD",
            "type": "BUY",
            "volume": 0.1,
            "price": 4050.0,
            "sl": 4040.0,
            "tp": 4060.0,
            "comment": "NX|SrcAlias|abcd1234|1",
            "status": "filled",
            "dry_run": True,
        })
        rec = Reconciler(adapter, db, magic=20260000)
        result = await rec.reconcile()
        assert result.matched_count == 1
        assert len(result.orphans) == 0
        assert len(result.engine_orphans) == 0
        assert result.summary["our_positions"] == 1
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_reconcile_orphan_broker_position():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        adapter._positions[90002] = PositionInfo(
            ticket=90002,
            symbol="XAUUSD",
            type=OrderSide.BUY,
            volume=0.1,
            price_open=4050.0,
            sl=4040.0,
            tp=4060.0,
            price_current=4055.0,
            profit=50.0,
            swap=0.0,
            comment="orphan",
            magic=20260000,
            time=1000,
        )
        rec = Reconciler(adapter, db, magic=20260000)
        result = await rec.reconcile()
        assert result.matched_count == 0
        assert len(result.orphans) == 1
        assert result.orphans[0].ticket == 90002
        assert result.orphans[0].status == "orphan"
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_reconcile_engine_orphan_order_no_broker_ticket():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        repos = Repositories(db)
        repos.upsert_order({
            "id": "ord-orphan",
            "signal_id": "sig-orphan",
            "magic": 20260000,
            "source_alias": "SrcAlias",
            "ticket": 90003,
            "symbol": "XAUUSD",
            "type": "BUY",
            "volume": 0.1,
            "price": 4050.0,
            "sl": 4040.0,
            "tp": 4060.0,
            "comment": "x",
            "status": "filled",
            "dry_run": True,
        })
        rec = Reconciler(adapter, db, magic=20260000)
        result = await rec.reconcile()
        assert "sig-orphan" in result.engine_orphans or "ord-orphan" in result.engine_orphans
        db.close()
    finally:
        _cleanup(path)


@pytest.mark.asyncio
async def test_reconcile_blocks_on_ea_conflict(tmp_path):
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        await adapter.initialize()
        ea_status = tmp_path / "ea_status.json"
        ea_status.write_text(__import__('json').dumps({"magic": 20260000, "state": "running", "login": 1}), encoding="utf-8")
        guard = EAConflictGuard(ea_status, engine_magic=20260000)
        rec = Reconciler(adapter, db, magic=20260000, ea_guard=guard)
        result = await rec.reconcile()
        assert len(result.conflicts) == 1
        db.close()
    finally:
        _cleanup(path)


def test_reconciler_health():
    path = _make_db()
    try:
        db = _init_db(path)
        adapter = FakeAdapter()
        rec = Reconciler(adapter, db, magic=20260000)
        h = rec.health()
        assert h["magic"] == 20260000
        assert h["ea_blocked"] is False
        db.close()
    finally:
        _cleanup(path)
