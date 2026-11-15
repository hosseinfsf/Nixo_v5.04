"""Expiry: signal validity based on message time and configured validity window."""

from __future__ import annotations

from engine.core.clock import now_unix


def is_expired(received_at: int, validity_seconds: int, now: Optional[int] = None) -> bool:
    """Return True if the signal is past its validity window."""
    now = now or now_unix()
    age = now - received_at
    return age > validity_seconds
