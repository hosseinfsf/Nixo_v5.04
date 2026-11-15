"""UTC clock for the engine. All timestamps are UTC internally."""

from __future__ import annotations

import time
from datetime import datetime, timezone


def now_utc() -> datetime:
    """Return current time as timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def now_unix() -> int:
    """Return current Unix timestamp in seconds (UTC)."""
    return int(time.time())


def to_unix(dt: datetime) -> int:
    """Convert a datetime to Unix timestamp (UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())
