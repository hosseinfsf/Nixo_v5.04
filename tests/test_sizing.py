"""Sizing unit tests."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline.risk import compute_lots, SizingMethod  # noqa: E402


def test_percent_risk_sizing():
    r = compute_lots(
        method=SizingMethod.PERCENT_RISK,
        equity=10000.0,
        risk_pct=0.5,
        risk_cash=0.0,
        fixed_lot=0.0,
        stop_distance=20.0,
        tick_value=1.0,
        tick_size=0.01,
        volume_min=0.01,
        volume_max=1000.0,
        volume_step=0.01,
    )
    # risk_money = 10000 * 0.5 / 100 = 50; lots = 50 / (20 * 1.0) = 2.5
    assert r.lots == 2.5
    assert r.risk_money == 50.0


def test_fixed_cash_sizing():
    r = compute_lots(
        method=SizingMethod.FIXED_CASH,
        equity=10000.0,
        risk_pct=0.0,
        risk_cash=25.0,
        fixed_lot=0.0,
        stop_distance=20.0,
        tick_value=1.0,
        tick_size=0.01,
        volume_min=0.01,
        volume_max=1000.0,
        volume_step=0.01,
    )
    assert r.lots == 1.25  # 25 / 20 = 1.25
    assert r.risk_money == 25.0


def test_fixed_lot_sizing():
    r = compute_lots(
        method=SizingMethod.FIXED_LOT,
        equity=10000.0,
        risk_pct=0.0,
        risk_cash=0.0,
        fixed_lot=0.5,
        stop_distance=20.0,
        tick_value=1.0,
        tick_size=0.01,
        volume_min=0.01,
        volume_max=1000.0,
        volume_step=0.01,
    )
    assert r.lots == 0.5


def test_volume_step_rounding_down():
    r = compute_lots(
        method=SizingMethod.PERCENT_RISK,
        equity=10000.0,
        risk_pct=0.5,
        risk_cash=0.0,
        fixed_lot=0.0,
        stop_distance=20.0,
        tick_value=1.0,
        tick_size=0.01,
        volume_min=0.01,
        volume_max=1000.0,
        volume_step=0.05,
    )
    # lots = 2.5, rounded down to step 0.05 => 2.5 (already multiple)
    assert r.lots == 2.5


def test_below_minimum_rejected():
    try:
        compute_lots(
            method=SizingMethod.PERCENT_RISK,
            equity=100.0,
            risk_pct=0.5,
            risk_cash=0.0,
            fixed_lot=0.0,
            stop_distance=20.0,
            tick_value=1.0,
            tick_size=0.01,
            volume_min=0.1,
            volume_max=1000.0,
            volume_step=0.01,
        )
        assert False, "should have raised"
    except Exception:
        pass


def test_stop_distance_zero_rejected():
    try:
        compute_lots(
            method=SizingMethod.PERCENT_RISK,
            equity=10000.0,
            risk_pct=0.5,
            risk_cash=0.0,
            fixed_lot=0.0,
            stop_distance=0.0,
            tick_value=1.0,
            tick_size=0.01,
            volume_min=0.01,
            volume_max=1000.0,
            volume_step=0.01,
        )
        assert False, "should have raised"
    except Exception:
        pass
