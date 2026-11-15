"""Identifier generation for signals, orders, events."""

from __future__ import annotations

import secrets
import uuid


def new_id(prefix: str = "nx") -> str:
    """Generate a new unique id with optional prefix."""
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def new_signal_id(source_id: str, external_id: str) -> str:
    """Deterministic signal id from source + external message id."""
    return f"sig:{source_id}:{external_id}"


def new_event_id() -> str:
    return f"evt:{secrets.token_hex(12)}"


def new_order_id() -> str:
    return f"ord:{secrets.token_hex(12)}"
