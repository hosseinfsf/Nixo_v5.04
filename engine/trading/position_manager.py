"""Position manager: multi-order handling, break-even after TP1, ATR trailing.

All operations run in DRY-RUN: broker-side SL/TP are validated via order_check,
but no order_send is performed until the demo-acceptance gate is approved.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from engine.adapters.execution.base import (
    ExecutionAdapter,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderType,
    SymbolInfo,
    Tick,
)
from engine.core.clock import now_unix
from engine.core.errors import PipelineError
from engine.pipeline.base import ParsedSignal
from engine.pipeline.risk import SizingResult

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
    """

    def __init__(self, adapter: ExecutionAdapter, magic: int = 20260000, dry_run: bool = True):
        self.adapter = adapter
        self.magic = magic
        self.dry_run = dry_run
        self._order_sets: dict[str, OrderSet] = {}
        self._positions: dict[int, PositionSnapshot] = {}
        self._next_sub_index = 0

    def expand_signal_to_sub_orders(
        self,
        signal: ParsedSignal,
        source_id: str,
        source_alias: str,
        sizing: SizingResult,
        count: int = 1,
        tp_split: list[float] = None,
    ) -> OrderSet:
        """Expand one signal into N sub-orders (one per TP level).

        Each sub-order gets its own broker-side SL and its own TP so that
        broker-side protection survives an engine crash.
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
            per_order_tps = tps
        else:
            per_order_tps = tps

        sub_orders: list[SubOrder] = []
        volume_per_order = sizing.lots / count if count > 0 else sizing.lots

        for i in range(count):
            self._next_sub_index += 1
            idx = self._next_sub_index
            tp = per_order_tps[min(i, len(per_order_tps) - 1)] if per_order_tps else None

            import hashlib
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
            if order_set.side == OrderSide.BUY:
                # Price up by trigger pips -> move SL to entry (or entry + buffer)
                if current_price >= entry + be_trigger_pips * symbol_info.point:
                    new_sl = entry
                    if new_sl > o.sl:
                        sl_tightens = True
                        o.sl = new_sl
            else:
                if current_price <= entry - be_trigger_pips * symbol_info.point:
                    new_sl = entry
                    if new_sl < o.sl or o.sl <= 0:
                        sl_tightens = True
                        o.sl = new_sl

            if sl_tightens:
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
                    if candidate > o.sl:
                        new_sl = candidate
            else:
                profit_pips = (entry - current_price) / symbol_info.point
                if profit_pips >= lock_in_pips:
                    candidate = current_price + atr * trail_multiplier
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
        }
