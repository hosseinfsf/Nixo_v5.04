"""Execution adapters: base interface and implementations."""

from engine.adapters.execution.base import (
    AccountInfo,
    AdapterState,
    ExecutionAdapter,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionInfo,
    SymbolInfo,
    Tick,
)
from engine.adapters.execution.fake import FakeAdapter

try:
    from engine.adapters.execution.mt5 import MT5Adapter  # noqa: F401
except Exception:  # pragma: no cover - MT5 not installed
    MT5Adapter = None  # type: ignore

__all__ = [
    "AccountInfo",
    "AdapterState",
    "ExecutionAdapter",
    "OrderRequest",
    "OrderResult",
    "OrderSide",
    "OrderStatus",
    "OrderType",
    "PositionInfo",
    "SymbolInfo",
    "Tick",
    "FakeAdapter",
    "MT5Adapter",
]
