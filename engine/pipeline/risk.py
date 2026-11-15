"""Risk sizing: percent risk, fixed cash risk, fixed lot.

Mirrors EA semantics: lot = risk_money / loss_per_lot, normalized down,
clamped to [min_lot, max_lot]. Below min -> rejected.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from engine.core.errors import ValidationError


class SizingMethod(str):
    PERCENT_RISK = "percent_risk"
    FIXED_CASH = "fixed_cash"
    FIXED_LOT = "fixed_lot"


@dataclass
class SizingResult:
    lots: float
    risk_money: float
    stop_distance: float
    method: str
    message: str = ""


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
) -> SizingResult:
    """Compute lot size from risk parameters.

    loss_per_lot = |OrderCalcProfit(1.0 lot, entry->sl)| + commission_per_lot
    For the fake adapter we approximate: loss_per_lot = stop_distance * tick_value * contract_size_factor
    Here we use a simplified model: loss_per_lot = stop_distance * tick_value (per unit contract).
    """
    if stop_distance <= 0:
        raise ValidationError("Stop distance must be positive for sizing")

    if method == SizingMethod.FIXED_LOT:
        lots = fixed_lot
        risk_money = lots * stop_distance * tick_value
    elif method == SizingMethod.FIXED_CASH:
        risk_money = max(0.0, risk_cash)
        loss_per_lot = stop_distance * tick_value + commission_per_lot
        if loss_per_lot <= 0:
            raise ValidationError("Cannot compute lots: zero loss per lot")
        lots = risk_money / loss_per_lot
    else:  # PERCENT_RISK
        risk_money = equity * max(0.0, risk_pct) / 100.0
        loss_per_lot = stop_distance * tick_value + commission_per_lot
        if loss_per_lot <= 0:
            raise ValidationError("Cannot compute lots: zero loss per lot")
        lots = risk_money / loss_per_lot

    # Normalize down to volume step
    if volume_step > 0:
        lots = (int(lots / volume_step)) * volume_step

    # Clamp
    if volume_max > 0:
        lots = min(lots, volume_max)
    if lots <= 0 or (volume_min > 0 and lots < volume_min - 1e-9):
        raise ValidationError(
            f"Computed lots {lots} below minimum {volume_min}; no minimum-lot override applied"
        )

    return SizingResult(
        lots=round(lots, 8),
        risk_money=risk_money,
        stop_distance=stop_distance,
        method=method,
        message="ok",
    )
