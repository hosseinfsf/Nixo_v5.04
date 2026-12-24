"""Risk sizing: percent risk, fixed cash risk, fixed lot.

Loss per lot (account currency) for a stop ``stop_distance`` price units away:

    loss_per_lot = ((stop_distance + spread_distance + slippage_distance)
                    / tick_size) * tick_value + commission_per_lot

``tick_value`` is the value of ONE tick (``tick_size`` price units) for
1.0 lot, so the price distance must be divided by ``tick_size`` first.
For XAUUSD (tick_size=0.01, tick_value=1.0) a $20 stop loses
(20 / 0.01) * 1.0 = $2000 per lot, not $20.

Lots are floored to the volume step (never rounded up past the risk cap),
clamped to volume_max and re-floored. ``risk_money`` in the result is the
ACTUAL risk after flooring/clamping (lots * loss_per_lot), which may be
below the requested risk budget.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from engine.core.errors import ValidationError

# Hard cap on percent-risk sizing, regardless of configuration.
MAX_RISK_PCT = 5.0

# Conservative cost approximations used as CONFIG defaults (never 0):
# round-trip commission per 1.0 lot, and spread / slippage as price
# distances (XAUUSD-scale: $0.20 spread, $0.10 slippage). Every value is
# configurable per broker/symbol; live spread wider than the approx
# replaces it in the engine pipeline.
DEFAULT_COMMISSION_PER_LOT = 14.6
DEFAULT_SPREAD_DISTANCE = 0.20
DEFAULT_SLIPPAGE_DISTANCE = 0.10

_EPS = 1e-9


class SizingMethod(str):
    PERCENT_RISK = "percent_risk"
    FIXED_CASH = "fixed_cash"
    FIXED_LOT = "fixed_lot"


_KNOWN_METHODS = (SizingMethod.PERCENT_RISK, SizingMethod.FIXED_CASH, SizingMethod.FIXED_LOT)


@dataclass
class SizingResult:
    lots: float
    risk_money: float  # actual risk after rounding: lots * loss_per_lot
    stop_distance: float
    method: str
    message: str = ""
    loss_per_lot: float = 0.0  # NET loss per lot, all costs included
    effective_stop_distance: float = 0.0  # stop + spread + slippage (price units)
    gross_loss_per_lot: float = 0.0  # stop distance only, before costs
    cost_per_lot: float = 0.0  # commission + spread + slippage, per lot
    risk_money_gross: float = 0.0  # lots * gross_loss_per_lot
    cost_money: float = 0.0  # lots * cost_per_lot; gross + costs = risk_money (net)


def loss_per_lot(
    stop_distance: float,
    tick_value: float,
    tick_size: float,
    commission_per_lot: float = 0.0,
    spread_distance: float = 0.0,
    slippage_distance: float = 0.0,
) -> float:
    """Account-currency loss for 1.0 lot if the stop is hit, costs included."""
    effective = stop_distance + spread_distance + slippage_distance
    return (effective / tick_size) * tick_value + commission_per_lot


def _floor_to_step(lots: float, volume_step: float) -> float:
    if volume_step <= 0:
        return lots
    # Epsilon guards against 0.29 / 0.01 == 28.999999999999996 flooring to 0.28.
    return math.floor(lots / volume_step + _EPS) * volume_step


def compute_lots(
    method: str,
    equity: float,
    risk_pct: float,
    risk_cash: float,
    fixed_lot: float,
    stop_distance: float,
    tick_value: float,
    tick_size: float,
    volume_min: float,
    volume_max: float,
    volume_step: float,
    commission_per_lot: float = 0.0,
    spread_distance: float = 0.0,
    slippage_distance: float = 0.0,
) -> SizingResult:
    """Compute lot size from risk parameters.

    Commission (per lot), spread and slippage (price units) are inside the
    risk cap: they increase loss_per_lot and therefore reduce the lot size.
    Negative costs are rejected rather than treated as a rebate.
    """
    if method not in _KNOWN_METHODS:
        raise ValidationError(f"Unknown sizing method: {method!r}")
    if stop_distance <= 0:
        raise ValidationError("Stop distance must be positive for sizing")
    if tick_size <= 0:
        raise ValidationError("tick_size must be positive for sizing")
    if tick_value <= 0:
        raise ValidationError("tick_value must be positive for sizing")
    if commission_per_lot < 0:
        raise ValidationError("commission_per_lot must be >= 0")
    if spread_distance < 0:
        raise ValidationError("spread_distance must be >= 0")
    if slippage_distance < 0:
        raise ValidationError("slippage_distance must be >= 0")
    if risk_pct < 0 or risk_pct > MAX_RISK_PCT:
        raise ValidationError(f"risk_pct {risk_pct} outside allowed range [0, {MAX_RISK_PCT}]")

    effective_stop = stop_distance + spread_distance + slippage_distance
    per_lot = loss_per_lot(
        stop_distance, tick_value, tick_size,
        commission_per_lot, spread_distance, slippage_distance,
    )
    if per_lot <= 0:
        raise ValidationError("Cannot compute lots: zero loss per lot")

    if method == SizingMethod.FIXED_LOT:
        if fixed_lot <= 0:
            raise ValidationError("fixed_lot must be positive for fixed_lot sizing")
        lots = fixed_lot
    elif method == SizingMethod.FIXED_CASH:
        if risk_cash <= 0:
            raise ValidationError("risk_cash (trading.fixed_cash) must be positive for fixed_cash sizing")
        lots = risk_cash / per_lot
    else:  # PERCENT_RISK
        if equity <= 0:
            raise ValidationError("equity must be positive for percent_risk sizing")
        if risk_pct <= 0:
            raise ValidationError("risk_pct must be positive for percent_risk sizing")
        lots = (equity * risk_pct / 100.0) / per_lot

    # Floor to volume step, clamp to max, then re-floor: volume_max itself
    # may not be a multiple of the step.
    lots = _floor_to_step(lots, volume_step)
    if volume_max > 0:
        lots = _floor_to_step(min(lots, volume_max), volume_step)
    lots = round(lots, 8)
    if lots <= 0 or (volume_min > 0 and lots < volume_min - _EPS):
        raise ValidationError(
            f"Computed lots {lots} below minimum {volume_min}; no minimum-lot override applied"
        )

    gross_per_lot = (stop_distance / tick_size) * tick_value
    return SizingResult(
        lots=lots,
        risk_money=round(lots * per_lot, 8),
        stop_distance=stop_distance,
        method=method,
        message="ok",
        loss_per_lot=per_lot,
        effective_stop_distance=effective_stop,
        gross_loss_per_lot=gross_per_lot,
        cost_per_lot=per_lot - gross_per_lot,
        risk_money_gross=round(lots * gross_per_lot, 8),
        cost_money=round(lots * (per_lot - gross_per_lot), 8),
    )
