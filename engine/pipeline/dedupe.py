"""Dedupe: duplicate signal detection across restarts (persisted in SQLite).

Two layers:
- message-id dedupe: the same source message is never processed twice
  (edits bypass this; see below).
- content-hash dedupe: the same parsed signal (symbol/side/entry/SL/TPs)
  reposted under a new message id, or an edit that did not change levels,
  is a duplicate within the dedupe window. An edit with changed levels has
  a different hash and is processed.
"""

from __future__ import annotations

import hashlib

from engine.store.db import Database

# Same signal content reposted within this window counts as a duplicate.
CONTENT_DEDUPE_WINDOW_SECONDS = 3600


def signal_content_hash(symbol: str, side: str, entry: float, sl: float,
                        tp1: float, tp2: float, tp3: float) -> str:
    payload = f"{symbol}|{side}|{entry:.8f}|{sl:.8f}|{tp1:.8f}|{tp2:.8f}|{tp3:.8f}"
    return hashlib.sha256(payload.encode()).hexdigest()[:32]


class DedupeStore:
    """Tracks processed signal ids and source message ids persistently."""

    def __init__(self, db: Database):
        self.db = db

    def is_processed(self, source_id: str, external_message_id: str) -> bool:
        # Check signal_events for this source+message (stored as signal_id)
        signal_id = f"{source_id}:{external_message_id}"
        row = self.db.execute(
            "SELECT 1 FROM signal_events WHERE signal_id = ? LIMIT 1",
            (signal_id,),
        ).fetchone()
        return row is not None

    def mark_processed(self, source_id: str, external_message_id: str, event_id: str,
                       unix_time: int = 0) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO signal_events (id, signal_id, source_id, action, unix_time, payload_json, created_at) "
            "VALUES (?, ?, ?, 'DEDUP', ?, '{}', ?)",
            (event_id, f"{source_id}:{external_message_id}", source_id, int(unix_time), int(unix_time)),
        )
        self.db.commit()

    def is_signal_processed(self, signal_id: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM signal_events WHERE signal_id = ? LIMIT 1", (signal_id,)
        ).fetchone()
        return row is not None

    # -- content-hash dedupe (reposts / unchanged edits) --

    def is_content_processed(self, source_id: str, content_hash: str,
                             now_unix: int,
                             window_seconds: int = CONTENT_DEDUPE_WINDOW_SECONDS) -> bool:
        signal_id = f"{source_id}:hash:{content_hash}"
        row = self.db.execute(
            "SELECT unix_time FROM signal_events WHERE signal_id = ? "
            "ORDER BY unix_time DESC LIMIT 1",
            (signal_id,),
        ).fetchone()
        if row is None:
            return False
        seen_at = int(row[0] or 0)
        # Rows written before timestamps were recorded (unix_time=0) still
        # count as seen; otherwise the hash expires after the window.
        return seen_at == 0 or (now_unix - seen_at) <= window_seconds

    def mark_content_processed(self, source_id: str, content_hash: str,
                               event_id: str, unix_time: int) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO signal_events (id, signal_id, source_id, action, unix_time, payload_json, created_at) "
            "VALUES (?, ?, ?, 'DEDUP_HASH', ?, '{}', ?)",
            (event_id, f"{source_id}:hash:{content_hash}", source_id,
             int(unix_time), int(unix_time)),
        )
        self.db.commit()
