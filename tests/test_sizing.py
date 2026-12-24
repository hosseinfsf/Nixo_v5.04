"""Sizing unit tests.

Gold reference: tick_size=0.01, tick_value=1.0 -> a $20 stop loses
(20 / 0.01) * 1.0 = $2000 per 1.0 lot. risk_money is the actual risk
after flooring to the volume step.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.pipeline.risk import compute_lots, SizingMethod  # noqa: E402


def _lots(**overrides):
    kwargs = dict(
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
    kwargs.update(overrides)
    return compute_lots(**kwargs)


def test_percent_risk_sizing():
    r = _lots()
    # risk budget = 10000 * 0.5 / 100 = 50; loss/lot = 2000
    # raw lots = 0.025 -> floored to 0.02; actual risk = 0.02 * 2000 = 40
    assert r.lots == 0.02
    assert r.risk_money == 40.0
    assert r.loss_per_lot == 2000.0


def test_fixed_cash_sizing():
    r = _lots(method=SizingMethod.FIXED_CASH, risk_pct=0.0, risk_cash=25.0)
    # raw = 25 / 2000 = 0.0125 -> floored 0.01; actual risk 20
    assert r.lots == 0.01
    assert r.risk_money == 20.0


def test_fixed_lot_sizing():
    r = _lots(method=SizingMethod.FIXED_LOT, risk_pct=0.0, fixed_lot=0.5)
    assert r.lots == 0.5
    assert r.risk_money == 1000.0  # 0.5 lot * $2000/lot


def test_volume_step_rounding_down():
    # stop 3 -> loss/lot 300; raw = 50/300 = 0.1666 -> floor step 0.05 => 0.15
    r = _lots(stop_distance=3.0, volume_step=0.05)
    assert r.lots == 0.15
    assert r.risk_money == 45.0


def test_below_minimum_rejected():
    try:
        _lots(equity=100.0, volume_min=0.1)
        assert False, "should have raised"
    except Exception:
        pass


def test_stop_distance_zero_rejected():
    try:
        _lots(stop_distance=0.0)
        assert False, "should have raised"
    except Exception:
        pass
