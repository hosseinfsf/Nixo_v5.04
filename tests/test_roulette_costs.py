"""Regression tests: clarified roulette rules + costs inside the risk cap.

Rules: base 0.5%, step +0.5%, activate at +3% balance vs principal,
win +1 step / loss -1 step (floor base), reset after 50 steps,
halt new trades at -5% vs principal, risk base = current balance,
each stop = step amount with commission+spread+slippage inside it.
"""

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline.risk import SizingMethod, compute_lots  # noqa: E402
from engine.pipeline.validate import cost_distance, net_rr  # noqa: E402
from engine.store.db import Database, MigrationRunner  # noqa: E402
from engine.trading.roulette import (  # noqa: E402
    AccountRouletteTrigger,
    RouletteConfig,
    RouletteManager,
)


def _mgr(tmp_path, config=None, trigger=None):
    db = Database(tmp_path / "roulette.db")
    MigrationRunner(db).migrate()
    mgr = RouletteManager(
        db,
        config or RouletteConfig(enabled=True, model="volume"),
        trigger or AccountRouletteTrigger(baseline_equity=10000.0),
    )
    return db, mgr


# --- ladder percent ---------------------------------------------------------

def test_ladder_risk_pct_steps_floor_and_cap(tmp_path):
    db, mgr = _mgr(tmp_path)
    mgr.activate_source("s")
    expected = {1: 0.5, 2: 1.0, 3: 1.5, 4: 2.0, 5: 2.0, 50: 2.0}  # cap 2.0
    for step, pct in expected.items():
        mgr.get_state("s").step = step
        assert mgr.current_risk_pct("s") == pct
    # Configurable cap / step size.
    mgr.set_config(RouletteConfig(enabled=True, base_risk_pct=0.5,
                                  step_size_pct=0.25, max_risk_pct=3.0))
    mgr.get_state("s").step = 3
    assert mgr.current_risk_pct("s") == 1.0  # 0.5 + 2*0.25
    # Cap below base never goes under the base floor.
    mgr.set_config(RouletteConfig(enabled=True, base_risk_pct=0.5, max_risk_pct=0.1))
    assert mgr.current_risk_pct("s") == 0.5
    db.close()


def test_base_risk_before_activation_and_risk_money_on_balance(tmp_path):
    db, mgr = _mgr(tmp_path)
    # Not activated: base percent of current balance.
    assert mgr.current_risk_pct("s") == 0.5
    assert mgr.current_risk_money("s", 10300.0) == pytest.approx(51.5)
    mgr.activate_source("s")
    mgr.get_state("s").step = 2
    assert mgr.current_risk_money("s", 10300.0) == pytest.approx(103.0)
    db.close()


def test_win_loss_flat_and_floor(tmp_path):
    db, mgr = _mgr(tmp_path)
    mgr.activate_source("s")
    assert mgr.on_batch_result("s", -100.0, 50.0)["step_after"] == 1  # floor
    assert mgr.on_batch_result("s", 100.0, 50.0)["step_after"] == 2
    assert mgr.on_batch_result("s", 5.0, 50.0)["action"] == "flat"
    assert mgr.get_state("s").step == 2
    assert mgr.on_batch_result("s", -100.0, 50.0)["step_after"] == 1
    db.close()


def test_reset_after_50_steps(tmp_path):
    db, mgr = _mgr(tmp_path)
    mgr.activate_source("s")
    mgr.get_state("s").step = 49
    assert mgr.on_batch_result("s", 100.0, 50.0)["step_after"] == 50
    res = mgr.on_batch_result("s", 100.0, 50.0)
    assert res["action"] == "win_reset"
    assert res["step_after"] == 1
    assert mgr.current_risk_pct("s") == 0.5
    db.close()


# --- trigger / halt -----------------------------------------------------------

def test_trigger_plus3_and_halt_minus5_vs_principal(tmp_path):
    db, mgr = _mgr(tmp_path)
    sync = mgr.sync_account("s", 10299.0)
    assert sync["activated"] is False and sync["halted"] is False
    assert mgr.current_risk_pct("s") == 0.5
    sync = mgr.sync_account("s", 10300.0)  # exactly +3%
    assert sync["activated"] is True
    assert mgr.get_state("s").activated is True
    # Halt: realized balance -5%, and floating equity -5% both block new.
    assert mgr.sync_account("s", 9500.0)["halted"] is True
    assert mgr.sync_account("s", 9800.0, current_equity=9499.0)["halted"] is True
    assert mgr.sync_account("s", 9800.0, current_equity=9600.0)["halted"] is False
    db.close()


def test_principal_captured_from_first_balance(tmp_path):
    db, mgr = _mgr(tmp_path, trigger=AccountRouletteTrigger())
    sync = mgr.sync_account("s", 5000.0)
    assert sync["principal"] == 5000.0
    assert sync["gain_pct"] == 0.0
    assert mgr.sync_account("s", 5150.0)["activated"] is True  # +3%
    db.close()


# --- costs inside the cap: numeric example -----------------------------------
# Principal 10000, balance 10300 (+3% -> ladder on, step 1 = 0.5% = $51.50).
# XAUUSD stop $5.00, spread $0.20, slippage $0.10, commission $14.60/lot,
# tick_size 0.01, tick_value $1.
#   gross loss/lot = 5.00/0.01*1 = $500
#   cost/lot       = 0.30/0.01*1 + 14.60 = $44.60
#   net loss/lot   = $544.60 -> raw lots 51.50/544.60 = 0.09456 -> 0.09
#   net risk = $49.014 (gross $45.00 + costs $4.014) <= $51.50 step amount.

def test_sizing_costs_inside_cap_numeric_example():
    r = compute_lots(
        method=SizingMethod.PERCENT_RISK, equity=10300.0, risk_pct=0.5,
        risk_cash=0.0, fixed_lot=0.0, stop_distance=5.0, tick_value=1.0,
        tick_size=0.01, volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        commission_per_lot=14.6, spread_distance=0.20, slippage_distance=0.10,
    )
    assert r.lots == 0.09
    assert r.gross_loss_per_lot == pytest.approx(500.0)
    assert r.cost_per_lot == pytest.approx(44.6)
    assert r.loss_per_lot == pytest.approx(544.6)
    assert r.risk_money_gross == pytest.approx(45.0)
    assert r.cost_money == pytest.approx(4.014)
    assert r.risk_money == pytest.approx(49.014)
    assert r.risk_money <= 51.5  # never above the step amount


def test_net_rr_formula_with_costs():
    # costDist = 14.6*0.01/1 + 0.20 + 0.10 = 0.446
    cd = cost_distance(commission_per_lot=14.6, tick_value=1.0, tick_size=0.01,
                       spread_distance=0.20, slippage_distance=0.10)
    assert cd == pytest.approx(0.446)
    # Net 1:2 TP distance: tpDist = RR*(slDist+costDist)+costDist
    tp_dist = 2.0 * (5.0 + cd) + cd
    assert tp_dist == pytest.approx(11.338)
    assert net_rr(4050.0, 4045.0, 4050.0 + tp_dist, "BUY", cd) == pytest.approx(2.0)


def test_limits_open_risk_includes_costs(tmp_path):
    from engine.adapters.execution.base import AccountInfo, OrderSide, PositionInfo, SymbolInfo
    from engine.trading.limits import LimitConfig, LimitManager

    db = Database(tmp_path / "limits.db")
    MigrationRunner(db).migrate()
    lm = LimitManager(LimitConfig(max_open_risk_pct=5.0), db)
    account = AccountInfo(login=1, trade_mode="demo", trade_allowed=True,
                          trade_expert=True, balance=10000.0, equity=10000.0,
                          margin=0.0, free_margin=10000.0, margin_level=0.0,
                          currency="USD", server="s", name="n")
    si = SymbolInfo(symbol="XAUUSD", base_symbol="XAUUSD", suffix="", digits=2,
                    point=0.01, tick_size=0.01, tick_value=1.0, contract_size=100.0,
                    volume_min=0.01, volume_max=100.0, volume_step=0.01,
                    trade_mode="full", visible=True, tradable=True, market_open=True,
                    spread=20.0, stops_level=0.0, freeze_level=0.0,
                    filling_modes=[1], margin_mode="retail_hedging")
    pos = PositionInfo(ticket=1, symbol="XAUUSD", type=OrderSide.BUY, volume=0.1,
                       price_open=4050.0, sl=4045.0, tp=4060.0, price_current=4050.0,
                       profit=0.0, swap=0.0, comment="", magic=1, time=0)
    # Gross risk 0.1*500=50 (0.5%); with costs 0.1*544.6=54.46 (0.5446%).
    pct = lm._compute_open_risk_pct([pos], {"XAUUSD": si}, 10000.0)
    assert pct == pytest.approx(0.5446)
    db.close()


# --- engine wiring --------------------------------------------------------------

def _engine(tmp_path, profile_extra=None):
    pytest.importorskip("fastapi")
    pytest.importorskip("keyring")
    from engine.main import NixoEngine

    profile = {"engine.mode": "dry_run", "telegram.enabled": False,
               "engine.signal_processing_enabled": True}
    profile.update(profile_extra or {})
    path = tmp_path / "engine.local.json"
    path.write_text(json.dumps(profile))
    return NixoEngine(tmp_path / "data", profile_path=str(path))


def test_engine_defaults_and_roulette_sizing_and_halt(tmp_path):
    from engine.pipeline.base import Decision

    async def run():
        # Principal 9700 vs fake balance 10000 = +3.09% -> ladder active.
        eng = _engine(tmp_path, {"roulette.principal_balance": 9700.0})
        await eng.start()
        try:
            assert eng.config.get("trading.spread_distance") == 0.20
            assert eng.config.get("trading.slippage_distance") == 0.10
            assert eng.config.get("trading.commission_per_lot") == 14.6
            assert eng.config.get("roulette.trigger_pct") == 3.0
            assert eng.config.get("roulette.halt_pct") == 5.0
            assert eng.config.get("roulette.model") == "volume"
            assert eng.config.get("roulette.max_steps") == 50
            eng.repos.upsert_source({
                "id": "src1", "name": "S", "source_type": "telegram",
                "enabled": True, "allowed_symbols": ["XAUUSD"],
                "signal_validity_seconds": 180,
            })
            # Step 3 -> 1.5% of balance 10000 = $150 step amount.
            eng.roulette_manager.activate_source("src1")
            eng.roulette_manager.get_state("src1").step = 3
            now = int(time.time())
            r = await eng.process_signal(
                "src1", "src1", "BUY XAUUSD ENTRY 4050 SL 4045 TP 4070",
                now, message_id=1)
            assert r.decision == Decision.ACCEPT, r.reason
            assert eng.roulette_manager.current_risk_pct("src1") == 1.5

            # Halt: principal far above balance -> new trades rejected.
            eng.roulette_manager.account_trigger.baseline_equity = 11000.0
            r = await eng.process_signal(
                "src1", "src1", "BUY XAUUSD ENTRY 4050 SL 4045 TP 4070",
                now, message_id=2)
            assert r.decision == Decision.REJECT
            assert "halt" in r.reason
        finally:
            await eng.stop()

    asyncio.run(run())


# --- report gross vs net ---------------------------------------------------------

def test_report_gross_costs_net(tmp_path):
    sys.path.insert(0, str(ROOT / "reporting"))
    import nixo_report

    csv_path = tmp_path / "deals.csv"
    csv_path.write_text(
        "record_type,deal_ticket,position_id,magic,symbol,entry,deal_type,time,"
        "volume,price,profit,commission,swap,fee,comment,mode,strategy_id,"
        "source_hash,initial_sl,risk_money,planned_rr\n"
        "DEAL,1,10,1,XAUUSD,DEAL_ENTRY_IN,DEAL_TYPE_BUY,2026.12.24 10:00:00,"
        "0.10,4050,0,-0.73,0,0,c,STRATEGY,2,0,4045,54.46,2\n"
        "DEAL,2,10,1,XAUUSD,DEAL_ENTRY_OUT,DEAL_TYPE_SELL,2026.12.24 11:00:00,"
        "0.10,4061.338,113.38,-0.73,-0.20,0,c,STRATEGY,2,0,4045,54.46,2\n"
    )
    payload = nixo_report.make_report(csv_path, tmp_path / "out.html")
    trade = payload["trades"][0]
    assert trade["gross"] == pytest.approx(113.38)
    assert trade["costs"] == pytest.approx(1.66)
    assert trade["net"] == pytest.approx(111.72)
    assert payload["kpi"]["gross"] == pytest.approx(113.38)
    assert payload["kpi"]["costs"] == pytest.approx(1.66)
    assert payload["kpi"]["net"] == pytest.approx(111.72)


# --- EA static checks (no MQL5 compiler here) ------------------------------------

def test_ea_inputs_and_formulas_static():
    files = [ROOT / "mt5" / "Nixo_v5.04_TradingModes_AdvancedAnalytics.mq5",
             ROOT / "mt5" / "Nixo_v7.1_AdvancedAnalytics.mq5"]
    texts = [f.read_text(encoding="utf-8", errors="replace") for f in files]
    assert texts[0] == texts[1], "v5.04 and v7.1 EA copies must stay identical"
    ea = texts[0]
    for needle in [
        "InpBaseRisk       = 0.50",
        "InpRouletteStepPct",
        "InpMaxStep        = 50",
        "InpRouletteTrigger= 3.00",
        "InpHardStopPct    = 5.0",
        "InpRiskBaseMode = NIXO_BASE_BALANCE",
        "InpCommissionPerLotRT  = 14.6",
        "InpRiskSpreadPoints",
        "InpRiskSlippagePoints = 10",
        "g_BaseRisk + (g_Step - 1) * MathMax(0.0, InpRouletteStepPct)",
        "win_reset",
        "RiskSpreadDistance()",
        "gross_risk=",
        '"gross_profit","net_profit","total_costs"',
    ]:
        assert needle in ea, needle
    # No order-roulette doubling anywhere.
    assert "step*2" not in ea and "before*2" not in ea
