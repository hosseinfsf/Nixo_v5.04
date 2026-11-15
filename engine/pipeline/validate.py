"""Validation: geometry, stop distance, symbol tradability pre-trade validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional

from engine.pipeline.base import ParsedSignal


@dataclass
class ValidationResult:
    valid: bool
    reason: str = ""
    adjusted_sl: Optional[float] = None
    adjusted_tps: list[float] = None  # type: ignore[assignment]


def validate_geometry(signal: ParsedSignal, side: str) -> ValidationResult:
    """Validate SL/TP geometry relative to side and entry."""
    if side == "BUY":
        if signal.sl > 0 and signal.sl >= signal.entry and signal.entry > 0:
            return ValidationResult(False, "SL must be below entry for BUY")
        if any(tp <= signal.sl for tp in [signal.tp1, signal.tp2, signal.tp3] if tp > 0 and signal.sl > 0):
            return ValidationResult(False, "TP must be above SL for BUY")
        tps = [t for t in [signal.tp1, signal.tp2, signal.tp3] if t > 0]
        for i in range(len(tps) - 1):
            if tps[i] >= tps[i + 1]:
                return ValidationResult(False, "TPs must be ascending for BUY")
    else:
        if signal.sl > 0 and signal.sl <= signal.entry and signal.entry > 0:
            return ValidationResult(False, "SL must be above entry for SELL")
        if any(tp >= signal.sl for tp in [signal.tp1, signal.tp2, signal.tp3] if tp > 0 and signal.sl > 0):
            return ValidationResult(False, "TP must be below SL for SELL")
        tps = [t for t in [signal.tp1, signal.tp2, signal.tp3] if t > 0]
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
