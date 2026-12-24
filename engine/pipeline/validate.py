"""Validation: geometry, stop distance, net risk:reward pre-trade validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from engine.pipeline.base import ParsedSignal


@dataclass
class ValidationResult:
    valid: bool
    reason: str = ""
    adjusted_sl: Optional[float] = None
    adjusted_tps: list[float] = None  # type: ignore[assignment]


def validate_geometry(signal: ParsedSignal, side: str) -> ValidationResult:
    """Validate SL/TP geometry relative to side and entry.

    TP must be strictly beyond entry (BUY: tp > entry, SELL: tp < entry)
    whenever entry is known; a TP on the wrong side of entry is a bad parse
    or a stale signal, never a tradeable target.
    """
    tps = [t for t in [signal.tp1, signal.tp2, signal.tp3] if t > 0]
    if side == "BUY":
        if signal.entry > 0 and signal.sl > 0 and signal.sl >= signal.entry:
            return ValidationResult(False, "SL must be below entry for BUY")
        if signal.entry > 0 and any(tp <= signal.entry for tp in tps):
            return ValidationResult(False, "TP must be above entry for BUY")
        if signal.sl > 0 and any(tp <= signal.sl for tp in tps):
            return ValidationResult(False, "TP must be above SL for BUY")
        for i in range(len(tps) - 1):
            if tps[i] >= tps[i + 1]:
                return ValidationResult(False, "TPs must be ascending for BUY")
    else:
        if signal.entry > 0 and signal.sl > 0 and signal.sl <= signal.entry:
            return ValidationResult(False, "SL must be above entry for SELL")
        if signal.entry > 0 and any(tp >= signal.entry for tp in tps):
            return ValidationResult(False, "TP must be below entry for SELL")
        if signal.sl > 0 and any(tp >= signal.sl for tp in tps):
            return ValidationResult(False, "TP must be below SL for SELL")
        for i in range(len(tps) - 1):
            if tps[i] <= tps[i + 1]:
                return ValidationResult(False, "TPs must be descending for SELL")
    return ValidationResult(True, "ok")


def validate_stop_distance(
    signal: ParsedSignal, entry: float, min_distance: float, max_distance: float
) -> ValidationResult:
    """Validate stop distance is within configured min/max clamps (B3)."""
    if signal.sl <= 0:
        return ValidationResult(False, "No SL available")
    dist = abs(entry - signal.sl)
    if dist < min_distance:
        return ValidationResult(False, f"Stop distance {dist} below minimum {min_distance}")
    if max_distance > 0 and dist > max_distance:
        return ValidationResult(False, f"Stop distance {dist} above maximum {max_distance}")
    return ValidationResult(True, "ok")


def cost_distance(
    commission_per_lot: float = 0.0,
    tick_value: float = 0.0,
    tick_size: float = 0.0,
    spread_distance: float = 0.0,
    slippage_distance: float = 0.0,
) -> float:
    """Round-trip trading cost expressed as a price distance.

    Commission ($/lot) is converted via tick value/size:
    commission_distance = commission_per_lot * tick_size / tick_value.
    Spread/slippage are already price distances. Negative inputs are
    clamped to 0 here; sizing rejects them outright.
    """
    commission_dist = 0.0
    if commission_per_lot > 0 and tick_value > 0 and tick_size > 0:
        commission_dist = commission_per_lot * tick_size / tick_value
    return commission_dist + max(0.0, spread_distance) + max(0.0, slippage_distance)


def net_rr(entry: float, sl: float, tp: float, side: str, cost_dist: float = 0.0) -> float:
    """Net risk:reward to the first TP, costs included on both sides.

        net_rr = (tp_distance - cost_dist) / (sl_distance + cost_dist)

    Returns 0.0 when the geometry cannot produce a positive reward.
    """
    if entry <= 0 or sl <= 0 or tp <= 0:
        return 0.0
    if side == "BUY":
        tp_dist = tp - entry
        sl_dist = entry - sl
    else:
        tp_dist = entry - tp
        sl_dist = sl - entry
    if tp_dist <= 0 or sl_dist <= 0:
        return 0.0
    cost = max(0.0, cost_dist)
    return (tp_dist - cost) / (sl_dist + cost)


def validate_net_rr(
    signal: ParsedSignal,
    entry: float,
    min_net_rr: float,
    cost_dist: float = 0.0,
) -> ValidationResult:
    """Reject signals whose net RR (to TP1, after costs) is below the gate.

    ``min_net_rr <= 0`` disables the gate. When the gate is on and RR cannot
    be computed (unknown entry/SL/TP), the signal is rejected (fail-closed);
    callers must resolve a live tick entry for market signals first.
    """
    if min_net_rr <= 0:
        return ValidationResult(True, "net RR gate off")
    if entry <= 0 or signal.sl <= 0 or signal.tp1 <= 0:
        return ValidationResult(False, "cannot compute net RR (missing entry/SL/TP1)")
    rr = net_rr(entry, signal.sl, signal.tp1, signal.side, cost_dist)
    if rr < min_net_rr:
        return ValidationResult(
            False, f"net RR {rr:.3f} below minimum {min_net_rr} (cost distance {cost_dist:.4f})"
        )
    return ValidationResult(True, f"net RR {rr:.3f} ok")
