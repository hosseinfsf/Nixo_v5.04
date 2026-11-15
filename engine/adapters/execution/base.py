"""Execution adapter base interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class AdapterState(str, Enum):
    STARTING = "starting"
    ONLINE = "online"
    DEGRADED = "degraded"
    RECONNECTING = "reconnecting"
    OFFLINE = "offline"
    ERROR = "error"
    STOPPED = "stopped"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    STOP = "STOP"
    STOP_LIMIT = "STOP_LIMIT"


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    PLACED = "PLACED"
    FILLED = "FILLED"
    PARTIAL = "PARTIAL"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


@dataclass
class SymbolInfo:
    symbol: str
    base_symbol: str  # e.g. XAUUSD without suffix
    suffix: str  # e.g. .m
    digits: int
    point: float
    tick_size: float
    tick_value: float
    contract_size: float
    volume_min: float
    volume_max: float
    volume_step: float
    trade_mode: str  # "full", "longonly", "shortonly", "closeonly"
    visible: bool
    tradable: bool
    market_open: bool
    spread: float
    stops_level: float
    freeze_level: float
    filling_modes: list[int]  # MT5 ORDER_FILLING_* values
    margin_mode: str


@dataclass
class Tick:
    symbol: str
    bid: float
    ask: float
    last: float
    volume: float
    time: int


@dataclass
class AccountInfo:
    login: int
    trade_mode: str  # "demo", "real", "contest"
    trade_allowed: bool
    trade_expert: bool
    balance: float
    equity: float
    margin: float
    free_margin: float
    margin_level: float
    currency: str
    server: str
    name: str


@dataclass
class OrderRequest:
    symbol: str
    side: OrderSide
    type: OrderType
    volume: float
    price: Optional[float] = None
    sl: Optional[float] = None
    tp: Optional[float] = None
    comment: str = ""
    magic: int = 0
    deviation: int = 10
    expiry: Optional[int] = None  # unix timestamp for pending orders
    type_filling: Optional[int] = None
    type_time: Optional[int] = None
    signal_id: Optional[str] = None  # idempotency key


@dataclass
class OrderResult:
    success: bool
    retcode: int
    retcode_ex: int
    ticket: Optional[int] = None
    order: Optional[int] = None
    deal: Optional[int] = None
    volume: float = 0.0
    price: float = 0.0
    bid: float = 0.0
    ask: float = 0.0
    comment: str = ""
    request_id: Optional[str] = None
    error_message: str = ""
    dry_run: bool = False


@dataclass
class PositionInfo:
    ticket: int
    symbol: str
    type: OrderSide
    volume: float
    price_open: float
    sl: float
    tp: float
    price_current: float
    profit: float
    swap: float
    comment: str
    magic: int
    time: int


@dataclass
class MarginCheckResult:
    allowed: bool
    required_margin: float
    free_margin: float
    margin_level_after: float
    message: str = ""


class ExecutionAdapter:
    """Interface for execution adapters. The pipeline never imports MT5 directly."""

    name: str = "base"
    state: AdapterState = AdapterState.STOPPED

    async def start(self) -> None:
        raise NotImplementedError

    async def stop(self) -> None:
        raise NotImplementedError

    async def health(self) -> AdapterState:
        raise NotImplementedError

    async def initialize(
        self,
        terminal_path: Optional[str] = None,
        login: Optional[int] = None,
        server: Optional[str] = None,
        password: Optional[str] = None,
    ) -> bool:
        raise NotImplementedError

    async def account_info(self) -> AccountInfo:
        raise NotImplementedError

    async def symbol_info(self, symbol: str) -> SymbolInfo:
        raise NotImplementedError

    async def tick(self, symbol: str) -> Tick:
        raise NotImplementedError

    async def order_check(self, request: OrderRequest) -> MarginCheckResult:
        """Pre-trade check without sending. Must be implemented."""
        raise NotImplementedError

    async def order_send(self, request: OrderRequest) -> OrderResult:
        """Send an order. DRY-RUN adapters return dry_run=True results."""
        raise NotImplementedError

    async def order_modify(self, ticket: int, sl: Optional[float], tp: Optional[float]) -> OrderResult:
        raise NotImplementedError

    async def order_close(self, ticket: int, volume: Optional[float] = None) -> OrderResult:
        raise NotImplementedError

    async def positions(self) -> list[PositionInfo]:
        raise NotImplementedError

    async def orders(self) -> list[OrderResult]:
        """Pending orders."""
        raise NotImplementedError

    async def history(self, from_date: int, to_date: int) -> list[dict]:
        raise NotImplementedError
