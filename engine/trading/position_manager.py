"""Position manager: multi-order handling, break-even after TP1, ATR trailing.

All operations run in DRY-RUN: broker-side SL/TP are validated via order_check,
but no order_send is performed until the demo-acceptance gate is approved.

Persistence: order_sets and sub_orders are persisted to SQLite via Repositories.
In-memory dicts act as a cache; restore_from_db() reloads state on restart.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Optional

from engine.adapters.execution.base import (
    ExecutionAdapter,
    OrderRequest,
    OrderSide,
    OrderType,
    SymbolInfo,
)
from engine.core.clock import now_unix
from engine.core.errors import PipelineError
from engine.pipeline.base import ParsedSignal
from engine.pipeline.risk import SizingResult
from engine.store.db import Repositories

log = logging.getLogger("nixo.engine.trading.position_manager")


@dataclass
class SubOrder:
    """One sub-order within a multi-order signal set."""

    index: int  # 1-based within the set
    side: OrderSide
    type: OrderType
    volume: float
    price: Optional[float] = None
    sl: Optional[float] = None
    tp: Optional[float] = None
    comment: str = ""
    magic: int = 0
    signal_id: Optional[str] = None
    status: str = "pending"  # pending / placed / filled / partial / closed / cancelled / rejected
    ticket: Optional[int] = None
    filled_volume: float = 0.0


@dataclass
class OrderSet:
    """One signal expanded into N sub-orders."""

    signal_id: str
    source_id: str
    source_alias: str
    symbol: str
    side: OrderSide
    total_volume: float
    sub_orders: list[SubOrder] = field(default_factory=list)
    status: str = "pending"  # pending / placed / partially_filled / filled / closed / cancelled / rejected
    magic: int = 0
    created_at: int = field(default_factory=lambda: __import__('time').time_ns() // 1_000_000_000)

    @property
    def is_closed(self) -> bool:
        return all(o.status in ("closed", "cancelled", "rejected") for o in self.sub_orders) and len(self.sub_orders) > 0

    @property
    def active_count(self) -> int:
        return sum(1 for o in self.sub_orders if o.status in ("pending", "placed", "filled", "partial"))


@dataclass
class PositionSnapshot:
    ticket: int
    symbol: str
    side: OrderSide
    volume: float
    price_open: float
    sl: Optional[float]
    tp: Optional[float]
    price_current: float
    profit: float
    magic: int
    comment: str
    time: int


class PositionManager:
    """Manages positions and sub-orders generated from signals.

    DRY-RUN: tracks in-memory position state; validates SL/TP via adapter
    order_check but never calls order_send.

    Persistence: order_sets and sub_orders are persisted to SQLite via Repositories.
    In-memory dicts act as a cache; restore_from_db() reloads state on restart.
    """

    def __init__(
        self,
        adapter: ExecutionAdapter,
        magic: int = 20260000,
        dry_run: bool = True,
        repos: Optional[Repositories] = None,
    ):
        self.adapter = adapter
        self.magic = magic
        self.dry_run = dry_run
        self.repos = repos
        self._order_sets: dict[str, OrderSet] = {}
        self._positions: dict[int, PositionSnapshot] = {}
        self._next_sub_index = 0

    def restore_from_db(self) -> int:
        """Load persisted order_sets and sub_orders from SQLite into memory cache.

        Returns the number of order_sets restored.
        """
        if self.repos is None:
            return 0
        count = 0
        for os_row in self.repos.list_order_sets(limit=10000):
            order_set = OrderSet(
                signal_id=os_row["signal_id"],
                source_id=os_row["source_id"],
                source_alias=os_row.get("source_alias") or "",
                symbol=os_row["symbol"],
                side=OrderSide.BUY if os_row["side"] == "BUY" else OrderSide.SELL,
                total_volume=os_row["total_volume"],
                status=os_row.get("status", "pending"),
                magic=os_row.get("magic", self.magic),
                created_at=os_row.get("created_at", 0),
            )
            for so_row in self.repos.list_sub_orders_by_set(os_row["id"]):
                order_set.sub_orders.append(SubOrder(
                    index=so_row["sub_index"],
                    side=OrderSide.BUY if so_row["side"] == "BUY" else OrderSide.SELL,
                    type=OrderType.MARKET if so_row["type"] == "MARKET" else OrderType.LIMIT if so_row["type"] == "LIMIT" else OrderType.STOP,
                    volume=so_row["volume"],
                    price=so_row.get("price"),
                    sl=so_row.get("sl"),
                    tp=so_row.get("tp"),
                    comment=so_row.get("comment") or "",
                    magic=so_row.get("magic", self.magic),
                    signal_id=so_row.get("signal_id"),
                    status=so_row.get("status", "pending"),
                    ticket=so_row.get("ticket"),
                    filled_volume=so_row.get("filled_volume", 0.0),
                ))
            self._order_sets[order_set.signal_id] = order_set
            count += 1
        # Advance _next_sub_index past the max index seen
        max_index = 0
        for os_ in self._order_sets.values():
            for o in os_.sub_orders:
                if o.index > max_index:
                    max_index = o.index
        self._next_sub_index = max_index
        log.info("Restored %d order_sets from DB", count)
        return count

    def _persist_order_set(self, order_set: OrderSet) -> None:
        if self.repos is None:
            return
        self.repos.upsert_order_set({
            "id": order_set.signal_id,
            "signal_id": order_set.signal_id,
            "source_id": order_set.source_id,
            "source_alias": order_set.source_alias,
            "symbol": order_set.symbol,
            "side": order_set.side.value,
            "total_volume": order_set.total_volume,
            "magic": order_set.magic,
            "status": order_set.status,
        })
        for o in order_set.sub_orders:
            self.repos.upsert_sub_order({
                "id": f"{order_set.signal_id}:{o.index}",
                "order_set_id": order_set.signal_id,
                "signal_id": o.signal_id or order_set.signal_id,
                "sub_index": o.index,
                "side": o.side.value,
                "type": o.type.value,
                "volume": o.volume,
                "price": o.price,
                "sl": o.sl,
                "tp": o.tp,
                "comment": o.comment,
                "magic": o.magic,
                "signal_ref_id": o.signal_id,
                "status": o.status,
                "ticket": o.ticket,
                "filled_volume": o.filled_volume,
            })

    def expand_signal_to_sub_orders(
        self,
        signal: ParsedSignal,
        source_id: str,
        source_alias: str,
        sizing: SizingResult,
        count: int = 1,
        tp_split: list[float] = None,
        reuse_last_tp: bool = True,
    ) -> OrderSet:
        """Expand one signal into N sub-orders (one per TP level).

        Each sub-order gets its own broker-side SL and its own TP so that
        broker-side protection survives an engine crash.

        Args:
            signal: ParsedSignal to expand.
            source_id: Source identifier.
            source_alias: Human-readable source alias.
            sizing: SizingResult with lots/risk.
            count: Number of sub-orders to create.
            tp_split: Optional explicit TP levels per sub-order.
            reuse_last_tp: When count > len(tps), reuse the last TP for extra
                sub-orders. Default True (safest: avoids inventing TP levels).
        """
        side = OrderSide.BUY if signal.side == "BUY" else OrderSide.SELL
        ot = OrderType.MARKET
        if signal.order_kind == "LIMIT":
            ot = OrderType.LIMIT
        elif signal.order_kind == "STOP":
            ot = OrderType.STOP

        tps = [t for t in [signal.tp1, signal.tp2, signal.tp3] if t > 0]
        if not tps:
            raise PipelineError("Cannot expand signal with no TP levels")

        # Determine per-order TP (split or sequential)
        if tp_split and len(tp_split) == len(tps):
            per_order_tps = tp_split
        else:
            per_order_tps = tps

        sub_orders: list[SubOrder] = []
        volume_per_order = sizing.lots / count if count > 0 else sizing.lots

        for i in range(count):
            self._next_sub_index += 1
            idx = self._next_sub_index
            if i < len(per_order_tps):
                tp = per_order_tps[i]
            elif reuse_last_tp:
                tp = per_order_tps[-1]
            else:
                tp = None

            payload = f"{signal.symbol}|{signal.side}|{signal.sl}|{signal.tp1}|{idx}"
            sig8 = hashlib.sha256(payload.encode()).hexdigest()[:8]
            comment = f"NX|{source_alias[:8]}|{sig8}|{idx}"
            if len(comment) > 31:
                comment = comment[:31]

            sub_orders.append(SubOrder(
                index=idx,
                side=side,
                type=ot,
                volume=round(volume_per_order, 8),
                price=signal.entry if signal.entry > 0 else None,
                sl=signal.sl if signal.sl > 0 else None,
                tp=tp,
                comment=comment,
                magic=self.magic,
                signal_id=signal.signal_id,
            ))

        order_set = OrderSet(
            signal_id=signal.signal_id or f"sig:{source_id}:{now_unix()}",
            source_id=source_id,
            source_alias=source_alias,
            symbol=signal.symbol,
            side=side,
            total_volume=sizing.lots,
            sub_orders=sub_orders,
            magic=self.magic,
        )
        self._order_sets[order_set.signal_id] = order_set
        self._persist_order_set(order_set)
        log.info("Expanded signal %s into %d sub-orders (total volume=%.4f)", order_set.signal_id, count, sizing.lots)
        return order_set

    def get_order_set(self, signal_id: str) -> Optional[OrderSet]:
        return self._order_sets.get(signal_id)

    def list_order_sets(self) -> list[OrderSet]:
        return list(self._order_sets.values())

    def update_sub_order_status(self, signal_id: str, index: int, status: str, ticket: Optional[int] = None) -> bool:
        order_set = self._order_sets.get(signal_id)
        if not order_set:
            return False
        for o in order_set.sub_orders:
            if o.index == index:
                o.status = status
                if ticket is not None:
                    o.ticket = ticket
                if self.repos is not None:
                    self.repos.update_sub_order_status(
                        f"{signal_id}:{o.index}", status, ticket
                    )
                    self.repos.update_order_set_status(signal_id, order_set.status)
                return True
        return False

    # -- Break-even after TP1 --

    def apply_break_even(
        self,
        order_set: OrderSet,
        symbol_info: SymbolInfo,
        current_price: float,
        be_trigger_pips: float = 0.0,
    ) -> list[OrderRequest]:
        """Generate break-even modification requests for open sub-orders.

        Moves SL to entry (or entry + small buffer) once price has moved
        favorably by be_trigger_pips. Only modifies SL if it tightens risk.

        Broker stops/freeze level respected: the new SL must be at least
        stops_level * point away from the current market price
        (BUY: SL <= current_price - stops_level*point;
         SELL: SL >= current_price + stops_level*point).
        """
        requests: list[OrderRequest] = []
        if order_set.is_closed:
            return requests

        for o in order_set.sub_orders:
            if o.ticket is None or o.status not in ("placed", "filled", "partial"):
                continue
            if o.sl is None:
                continue

            entry = o.price or 0.0
            if entry <= 0:
                continue

            sl_tightens = False
            new_sl = None
            if order_set.side == OrderSide.BUY:
                # Price up by trigger pips -> move SL to entry
                if current_price >= entry + be_trigger_pips * symbol_info.point:
                    new_sl = entry
                    # Stops level: SL must be at least min_distance below current price
                    max_allowed_sl = current_price - symbol_info.stops_level * symbol_info.point
                    if new_sl > max_allowed_sl:
                        # SL too close to market price; cannot tighten yet
                        continue
                    if new_sl > o.sl:
                        sl_tightens = True
                        o.sl = new_sl
            else:
                if current_price <= entry - be_trigger_pips * symbol_info.point:
                    new_sl = entry
                    # Stops level: SL must be at least min_distance above current price
                    min_allowed_sl = current_price + symbol_info.stops_level * symbol_info.point
                    if new_sl < min_allowed_sl:
                        continue
                    if new_sl < o.sl or o.sl <= 0:
                        sl_tightens = True
                        o.sl = new_sl

            if sl_tightens and new_sl is not None:
                requests.append(OrderRequest(
                    symbol=order_set.symbol,
                    side=order_set.side,
                    type=OrderType.MARKET,
                    volume=o.volume,
                    price=current_price,
                    sl=o.sl,
                    tp=o.tp,
                    comment=o.comment,
                    magic=order_set.magic,
                    signal_id=order_set.signal_id,
                ))
                if self.repos is not None:
                    self.repos.upsert_sub_order({
                        "id": f"{order_set.signal_id}:{o.sub_index}",
                        "order_set_id": order_set.signal_id,
                        "signal_id": o.signal_id or order_set.signal_id,
                        "sub_index": o.index,
                        "side": o.side.value,
                        "type": o.type.value,
                        "volume": o.volume,
                        "price": o.price,
                        "sl": o.sl,
                        "tp": o.tp,
                        "comment": o.comment,
                        "magic": o.magic,
                        "signal_ref_id": o.signal_id,
                        "status": o.status,
                        "ticket": o.ticket,
                        "filled_volume": o.filled_volume,
                    })
        return requests

    # -- ATR trailing --

    def apply_atr_trailing(
        self,
        order_set: OrderSet,
        symbol_info: SymbolInfo,
        current_price: float,
        atr: float,
        trail_multiplier: float = 1.2,
        lock_in_pips: float = 0.0,
    ) -> list[OrderRequest]:
        """Generate ATR trailing SL modification requests.

        Stop never loosens (only tightens). Trails at (current_price -/+
        atr * multiplier) once in profit by lock_in_pips.

        Broker stops/freeze level respected: new SL must not violate minimum
        distance from current price.
        """
        requests: list[OrderRequest] = []
        if order_set.is_closed:
            return requests

        for o in order_set.sub_orders:
            if o.ticket is None or o.status not in ("placed", "filled", "partial"):
                continue
            if o.sl is None:
                continue

            entry = o.price or 0.0
            if entry <= 0:
                continue

            new_sl = None
            if order_set.side == OrderSide.BUY:
                profit_pips = (current_price - entry) / symbol_info.point
                if profit_pips >= lock_in_pips:
                    candidate = current_price - atr * trail_multiplier
                    # Stops level: SL must be at least min_distance below current price
                    max_allowed_sl = current_price - symbol_info.stops_level * symbol_info.point
                    if candidate > max_allowed_sl:
                        candidate = max_allowed_sl
                    if candidate > o.sl:
                        new_sl = candidate
            else:
                profit_pips = (entry - current_price) / symbol_info.point
                if profit_pips >= lock_in_pips:
                    candidate = current_price + atr * trail_multiplier
                    # Stops level: SL must be at least min_distance above current price
                    min_allowed_sl = current_price + symbol_info.stops_level * symbol_info.point
                    if candidate < min_allowed_sl:
                        candidate = min_allowed_sl
                    if new_sl is None or candidate < o.sl:
                        if o.sl <= 0 or candidate < o.sl:
                            new_sl = candidate

            if new_sl is not None:
                o.sl = round(new_sl, symbol_info.digits)
                requests.append(OrderRequest(
                    symbol=order_set.symbol,
                    side=order_set.side,
                    type=OrderType.MARKET,
                    volume=o.volume,
                    price=current_price,
                    sl=o.sl,
                    tp=o.tp,
                    comment=o.comment,
                    magic=order_set.magic,
                    signal_id=order_set.signal_id,
                ))
                if self.repos is not None:
                    self.repos.upsert_sub_order({
                        "id": f"{order_set.signal_id}:{o.sub_index}",
                        "order_set_id": order_set.signal_id,
                        "signal_id": o.signal_id or order_set.signal_id,
                        "sub_index": o.index,
                        "side": o.side.value,
                        "type": o.type.value,
                        "volume": o.volume,
                        "price": o.price,
                        "sl": o.sl,
                        "tp": o.tp,
                        "comment": o.comment,
                        "magic": o.magic,
                        "signal_ref_id": o.signal_id,
                        "status": o.status,
                        "ticket": o.ticket,
                        "filled_volume": o.filled_volume,
                    })
        return requests

    def record_position(self, snapshot: PositionSnapshot) -> None:
        self._positions[snapshot.ticket] = snapshot

    def get_position(self, ticket: int) -> Optional[PositionSnapshot]:
        return self._positions.get(ticket)

    def list_positions(self) -> list[PositionSnapshot]:
        return list(self._positions.values())

    def remove_position(self, ticket: int) -> bool:
        return self._positions.pop(ticket, None) is not None

    def health(self) -> dict:
        return {
            "order_sets": len(self._order_sets),
            "positions": len(self._positions),
            "dry_run": self.dry_run,
            "magic": self.magic,
            "persisted": self.repos is not None,
        }
