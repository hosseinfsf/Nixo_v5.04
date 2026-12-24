"""Classifier: classify incoming messages before parsing.

Deterministic rules (never AI-dependent):
- result/recap posts (TP1 hit, +80 pips, running, Persian equivalents) -> REPORT
- replies -> REPLY
- forwarded messages -> FORWARD
- stale messages -> STALE
- edits -> EDIT
- reposts within window -> REPOST
- otherwise -> SIGNAL
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Optional

from engine.pipeline.base import Classification, ClassificationResult

# English report/recap patterns
REPORT_PATTERNS_EN = [
    r"\b(TP\d\s*(hit|hit\w*|done|reached))\b",
    r"\b(\+\s*\d+\s*(pips|points|pt))\b",
    r"\b(running|in profit|be|breakeven|sl to be)\b",
    r"\b(target\s*reached|profit\s*taken|closed\s*(in\s*)?(profit|loss))\b",
    r"\b(pnl|profit\s*\+|loss\s*-)\b",
    r"\b(hit\s*TP|TP\s*hit|take\s*profit\s*hit)\b",
]

# Persian report/recap patterns
REPORT_PATTERNS_FA = [
    r"\b(هدف\s*اول\s*(شد|رسید|کلیده))\b",
    r"\b(ثبوت|تایید\s* operações?)\b",
    r"\b(بستن|بسته\s*شد|خروج)\b",
    r"\b(سود\s*orang|سود\s*ثبت\s*شد)\b",
    r"\b(زیر\s*صفر|سر\s*به\s*سر|SBE)\b",
]

# Reply indicators
REPLY_PATTERNS = [
    r"^(re:|fw:|fwd:)\s",
    r"\b(@\w+)\b",  # mentions often indicate replies
]

# Stale indicators
STALE_PATTERNS = [
    r"\b(old|stale|expired|cancelled|canceled)\b",
    r"\b(nevermind|never mind|disregard|ignore this)\b",
]

# Edit indicators
EDIT_PATTERNS = [
    r"\b(edit|updated|revised|modified|correct(ed|ion)?)\b",
    r"\b(SL\s*(to|at|:))\b",
    r"\b(TP\s*(to|at|:))\b",
]


def _matches_any(text: str, patterns: list[str]) -> bool:
    upper = text.upper()
    for pat in patterns:
        if re.search(pat, upper, re.I):
            return True
    return False


def classify_message(
    text: str,
    *,
    is_forward: bool = False,
    is_reply: bool = False,
    is_edit: bool = False,
    message_age_seconds: Optional[int] = None,
    signal_validity_seconds: int = 180,
    is_repost: bool = False,
    prior_levels_match: bool = False,
    is_untraded_old_edit: bool = False,
    restates_direction: bool = False,
) -> ClassificationResult:
    """Classify a message. Returns ClassificationResult."""
    text = text or ""
    upper = text.upper()

    # 1. Forwarded messages never open orders
    if is_forward:
        return ClassificationResult(
            Classification.FORWARD, "forwarded message never opens orders",
            is_forward=True,
        )

    # 2. Replies never open orders; a reply restating direction is ignored
    if is_reply:
        if restates_direction:
            return ClassificationResult(
                Classification.REPLY, "reply restating direction is ignored",
                is_reply=True, references_prior=True,
            )
        return ClassificationResult(
            Classification.REPLY, "reply never opens orders",
            is_reply=True,
        )

    # 3. Stale message check
    if message_age_seconds is not None and message_age_seconds > signal_validity_seconds:
        return ClassificationResult(
            Classification.STALE, f"message {message_age_seconds}s old > {signal_validity_seconds}s validity",
        )

    # 4. Report/recap posts never open orders
    if _matches_any(text, REPORT_PATTERNS_EN) or _matches_any(text, REPORT_PATTERNS_FA):
        return ClassificationResult(
            Classification.REPORT, "result/recap post never opens orders",
            is_report=True,
        )

    # 5. Edit handling
    if is_edit:
        if prior_levels_match:
            return ClassificationResult(
                Classification.EDIT, "edit with unchanged levels is ignored",
                is_edit=True,
            )
        if is_untraded_old_edit:
            return ClassificationResult(
                Classification.EDIT, "edit of old untraded message is ignored",
                is_edit=True,
            )
        # A genuine edit (levels changed, not an old untraded message) is a
        # live signal update: process it like a signal. Content-hash dedupe
        # downstream drops edits whose levels did not actually change.
        return ClassificationResult(
            Classification.SIGNAL, "edited signal with updated levels",
            is_edit=True,
        )

    # 6. Repost within window
    if is_repost:
        return ClassificationResult(
            Classification.REPOST, "repost within dedupe window is ignored",
        )

    # 7. Stale keyword patterns
    if _matches_any(text, STALE_PATTERNS):
        return ClassificationResult(
            Classification.STALE, "stale message keyword",
        )

    # 8. Default: signal candidate
    return ClassificationResult(
        Classification.SIGNAL, "message classified as signal candidate",
        confidence=0.7,
    )


@dataclass
class RepostTracker:
    """Tracks recent signals per source for repost detection."""

    def __init__(self, window_seconds: int = 300):
        self.window_seconds = window_seconds
        self._entries: dict[str, list[tuple[int, str]]] = {}  # source_id -> [(unix_time, signal_hash)]

    def _signal_hash(self, symbol: str, side: str, sl: float, tp1: float) -> str:
        import hashlib
        payload = f"{symbol}|{side}|{sl}|{tp1}"
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def is_repost(self, source_id: str, symbol: str, side: str, sl: float, tp1: float, now_unix: int) -> bool:
        sig_hash = self._signal_hash(symbol, side, sl, tp1)
        entries = self._entries.get(source_id, [])
        # Prune old entries
        cutoff = now_unix - self.window_seconds
        self._entries[source_id] = [(t, h) for t, h in entries if t > cutoff]
        # Check for matching signal within window
        for t, h in self._entries[source_id]:
            if h == sig_hash:
                return True
        return False

    def record(self, source_id: str, symbol: str, side: str, sl: float, tp1: float, now_unix: int) -> None:
        sig_hash = self._signal_hash(symbol, side, sl, tp1)
        self._entries.setdefault(source_id, []).append((now_unix, sig_hash))
