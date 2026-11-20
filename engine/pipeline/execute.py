"""Execute: orchestrate order execution through the ExecutionAdapter.

DRY-RUN by default: order_check only, no order_send.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Optional

from engine.adapters.execution.base import (
    AccountInfo,
    ExecutionAdapter,
    OrderRequest,
    OrderSide,
    OrderType,
    OrderResult,
    SymbolInfo,
)
from engine.core.clock import now_unix
from engine.core.errors import AdapterError, PipelineError
from engine.pipeline.base import ParsedSignal

log = logging.getLogger("nixo.engine.pipeline.execute")


class ExecutionMode(str):
    DRY_RUN = "dry_run"
    DEMO = "demo"
    REAL = "real"


@dataclass
class ExecutionPlan:
    signal_id: str
    source_id: str
    symbol: str
    side: OrderSide
    orders: list[OrderRequest] = field(default_factory=list)
    mode: str = ExecutionMode.DRY_RUN
    magic: int = 0
    source_alias: str = ""


class Executor:
    """Executes parsed signals through an ExecutionAdapter.

    DRY-RUN: full pipeline, order_check only, no order_send (section 5.7).
    """

    def __init__(
        self,
        adapter: ExecutionAdapter,
        mode: str = ExecutionMode.DRY_RUN,
        magic: int = 20260000,
        order_send_enabled: bool = False,
    ):
        self.adapter = adapter
        self.mode = mode
        self.magic = magic
        self.order_send_enabled = bool(order_send_enabled)
        self._order_index = 0

    async def execute_signal(
        self,
        signal: ParsedSignal,
        source_id: str,
        source_alias: str,
        account: AccountInfo,
        symbol_info: SymbolInfo,
        lots: float,
        count: int = 1,
        tp_split: list[float] = None,
    ) -> list[OrderResult]:
        """Execute one signal into N orders (one per TP). DRY-RUN by default."""
        results: list[OrderResult] = []

        if self.mode == ExecutionMode.DRY_RUN:
            log.info("DRY-RUN: would execute signal %s for %s %s @ lots=%.4f", signal.signal_id if hasattr(signal, 'signal_id') else '?', signal.side, signal.symbol, lots)
            # Still run order_check for each would-be order
            for i in range(count):
                req = self._build_request(signal, source_id, source_alias, symbol_info, lots, i, tp_split)
                try:
                    check = await self.adapter.order_check(req)
                    result = OrderResult(
                        success=getattr(check, "allowed", False),
                        retcode=10009 if getattr(check, "allowed", False) else 10018,
                        retcode_ex=0,
                        ticket=None,
                        price=req.price or 0.0,
                        comment=req.comment,
                        error_message="" if getattr(check, "allowed", False) else getattr(check, "message", "rejected"),
                        dry_run=True,
                    )
                except Exception as exc:
                    result = OrderResult(
                        success=False, retcode=-1, retcode_ex=0,
                        error_message=str(exc), dry_run=True,
                    )
                results.append(result)
            return results

        # DEMO/REAL: actual order_send only when explicitly enabled (safe default:
        # check-only). The ExecutionGuard is the authorization authority upstream.
        for i in range(count):
            req = self._build_request(signal, source_id, source_alias, symbol_info, lots, i, tp_split)
            try:
                check = await self.adapter.order_check(req)
                if not getattr(check, "allowed", False):
                    results.append(OrderResult(
                        success=False, retcode=10018, retcode_ex=0,
                        error_message=getattr(check, "message", "rejected"), dry_run=False,
                    ))
                    continue
                if not self.order_send_enabled:
                    results.append(OrderResult(
                        success=True, retcode=10009, retcode_ex=0,
                        ticket=None, price=req.price or 0.0, comment=req.comment,
                        error_message="order_send disabled by configuration",
                        dry_run=True,
                    ))
                    continue
                result = await self.adapter.order_send(req)
                results.append(result)
            except Exception as exc:
                log.exception("order_send failed for signal %s", signal.signal_id if hasattr(signal, 'signal_id') else '?')
                results.append(OrderResult(
                    success=False, retcode=-1, retcode_ex=0,
                    error_message=str(exc), dry_run=False,
                ))
        return results

    def _build_request(
        self,
        signal: ParsedSignal,
        source_id: str,
        source_alias: str,
        symbol_info: SymbolInfo,
        lots: float,
        index: int,
        tp_split: list[float] = None,
    ) -> OrderRequest:
        side = OrderSide.BUY if signal.side == "BUY" else OrderSide.SELL
        ot = OrderType.MARKET
        if signal.order_kind == "LIMIT":
            ot = OrderType.LIMIT
        elif signal.order_kind == "STOP":
            ot = OrderType.STOP

        # Determine price from tick or entry
        price = signal.entry if signal.entry > 0 else None

        # TP for this order index (split)
        tp = None
        tps = [t for t in [signal.tp1, signal.tp2, signal.tp3] if t > 0]
        if tp_split and len(tp_split) == len(tps):
            tp = tps[index] if index < len(tps) else None
        elif tps:
            tp = tps[min(index, len(tps) - 1)]

        comment = f"NX|{source_alias[:8]}|{self._short_id(signal)}|{index + 1}"
        if len(comment) > 31:
            comment = comment[:31]

        self._order_index += 1

        return OrderRequest(
            symbol=signal.symbol,
            side=side,
            type=ot,
            volume=lots,
            price=price,
            sl=signal.sl if signal.sl > 0 else None,
            tp=tp,
            comment=comment,
            magic=self.magic,
            deviation=10,
            signal_id=getattr(signal, "signal_id", None),
        )

    @staticmethod
    def _short_id(signal: ParsedSignal) -> str:
        import hashlib
        payload = f"{signal.symbol}|{signal.side}|{signal.sl}|{signal.tp1}"
        return hashlib.sha256(payload.encode()).hexdigest()[:8]
