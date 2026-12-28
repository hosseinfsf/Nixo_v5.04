"""Parser: parse trading signals from free text (English and Persian).

- Persian side/symbol/labels: خرید/فروش/لانگ/شورت/طلا/حد ضرر/حد سود/ورود/هدف
- Persian/Arabic digit normalization (۰-۹, ٠-٩)
- Thousands separator: 4,050 -> 4050 (comma + exactly 3 digits), while a
  decimal comma (1,25) still parses as 1.25
- default stop applied when SL missing
- filled_fields tracking (B1)
- geometry validation incl. TP strictly beyond entry
- CLOSE/CANCEL messages never parse as a new signal
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from engine.pipeline.base import ParsedSignal

# Thousands groups first (4,050 / 4,050.25), then plain or decimal-comma.
NUMBER = r"([0-9]{1,6}(?:,[0-9]{3})+(?:\.[0-9]{1,8})?|[0-9]{1,6}(?:[.,][0-9]{1,8})?)(?![0-9])"

_DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

BUY_PATTERN = r"(?:\b(?:BUY|LONG)\b|خرید|لانگ)"
SELL_PATTERN = r"(?:\b(?:SELL|SHORT)\b|فروش|شورت)"

SL_LABELS = [r"SL", r"STOP\s*LOSS", r"STOPLOSS", r"حد\s*ضرر"]
TP_LABELS = [r"TP", r"TAKE\s*PROFIT", r"TARGET", r"حد\s*سود", r"هدف(?:\s*(?:اول|دوم|سوم))?"]


def normalize_text(text: str) -> str:
    """Normalize Persian/Arabic digits and separators to ASCII forms."""
    text = (text or "").translate(_DIGIT_MAP)
    text = text.replace("٫", ".").replace("٬", ",")  # Arabic decimal/thousands separators
    text = text.replace("\u200c", " ")  # ZWNJ: حد‌ضرر -> حد ضرر
    text = text.replace("\u200e", " ").replace("\u200f", " ")
    text = text.replace("ي", "ی").replace("ك", "ک")  # Arabic yeh/kaf -> Persian
    return text


def norm_num(value: str) -> float:
    value = normalize_text(value).strip()
    if "," in value and "." in value:
        value = value.replace(",", "")
    elif re.fullmatch(r"[0-9]{1,3}(?:,[0-9]{3})+", value):
        value = value.replace(",", "")  # thousands separator: 4,050 -> 4050
    else:
        value = value.replace(",", ".")  # decimal comma: 1,25 -> 1.25
    return float(value)


def clean_source_id(value: str) -> str:
    value = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip().lstrip("@"))
    return value[:32] or "source"


# Symbol aliases (canonical -> variants)
DEFAULT_SYMBOL_ALIASES = {
    "XAUUSD": ["XAUUSD", "XAU/USD", "GOLD", "GOLDUSD", "GOLD/USD", "طلا"],
    "EURUSD": ["EURUSD", "EUR/USD"],
    "GBPUSD": ["GBPUSD", "GBP/USD"],
    "US30": ["US30", "DOW30", "DJ30"],
    "NAS100": ["NAS100", "NASDAQ", "USTEC"],
}

_LABEL_BOUNDARY = r"(?<![A-Za-z0-9\u0600-\u06FF])"


def extract_labelled(text: str, labels: list[str]) -> list[float]:
    values: list[float] = []
    for label in labels:
        pattern = rf"(?im){_LABEL_BOUNDARY}{label}\s*(?:#?\s*([1-3]))?\s*[:：=@\-]?\s*{NUMBER}"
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
        if v > 0 and all(abs(existing - v) > 1e-8 for existing in out):
            out.append(v)
    return out[:3]


def extract_one(text: str, labels: list[str]) -> float:
    for label in labels:
        m = re.search(rf"(?im){_LABEL_BOUNDARY}{label}\s*[:：=@\-]?\s*{NUMBER}", text)
        if m:
            return norm_num(m.group(1))
    return 0.0


def symbol_from_text(text: str, source: dict[str, Any]) -> Optional[str]:
    upper = normalize_text(text).upper()
    allowed = [s.upper() for s in source.get("allowed_symbols", [])]
    # طلا (gold) maps to XAUUSD even if a custom alias table omits it.
    if re.search(r"(?<![\u0600-\u06FF])طلا(?![\u0600-\u06FF])", upper):
        if not allowed or {"XAUUSD", "GOLD", "GOLDUSD"} & set(allowed):
            return "XAUUSD"
    aliases = source.get("symbol_aliases", DEFAULT_SYMBOL_ALIASES)
    for canonical, variants in aliases.items():
        for variant in variants:
            variant = str(variant)
            if variant.isascii():
                pattern = rf"(?<![A-Z0-9]){re.escape(variant.upper())}(?![A-Z0-9])"
            else:
                pattern = rf"(?<![\u0600-\u06FF]){re.escape(variant)}(?![\u0600-\u06FF])"
            if re.search(pattern, upper):
                alias_set = {str(v).upper() for v in variants}
                if allowed and canonical.upper() not in allowed and not (alias_set & set(allowed)):
                    return None
                return canonical.upper()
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
    upper = normalize_text(text).upper()

    # Update/close commands are never a new signal ("CLOSE BUY XAUUSD ...").
    if re.search(r"(?im)^\s*(?:CLOSE|CANCEL|EXIT)\b", upper) or re.search(
        r"\bCLOSE\s+(?:BUY|SELL|LONG|SHORT)\b", upper
    ) or re.search(r"(?im)^\s*(?:بستن|ببند)", upper):
        return None

    # Side detection (English + Persian); both directions = ambiguous.
    has_buy = bool(re.search(BUY_PATTERN, upper))
    has_sell = bool(re.search(SELL_PATTERN, upper))
    if has_buy and has_sell:
        return None
    if has_buy:
        side = "BUY"
    elif has_sell:
        side = "SELL"
    else:
        return None

    symbol = symbol_from_text(upper, source)
    if not symbol:
        return None

    sl = extract_one(upper, SL_LABELS)
    tps = extract_labelled(upper, TP_LABELS)
    if not tps:
        one_tp = extract_one(upper, TP_LABELS)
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
        rf"(?im)(?:ENTRY(?:\s*ZONE)?|ENTRY\s*PRICE|BUY\s*LIMIT|SELL\s*LIMIT|BUY\s*STOP|SELL\s*STOP|قیمت\s*ورود|نقطه\s*ورود|ورود)\s*[:：=@\-]?\s*{NUMBER}(?:\s*[-–]\s*{NUMBER})?",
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
            rf"(?im)\b(?:BUY|SELL)\s+(?:XAUUSD|XAU/USD|GOLD|GOLDUSD)\s+(LIMIT|STOP)\s*[:：=@\-]?\s*{NUMBER}(?:\s*[-–]\s*{NUMBER})?",
            upper,
        )
        if typed_entry:
            explicit_kind = typed_entry.group(1).upper()
            lo = norm_num(typed_entry.group(2))
            hi = norm_num(typed_entry.group(3)) if typed_entry.group(3) else lo
            entry = (lo + hi) / 2.0
        else:
            compact = re.search(
                rf"(?im)(?:BUY|SELL|خرید|فروش)\s+(?:XAUUSD|XAU/USD|GOLD|GOLDUSD|طلا)\s*(?:@|AT|در)?\s*{NUMBER}(?:\s*[-–]\s*{NUMBER})?",
                upper,
            )
            if compact:
                lo = norm_num(compact.group(1))
                hi = norm_num(compact.group(2)) if compact.group(2) else lo
                entry = (lo + hi) / 2.0

    if explicit_kind:
        order_kind = explicit_kind
    elif entry > 0 and not re.search(r"\b(NOW|MARKET)\b", upper):
        order_kind = "LIMIT"
    else:
        order_kind = "MARKET"

    # Geometry validation, incl. TP strictly beyond entry.
    if side == "BUY":
        if sl > 0 and any(tp <= sl for tp in tps):
            return None
        if any(tps[i] >= tps[i + 1] for i in range(len(tps) - 1)):
            return None
        if entry > 0 and sl > 0 and sl >= entry:
            return None
        if entry > 0 and any(tp <= entry for tp in tps):
            return None
    else:
        if sl > 0 and any(tp >= sl for tp in tps):
            return None
        if any(tps[i] <= tps[i + 1] for i in range(len(tps) - 1)):
            return None
        if entry > 0 and sl > 0 and sl <= entry:
            return None
        if entry > 0 and any(tp >= entry for tp in tps):
            return None

    # Apply default stop distance if SL was missing (B3). For a market
    # signal (entry=0) the caller resolves the live tick and computes SL.
    if default_stop_applied and entry > 0 and context.default_sl_distance is not None:
        d = context.default_sl_distance
        sl = entry - d if side == "BUY" else entry + d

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
