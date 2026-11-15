"""Pipeline data models and result types."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Optional


class Classification(str, Enum):
    SIGNAL = "signal"
    REPORT = "report"
    REPLY = "reply"
    FORWARD = "forward"
    REPOST = "repost"
    STALE = "stale"
    EDIT = "edit"
    UNKNOWN = "unknown"


class Decision(str, Enum):
    ACCEPT = "accept"
    REJECT = "reject"
    EXPIRE = "expire"
    DUPLICATE = "duplicate"
    EXECUTE = "execute"
    FAIL = "fail"


@dataclass
class ParsedSignal:
    signal_id: Optional[str] = None
    symbol: str = ""
    side: str = ""
    order_kind: str = "MARKET"
    entry: float = 0.0
    sl: float = 0.0
    tp1: float = 0.0
    tp2: float = 0.0
    tp3: float = 0.0
    confidence: float = 1.0
    raw_text: str = ""
    parser: str = "standard"
    filled_fields: list[str] = field(default_factory=list)


@dataclass
class ClassificationResult:
    classification: Classification
    reason: str
    confidence: float = 1.0
    is_forward: bool = False
    is_reply: bool = False
    is_edit: bool = False
    is_report: bool = False
    references_prior: bool = False


@dataclass
class PipelineResult:
    signal_id: str
    source_id: str
    classification: Classification
    decision: Decision
    reason: str
    parsed: Optional[ParsedSignal] = None
    default_stop_applied: bool = False
    tp_filled: bool = False
    ai_completed: bool = False
    orders: list[str] = field(default_factory=list)
    error: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "signal_id": self.signal_id,
            "source_id": self.source_id,
            "classification": self.classification.value,
            "decision": self.decision.value,
            "reason": self.reason,
            "default_stop_applied": self.default_stop_applied,
            "tp_filled": self.tp_filled,
            "ai_completed": self.ai_completed,
            "orders": self.orders,
            "error": self.error,
        }

    from typing import Any
