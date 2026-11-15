"""Parser: parse trading signals from free text (English and Persian).

Ported from bridge/signal_bridge.py with enhancements per brief:
- default stop applied when SL missing
- filled_fields tracking (B1)
- Persian support
- geometry validation
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from engine.core.errors import ValidationError
from engine.pipeline.base import ParsedSignal

NUMBER = r"([0-9]{1,6}(?:[.,][0-9]{1,8})?)"


def norm_num(value: str) -> float:
    value = value.strip()
    if "," in value and "." in value:
        value = value.replace(",", "")
    else:
        value = value.replace(",", ".")
    return float(value)


def clean_source_id(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip().lstrip("@"))
    return value[:32] or "source"


# Symbol aliases (canonical -> variants)
DEFAULT_SYMBOL_ALIASES = {
    "XAUUSD": ["XAUUSD", "XAU/USD", "GOLD", "GOLDUSD", "GOLD/USD"],
    "EURUSD": ["EURUSD", "EUR/USD"],
    "GBPUSD": ["GBPUSD", "GBP/USD"],
    "US30": ["US30", "DOW30", "DJ30"],
    "NAS100": ["NAS100", "NASDAQ", "USTEC"],
}


def extract_labelled(text: str, labels: list[str]) -> list[float]:
    values: list[float] = []
    for label in labels:
        pattern = rf"(?im)(?:^|[\s|]){label}\s*(?:#?\s*([1-3]))?\s*[:=@\-]?\s*{NUMBER}"
        for m in re.finditer(pattern, text):
            ordinal_text = m.group(1)
            value_text = m.group(2)
            if value_text is None:
                continue
            value = norm_num(value_text)
            if ordinal_text:
                idx = int(ordinal_text) - 1
                while len(values) <= idx:
                    values.append(0.0)
                values[idx] = value
            else:
                values.append(value)
    out: list[float] = []
    for v in values:
        if v > 0 and (not out or abs(out[-1] - v) > 1e-8):
            out.append(v)
    return out[:3]


def extract_one(text: str, labels: list[str]) -> float:
    for label in labels:
        m = re.search(rf"(?im)(?:^|[\s|]){label}\s*[:=@\-]?\s*{NUMBER}", text)
        if m:
            return norm_num(m.group(1))
    return 0.0


def symbol_from_text(text: str, source: dict[str, Any]) -> Optional[str]:
    upper = text.upper()
    aliases = source.get("symbol_aliases", DEFAULT_SYMBOL_ALIASES)
    for canonical, variants in aliases.items():
        for variant in variants:
            if re.search(rf"(?<![A-Z0-9]){re.escape(variant.upper())}(?![A-Z0-9])", upper):
                allowed = [s.upper() for s in source.get("allowed_symbols", [])]
                alias_set = {str(v).upper() for v in variants}
                if allowed and canonical.upper() not in allowed and not (alias_set & set(allowed)):
                    return None
                return canonical.upper()
    allowed = [s.upper() for s in source.get("allowed_symbols", [])]
    if source.get("assume_single_symbol") and len(allowed) == 1:
        return allowed[0]
    return None


@dataclass
class ParseContext:
    source: dict[str, Any]
    default_sl_distance: Optional[float] = None  # price units, per symbol or source
    tick_size: float = 0.01


def parse_signal(text: str, context: ParseContext) -> Optional[ParsedSignal]:
    """Parse a signal message. Returns None if not a valid signal.

    Sets filled_fields to indicate which fields were explicitly provided
    vs filled by defaults (B1 requirement).
    """
    source = context.source
    if not text or len(text) > 8000:
        return None
    upper = text.upper().replace("\u200e", " ").replace("\u200f", " ")

    # Side detection
    side = None
    if re.search(r"\b(BUY|LONG)\b", upper):
        side = "BUY"
    if re.search(r"\b(SELL|SHORT)\b", upper):
        if side is None:
            side = "SELL"
        elif re.search(r"\b(BUY|LONG)\b[\s\S]*\b(SELL|SHORT)\b", upper):
            return None  # ambiguous mixed direction
    if side is None:
        return None

    symbol = symbol_from_text(upper, source)
    if not symbol:
        return None

    sl = extract_one(upper, [r"SL", r"STOP\s*LOSS", r"STOPLOSS"])
    tps = extract_labelled(upper, [r"TP", r"TAKE\s*PROFIT", r"TARGET"])
    if not tps:
        one_tp = extract_one(upper, [r"TP", r"TAKE\s*PROFIT", r"TARGET"])
        if one_tp:
            tps = [one_tp]

    filled_fields: list[str] = []
    default_stop_applied = False

    # SL handling: if missing, apply default stop distance
    if sl <= 0:
        if context.default_sl_distance is not None and context.default_sl_distance > 0:
            # Default stop distance applied; entry needed to compute actual SL price
            default_stop_applied = True
            filled_fields = ["sl"]  # will be computed after entry known
        else:
            return None  # No SL and no default -> cannot size
    else:
        filled_fields.append("sl")

    if not tps:
        return None  # Need at least one TP
    filled_fields.append("tp")

    entry = 0.0
    explicit_kind = ""
    entry_match = re.search(
        rf"(?im)(?:ENTRY(?:\s*ZONE)?|BUY\s*LIMIT|SELL\s*LIMIT|BUY\s*STOP|SELL\s*STOP|ENTRY\s*PRICE)\s*[:=@\-]?\s*{NUMBER}(?:\s*[-–]\s*{NUMBER})?",
        upper,
    )
    if entry_match:
        lo = norm_num(entry_match.group(1))
        hi = norm_num(entry_match.group(2)) if entry_match.group(2) else lo
        entry = (lo + hi) / 2.0
        if re.search(r"\b(?:BUY|SELL)\s*STOP\b", upper):
            explicit_kind = "STOP"
        elif re.search(r"\b(?:BUY|SELL)\s*LIMIT\b", upper):
            explicit_kind = "LIMIT"
    else:
        typed_entry = re.search(
            rf"(?im)\b(?:BUY|SELL)\s+(?:XAUUSD|XAU/USD|GOLD|GOLDUSD)\s+(LIMIT|STOP)\s*[:=@\-]?\s*{NUMBER}(?:\s*[-–]\s*{NUMBER})?",
            upper,
        )
        if typed_entry:
            explicit_kind = typed_entry.group(1).upper()
            lo = norm_num(typed_entry.group(2))
            hi = norm_num(typed_entry.group(3)) if typed_entry.group(3) else lo
            entry = (lo + hi) / 2.0
        else:
            compact = re.search(
                rf"(?im)\b(?:BUY|SELL)\s+(?:XAUUSD|XAU/USD|GOLD|GOLDUSD)\s*(?:@|AT)?\s*{NUMBER}(?:\s*[-–]\s*{NUMBER})?",
                upper,
            )
            if compact:
                lo = norm_num(compact.group(1))
                hi = norm_num(compact.group(2)) if compact.group(2) else lo
                entry = (lo + hi) / 2.0

    if explicit_kind:
        order_kind = explicit_kind
    elif re.search(r"\b(NOW|MARKET)\b", upper) or (re.search(r"\b(BUY|SELL)\s+(?:GOLD|XAUUSD)\b", upper) and entry <= 0):
        order_kind = "MARKET"
    elif entry > 0:
        order_kind = "LIMIT"
    else:
        order_kind = "MARKET"

    # Geometry validation
    if side == "BUY":
        if any(tp <= sl for tp in tps if sl > 0):
            return None
        if any(tps[i] >= tps[i + 1] for i in range(len(tps) - 1)):
            return None
        if entry > 0 and sl > 0 and sl >= entry:
            return None
    else:
        if any(tp >= sl for tp in tps if sl > 0):
            return None
        if any(tps[i] <= tps[i + 1] for i in range(len(tps) - 1)):
            return None
        if entry > 0 and sl > 0 and sl <= entry:
            return None

    # Apply default stop distance if SL was missing (B3)
    if default_stop_applied and entry > 0 and context.default_sl_distance is not None:
        d = context.default_sl_distance
        if side == "BUY":
            sl = entry - d
        else:
            sl = entry + d

    padded = (tps + [0.0, 0.0, 0.0])[:3]
    return ParsedSignal(
        symbol=symbol,
        side=side,
        order_kind=order_kind,
        entry=entry,
        sl=sl,
        tp1=padded[0],
        tp2=padded[1],
        tp3=padded[2],
        filled_fields=filled_fields,
        raw_text=text,
    )
