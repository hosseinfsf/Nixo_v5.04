"""Reconciliation: match engine order_sets/positions to broker tickets by magic number.

Also includes the EA conflict guard: reads ea_status.json to detect whether the
MT5 EA is running the same magic, and refuses to place orders when a conflict
would cause duplicate positions / competing SL-TP management.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from engine.adapters.execution.base import (
    ExecutionAdapter,
    OrderSide,
    PositionInfo,
)
from engine.core.clock import now_unix
from engine.core.errors import ReconciliationError, ValidationError
from engine.store.db import Database, Repositories

log = logging.getLogger("nixo.engine.trading.reconciliation")


@dataclass
class ReconciliationRecord:
    ticket: int
    symbol: str
    side: OrderSide
    volume: float
    price_open: float
    sl: Optional[float]
    tp: Optional[float]
    magic: int
    comment: str
    signal_id: Optional[str]
    engine_order_set_id: Optional[str]
    matched: bool = False
    status: str = "open"  # open / closed / matched / orphan / conflict


@dataclass
class ReconciliationResult:
    reconciled: list[ReconciliationRecord] = field(default_factory=list)
    orphans: list[ReconciliationRecord] = field(default_factory=list)  # broker positions with no engine record
    engine_orphans: list[str] = field(default_factory=list)  # engine order_sets with no broker ticket
    conflicts: list[str] = field(default_factory=list)
    matched_count: int = 0
    summary: dict = field(default_factory=dict)


class EAConflictGuard:
    """Guards against running the engine alongside an MT5 EA using the same magic.

    Reads ea_status.json (written by the EA heartbeat). If the EA is active and
    shares this engine's magic, order placement is blocked unless overridden.
    """

    def __init__(self, ea_status_path: Path, engine_magic: int):
        self.ea_status_path = Path(ea_status_path)
        self.engine_magic = engine_magic
        self._last_status: Optional[dict] = None
        self._last_read: int = 0

    def read_status(self, force: bool = False) -> Optional[dict]:
        now = now_unix()
        if not force and self._last_status is not None and (now - self._last_read) < 5:
            return self._last_status
        if not self.ea_status_path.exists():
            self._last_status = None
            self._last_read = now
            return None
        try:
            data = json.loads(self.ea_status_path.read_text(encoding="utf-8"))
            self._last_status = data
            self._last_read = now
            return data
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("Failed to read ea_status.json: %s", exc)
            self._last_status = None
            self._last_read = now
            return None

    def conflict(self) -> Optional[dict]:
        """Return conflict details if EA would conflict with engine order placement.

        Conflict conditions (any one triggers a block):
        - EA is active (running/active/online) with the same magic as the engine
        - EA signal intake is enabled (signal_intake == true)
        - EA is in EXTERNAL mode (trade_mode == "EXTERNAL" or mode == "external")
        - EA system_enabled == true (EA is managing trades itself)
        """
        status = self.read_status()
        if status is None:
            return None

        ea_magic = status.get("magic")
        ea_state = status.get("state", "stopped")
        ea_login = status.get("login")
        ea_trade_mode = status.get("trade_mode", "")
        ea_mode = status.get("mode", "")
        ea_signal_intake = status.get("signal_intake", False)
        ea_system_enabled = status.get("system_enabled", False)

        reasons: list[str] = []

        # 1. Same magic + active EA
        if ea_magic == self.engine_magic and ea_state in ("running", "active", "online"):
            reasons.append("same_magic_active")

        # 2. EA signal intake enabled (EA is consuming signals itself)
        if ea_signal_intake is True:
            reasons.append("ea_signal_intake_enabled")

        # 3. EA in EXTERNAL mode (external trade management)
        if str(ea_trade_mode).upper() == "EXTERNAL" or str(ea_mode).lower() == "external":
            reasons.append("ea_external_mode")

        # 4. EA system_enabled (EA managing trades independently)
        if ea_system_enabled is True:
            reasons.append("ea_system_enabled")

        if not reasons:
            return None

        return {
            "conflict": True,
            "ea_magic": ea_magic,
            "engine_magic": self.engine_magic,
            "ea_state": ea_state,
            "ea_login": ea_login,
            "reasons": reasons,
            "message": "EA conflict: " + ", ".join(reasons) + "; engine order placement blocked",
        }

    def is_blocked(self) -> bool:
        return self.conflict() is not None


class Reconciler:
    """Matches engine order_sets to broker positions by magic number + ticket."""

    def __init__(
        self,
        adapter: ExecutionAdapter,
        db: Database,
        magic: int,
        ea_guard: Optional[EAConflictGuard] = None,
    ):
        self.adapter = adapter
        self.db = db
        self.repos = Repositories(db)
        self.magic = magic
        self.ea_guard = ea_guard

    async def reconcile(self) -> ReconciliationResult:
        """Full reconciliation: fetch broker positions, match by magic, detect orphans/conflicts."""
        result = ReconciliationResult()

        # EA conflict guard check
        if self.ea_guard is not None:
            conflict = self.ea_guard.conflict()
            if conflict is not None:
                result.conflicts.append(json.dumps(conflict))
                log.error("EA conflict detected: %s", conflict["message"])

        # Fetch broker positions
        try:
            broker_positions: list[PositionInfo] = await self.adapter.positions()
        except Exception as exc:
            raise ReconciliationError(f"Failed to fetch broker positions: {exc}") from exc

        # Filter to our magic
        our_positions = [p for p in broker_positions if p.magic == self.magic]

        # Build engine order sets (from DB orders + in-memory)
        engine_tickets: dict[int, str] = {}  # ticket -> signal_id/order_set id
        orders = self.repos.list_orders(limit=10000)
        for o in orders:
            ticket = o.get("ticket")
            if ticket is not None:
                engine_tickets[int(ticket)] = o.get("signal_id") or o.get("id")

        # Match broker positions to engine records
        matched_tickets: set[int] = set()
        for p in our_positions:
            rec = ReconciliationRecord(
                ticket=p.ticket,
                symbol=p.symbol,
                side=p.type,
                volume=p.volume,
                price_open=p.price_open,
                sl=p.sl,
                tp=p.tp,
                magic=p.magic,
                comment=p.comment,
                signal_id=engine_tickets.get(p.ticket),
                engine_order_set_id=None,
                matched=False,
                status="open",
            )
            if p.ticket in engine_tickets:
                rec.matched = True
                rec.status = "matched"
                result.reconciled.append(rec)
                matched_tickets.add(p.ticket)
                result.matched_count += 1
            else:
                rec.status = "orphan"
                result.orphans.append(rec)

        # Engine orphans: orders with tickets not found on broker
        for ticket, signal_id in engine_tickets.items():
            if ticket not in matched_tickets and ticket > 0:
                result.engine_orphans.append(signal_id or str(ticket))

        # Build summary
        result.summary = {
            "magic": self.magic,
            "broker_positions_total": len(broker_positions),
            "our_positions": len(our_positions),
            "matched": result.matched_count,
            "orphans": len(result.orphans),
            "engine_orphans": len(result.engine_orphans),
            "conflicts": len(result.conflicts),
            "reconciled_at": now_unix(),
        }
        return result

    async def apply_reconciliation_actions(self, result: ReconciliationResult) -> dict:
        """Optionally close orphan broker positions (configurable). Default: report only."""
        actions = {"closed_orphans": [], "skipped": []}
        for rec in result.orphans:
            # Default: do not auto-close orphans; log and skip
            log.warning("Orphan broker position ticket=%d symbol=%s not in engine records", rec.ticket, rec.symbol)
            actions["skipped"].append({"ticket": rec.ticket, "reason": "auto_close_disabled"})
        return actions

    def health(self) -> dict:
        return {
            "magic": self.magic,
            "ea_guard_configured": self.ea_guard is not None,
            "ea_blocked": self.ea_guard.is_blocked() if self.ea_guard else False,
        }


def default_ea_status_path() -> Path:
    """Default location for ea_status.json next to the data dir."""
    return Path.cwd() / "data" / "ea_status.json"
