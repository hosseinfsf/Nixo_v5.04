"""Audit log: records every sensitive action for accountability."""

from __future__ import annotations

from typing import Any, Optional

from engine.core.clock import now_unix
from engine.store.db import Database


class AuditLogger:
    def __init__(self, db: Database):
        self.db = db

    def log(
        self,
        actor_id: Optional[str],
        action: str,
        target: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        self.db.insert_audit_log(actor_id, action, target, details)
