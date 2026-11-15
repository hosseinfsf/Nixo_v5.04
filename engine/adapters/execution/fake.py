"""FakeAdapter: in-memory execution adapter for testing without MT5.

Supports failure injection for requote, off quotes, market closed, invalid
stops, no money, disconnect mid-order, partial fill, terminal restart.
"""

from __future__ import annotations

import asyncio
import random
from typing import Any, Optional

from engine.adapters.execution.base import (
    AccountInfo,
    AdapterState,
    ExecutionAdapter,
    OrderResult,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
    PositionInfo,
    SymbolInfo,
    Tick,
)
from engine.core.clock import now_unix
from engine.core.errors import AdapterError


class FailureMode:
    """Failure injection flags. Set these on the adapter to simulate failures."""

    def __init__(self) -> None:
        self.requote: bool = False
        self.off_quotes: bool = False
        self.market_closed: bool = False
        self.invalid_stops: bool = False
        self.no_money: bool = False
        self.disconnect_mid_order: bool = False
        self.partial_fill: bool = False
        self.terminal_restart: bool = False
        self.order_check_fail: bool = False
        self.reject_rate: float = 0.0  # 0.0 to 1.0 random reject probability


class FakeAdapter(ExecutionAdapter):
    name = "fake"

    def __init__(self) -> None:
        super().__init__()
        self.state = AdapterState.STARTING
        self._symbols: dict[str, SymbolInfo] = {}
        self._ticks: dict[str, Tick] = {}
        self._orders: dict[int, OrderResult] = {}
        self._positions: dict[int, PositionInfo] = {}
        self._next_ticket = 100000
        self._lock = asyncio.Lock()
        self.failures = FailureMode()
        self._connected = False
        self._trading_allowed = True
        self._account: Optional[AccountInfo] = None
        self._order_send_calls: list[OrderRequest] = []
        self._order_check_calls: list[OrderRequest] = []

    async def start(self) -> None:
        self.state = AdapterState.ONLINE
        self._connected = True

    async def stop(self) -> None:
        self.state = AdapterState.STOPPED
        self._connected = False

    async def health(self) -> AdapterState:
        return self.state

    async def initialize(
        self,
        terminal_path: Optional[str] = None,
        login: Optional[int] = None,
        server: Optional[str] = None,
        password: Optional[str] = None,
    ) -> bool:
        if self.failures.terminal_restart:
            self.state = AdapterState.ERROR
            return False
        self._connected = True
        self._trading_allowed = True
        self._account = AccountInfo(
            login=login or 123456,
            trade_mode="demo",
            trade_allowed=self._trading_allowed,
            trade_expert=True,
            balance=10000.0,
            equity=10000.0,
            margin=0.0,
            free_margin=10000.0,
            margin_level=0.0,
            currency="USD",
            server="FakeServer",
            name="Fake Account",
        )
        # Default symbols
        self._symbols["XAUUSD"] = SymbolInfo(
            symbol="XAUUSD",
            base_symbol="XAUUSD",
            suffix="",
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=1.0,
            contract_size=100.0,
            volume_min=0.01,
            volume_max=1000.0,
            volume_step=0.01,
            trade_mode="full",
            visible=True,
            tradable=True,
            market_open=True,
            spread=2.0,
            stops_level=0.0,
            freeze_level=0.0,
            filling_modes=[1, 2],
            margin_mode="retail_hedging",
        )
        self._symbols["XAUUSD.m"] = SymbolInfo(
            symbol="XAUUSD.m",
            base_symbol="XAUUSD",
            suffix=".m",
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value=1.0,
            contract_size=100.0,
            volume_min=0.01,
            volume_max=1000.0,
            volume_step=0.01,
            trade_mode="full",
            visible=True,
            tradable=True,
            market_open=True,
            spread=2.0,
            stops_level=0.0,
            freeze_level=0.0,
            filling_modes=[1, 2],
            margin_mode="retail_hedging",
        )
        self._ticks["XAUUSD"] = Tick(
            symbol="XAUUSD", bid=4050.0, ask=4052.0, last=4051.0, volume=0.0, time=now_unix()
        )
        self.state = AdapterState.ONLINE
        return True

    async def account_info(self) -> AccountInfo:
        if not self._connected:
            raise AdapterError("FakeAdapter not connected")
        if self._account is None:
            raise AdapterError("FakeAdapter not initialized")
        return self._account

    def _map_symbol(self, symbol: str) -> str:
        """Map symbol with suffix handling (XAUUSD -> XAUUSD.m if available)."""
        if symbol in self._symbols:
            return symbol
        # Try appending .m
        for cand in (symbol + ".m", symbol):
            if cand in self._symbols:
                return cand
        return symbol

    async def symbol_info(self, symbol: str) -> SymbolInfo:
        mapped = self._map_symbol(symbol)
        info = self._symbols.get(mapped)
        if info is None:
            raise AdapterError(f"Symbol {symbol} not found")
        return info

    async def tick(self, symbol: str) -> Tick:
        mapped = self._map_symbol(symbol)
        t = self._ticks.get(mapped)
        if t is None:
            raise AdapterError(f"No tick for {symbol}")
        return t

    def _validate_stops(
        self, side: OrderSide, entry: float, sl: Optional[float], tp: Optional[float], info: SymbolInfo
    ) -> Optional[str]:
        if side == OrderSide.BUY:
            if sl is not None and sl >= entry:
                return "SL must be below entry for BUY"
            if tp is not None and tp <= entry:
                return "TP must be above entry for BUY"
            if sl is not None and tp is not None and tp <= sl:
                return "TP must be above SL for BUY"
        else:
            if sl is not None and sl <= entry:
                return "SL must be above entry for SELL"
            if tp is not None and tp >= entry:
                return "TP must be below entry for SELL"
            if sl is not None and tp is not None and tp >= sl:
                return "TP must be below SL for SELL"
        return None

    async def order_check(self, request: OrderRequest) -> Any:
        """Pre-trade check. DRY-RUN: validates but does not send."""
        self._order_check_calls.append(request)
        if not self._connected:
            return type("MarginCheckResult", (), {"allowed": False, "message": "not connected"})()

        if self.failures.order_check_fail or self.failures.disconnect_mid_order:
            return type(
                "MarginCheckResult",
                (),
                {"allowed": False, "required_margin": 0.0, "free_margin": 0.0, "margin_level_after": 0.0, "message": "injected failure"},
            )()

        info = await self.symbol_info(request.symbol)
        if not info.tradable:
            return type(
                "MarginCheckResult", (), {"allowed": False, "message": "symbol not tradable"}
            )()
        if self.failures.market_closed or not info.market_open:
            if request.type == OrderType.MARKET:
                return type(
                    "MarginCheckResult", (), {"allowed": False, "message": "market closed"}
                )()

        # Validate stops geometry
        entry = request.price or (await self.tick(request.symbol)).bid
        err = self._validate_stops(request.side, entry, request.sl, request.tp, info)
        if err:
            return type(
                "MarginCheckResult", (), {"allowed": False, "message": err}
            )()

        # Stops level check
        if request.sl is not None:
            dist = abs(entry - request.sl)
            if dist < info.stops_level * info.point:
                return type(
                    "MarginCheckResult", (), {"allowed": False, "message": "SL too close to entry"}
                )()
        if request.tp is not None:
            dist = abs(entry - request.tp)
            if dist < info.stops_level * info.point:
                return type(
                    "MarginCheckResult", (), {"allowed": False, "message": "TP too close to entry"}
                )()

        # Volume normalization
        vol = request.volume
        if vol < info.volume_min:
            return type(
                "MarginCheckResult", (), {"allowed": False, "message": "volume below minimum"}
            )()
        if vol > info.volume_max:
            return type(
                "MarginCheckResult", (), {"allowed": False, "message": "volume above maximum"}
            )()

        # Random reject
        if random.random() < self.failures.reject_rate:
            return type(
                "MarginCheckResult", (), {"allowed": False, "message": "random reject injected"}
            )()

        return type(
            "MarginCheckResult",
            (),
            {
                "allowed": True,
                "required_margin": vol * 100.0,
                "free_margin": 10000.0,
                "margin_level_after": 1000.0,
                "message": "ok",
            },
        )()

    async def order_send(self, request: OrderRequest) -> OrderResult:
        """Send an order. In DRY-RUN mode, validates via order_check but does not place."""
        self._order_send_calls.append(request)
        if not self._connected:
            raise AdapterError("FakeAdapter not connected")

        # Disconnect mid-order injection
        if self.failures.disconnect_mid_order:
            self._connected = False
            self.state = AdapterState.RECONNECTING
            return OrderResult(
                success=False,
                retcode=10030,
                retcode_ex=0,
                error_message="disconnected mid-order",
                dry_run=request.comment.startswith("DRY-RUN") or False,
            )

        # Run pre-check
        check = await self.order_check(request)
        if not getattr(check, "allowed", False):
            return OrderResult(
                success=False,
                retcode=10018,
                retcode_ex=0,
                ticket=None,
                error_message=getattr(check, "message", "rejected"),
                dry_run=True,
            )

        # Failure injections
        if self.failures.requote:
            return OrderResult(
                success=False,
                retcode=10036,
                retcode_ex=0,
                error_message="requote",
                dry_run=True,
            )
        if self.failures.off_quotes:
            return OrderResult(
                success=False,
                retcode=10026,
                retcode_ex=0,
                error_message="off quotes",
                dry_run=True,
            )
        if self.failures.market_closed:
            return OrderResult(
                success=False,
                retcode=10029,
                retcode_ex=0,
                error_message="market closed",
                dry_run=True,
            )
        if self.failures.invalid_stops:
            return OrderResult(
                success=False,
                retcode=10013,
                retcode_ex=0,
                error_message="invalid stops",
                dry_run=True,
            )
        if self.failures.no_money:
            return OrderResult(
                success=False,
                retcode=10019,
                retcode_ex=0,
                error_message="no money",
                dry_run=True,
            )

        ticket = self._next_ticket
        self._next_ticket += 1

        info = await self.symbol_info(request.symbol)
        tick = await self.tick(request.symbol)
        price = request.price or (tick.bid if request.side == OrderSide.SELL else tick.ask)

        vol = request.volume
        if self.failures.partial_fill:
            vol = vol * 0.5

        result = OrderResult(
            success=True,
            retcode=10009,  # TRADE_RETCODE_PLACED
            retcode_ex=0,
            ticket=ticket,
            order=ticket,
            volume=vol,
            price=price,
            bid=tick.bid,
            ask=tick.ask,
            comment=request.comment,
            request_id=request.signal_id,
            dry_run=True,
        )
        self._orders[ticket] = result
        return result

    async def order_modify(self, ticket: int, sl: Optional[float], tp: Optional[float]) -> OrderResult:
        if ticket in self._orders:
            self._orders[ticket] = OrderResult(
                success=True, retcode=10009, retcode_ex=0, ticket=ticket, dry_run=True
            )
        return OrderResult(success=True, retcode=10009, retcode_ex=0, ticket=ticket, dry_run=True)

    async def order_close(self, ticket: int, volume: Optional[float] = None) -> OrderResult:
        return OrderResult(success=True, retcode=10009, retcode_ex=0, ticket=ticket, dry_run=True)

    async def positions(self) -> list[PositionInfo]:
        return list(self._positions.values())

    async def orders(self) -> list[OrderResult]:
        return list(self._orders.values())

    async def history(self, from_date: int, to_date: int) -> list[dict]:
        return []

    def inject_symbol(self, symbol: str, **kwargs) -> None:
        """Add or override a symbol for testing."""
        info = SymbolInfo(
            symbol=symbol,
            base_symbol=symbol,
            suffix=kwargs.get("suffix", ""),
            digits=kwargs.get("digits", 2),
            point=kwargs.get("point", 0.01),
            tick_size=kwargs.get("tick_size", 0.01),
            tick_value=kwargs.get("tick_value", 1.0),
            contract_size=kwargs.get("contract_size", 100.0),
            volume_min=kwargs.get("volume_min", 0.01),
            volume_max=kwargs.get("volume_max", 1000.0),
            volume_step=kwargs.get("volume_step", 0.01),
            trade_mode="full",
            visible=True,
            tradable=True,
            market_open=kwargs.get("market_open", True),
            spread=kwargs.get("spread", 2.0),
            stops_level=kwargs.get("stops_level", 0.0),
            freeze_level=kwargs.get("freeze_level", 0.0),
            filling_modes=kwargs.get("filling_modes", [1, 2]),
            margin_mode="retail_hedging",
        )
        self._symbols[symbol] = info

    def inject_tick(self, symbol: str, bid: float, ask: float) -> None:
        self._ticks[symbol] = Tick(
            symbol=symbol, bid=bid, ask=ask, last=(bid + ask) / 2, volume=0.0, time=now_unix()
        )

    def set_account(self, balance: float = 10000.0, equity: float = 10000.0, trade_allowed: bool = True, trade_mode: str = "demo") -> None:
        self._account = AccountInfo(
            login=123456,
            trade_mode=trade_mode,
            trade_allowed=trade_allowed,
            trade_expert=True,
            balance=balance,
            equity=equity,
            margin=0.0,
            free_margin=balance,
            margin_level=0.0,
            currency="USD",
            server="FakeServer",
            name="Fake Account",
        )
        self._trading_allowed = trade_allowed
