"""Defaults: fill missing SL/TP with safe defaults.

- SL default: if SL missing, use default_sl_distance from entry (price units).
- TP 1:3: if no TP levels, compute TP at entry +/- (SL_distance * 3.0) for 1:3 risk:reward.
"""

from __future__ import annotations

from engine.pipeline.base import ParsedSignal


def apply_defaults(
    signal: ParsedSignal,
    default_sl_distance: float = 0.0,
    tp_ratio: float = 3.0,
) -> ParsedSignal:
    """Apply default SL and/or TP values to a parsed signal.

    Args:
        signal: ParsedSignal to fill defaults into.
        default_sl_distance: Price distance from entry for default SL (0 = no default).
        tp_ratio: Risk:reward ratio for default TP (default 3.0 = 1:3).

    Returns:
        ParsedSignal with defaults applied. filled_fields updated to reflect
        which fields were filled by defaults vs explicitly provided.
    """
    side = signal.side
    entry = signal.entry
    filled = list(signal.filled_fields)

    # --- SL default ---
    if signal.sl <= 0 and default_sl_distance > 0 and entry > 0:
        if side == "BUY":
            sl = entry - default_sl_distance
        else:
            sl = entry + default_sl_distance
        # Create new ParsedSignal with updated SL
        signal = ParsedSignal(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=signal.side,
            order_kind=signal.order_kind,
            entry=signal.entry,
            sl=sl,
            tp1=signal.tp1,
            tp2=signal.tp2,
            tp3=signal.tp3,
            confidence=signal.confidence,
            raw_text=signal.raw_text,
            parser=signal.parser,
            filled_fields=filled + ["sl_default"],
        )
        filled = list(signal.filled_fields)

    # --- TP 1:3 default ---
    tps = [t for t in [signal.tp1, signal.tp2, signal.tp3] if t > 0]
    if not tps and signal.sl > 0 and entry > 0:
        sl_distance = abs(entry - signal.sl)
        if side == "BUY":
            tp1 = entry + sl_distance * tp_ratio
        else:
            tp1 = entry - sl_distance * tp_ratio
        signal = ParsedSignal(
            signal_id=signal.signal_id,
            symbol=signal.symbol,
            side=signal.side,
            order_kind=signal.order_kind,
            entry=signal.entry,
            sl=signal.sl,
            tp1=tp1,
            tp2=0.0,
            tp3=0.0,
            confidence=signal.confidence,
            raw_text=signal.raw_text,
            parser=signal.parser,
            filled_fields=filled + ["tp_default_1:3"],
        )

    return signal
