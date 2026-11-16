"""Dedupe: duplicate signal detection across restarts (persisted in SQLite)."""

from __future__ import annotations

from typing import Optional

from engine.store.db import Database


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

    def mark_processed(self, source_id: str, external_message_id: str, event_id: str) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO signal_events (id, signal_id, source_id, action, unix_time, payload_json, created_at) "
            "VALUES (?, ?, ?, 'DEDUP', ?, '{}', ?)",
            (event_id, f"{source_id}:{external_message_id}", source_id, 0, 0),
        )
        self.db.commit()

    def is_signal_processed(self, signal_id: str) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM signal_events WHERE signal_id = ? LIMIT 1", (signal_id,)
        ).fetchone()
        return row is not None
