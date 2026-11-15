"""MT5Adapter: MetaTrader 5 execution via the official MetaTrader5 Python package.

DRY-RUN by default: order_check only, NO order_send. Live order_send is
disabled until the Phase 2 gate is approved.

NOT VERIFIED: MetaTrader5 package is not installed in this environment and no
live MT5 terminal is available. The adapter degrades gracefully when MT5 is
missing. Actual MT5 connection requires terminal installed and logged in.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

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
from engine.core.clock import now_unix
from engine.core.errors import AdapterError

log = logging.getLogger("nixo.engine.adapters.mt5")

_MT5_AVAILABLE = False
try:  # pragma: no cover - requires MetaTrader5 installed + terminal
    import MetaTrader5 as mt5  # type: ignore
    _MT5_AVAILABLE = True
except Exception:
    mt5 = None  # type: ignore


class MT5Adapter(ExecutionAdapter):
    name = "mt5"

    def __init__(self) -> None:
        super().__init__()
        self.state = AdapterState.STOPPED
        self._terminal_path: Optional[str] = None
        self._login: Optional[int] = None
        self._server: Optional[str] = None
        self._password: Optional[str] = None
        self._initialized = False
        self._mt5 = mt5
        self._last_tick_time: dict[str, float] = {}

    @property
    def mt5_available(self) -> bool:
        return _MT5_AVAILABLE

    async def start(self) -> None:
        self.state = AdapterState.STARTING
        if not _MT5_AVAILABLE:
            self.state = AdapterState.ERROR
            log.error("MetaTrader5 package not installed; MT5Adapter cannot start")
            return
        self.state = AdapterState.ONLINE
        self._initialized = True

    async def stop(self) -> None:
        self.state = AdapterState.STOPPED
        self._initialized = False
        if _MT5_AVAILABLE and self._mt5:
            try:
                self._mt5.shutdown()
            except Exception:
                pass

    async def health(self) -> AdapterState:
        return self.state

    async def initialize(
        self,
        terminal_path: Optional[str] = None,
        login: Optional[int] = None,
        server: Optional[str] = None,
        password: Optional[str] = None,
    ) -> bool:
        if not _MT5_AVAILABLE:
            raise AdapterError("MetaTrader5 package not installed; cannot initialize MT5Adapter")
        self._terminal_path = terminal_path
        self._login = login
        self._server = server
        self._password = password
        try:
            if terminal_path:
                ok = self._mt5.initialize(path=terminal_path, login=login, server=server, password=password)
            else:
                ok = self._mt5.initialize(login=login, server=server, password=password)
            if not ok:
                self.state = AdapterState.ERROR
                log.error("MT5 initialize failed: %s", self._mt5.last_error())
                return False
            self._initialized = True
            self.state = AdapterState.ONLINE
            log.info("MT5 initialized: login=%s server=%s", login, server)
            return True
        except Exception as exc:
            self.state = AdapterState.ERROR
            log.exception("MT5 initialize error: %s", exc)
            return False

    def _ensure_initialized(self) -> None:
        if not self._initialized or not _MT5_AVAILABLE:
            raise AdapterError("MT5Adapter not initialized (MetaTrader5 unavailable or not connected)")

    async def account_info(self) -> AccountInfo:
        self._ensure_initialized()
        info = self._mt5.account_info()
        if info is None:
            raise AdapterError("MT5 account_info returned None")
        return AccountInfo(
            login=int(info.login),
            trade_mode="demo" if info.trade_mode == self._mt5.ACCOUNT_TRADE_MODE_DEMO else "real",
            trade_allowed=bool(info.trade_allowed),
            trade_expert=bool(info.trade_expert),
            balance=float(info.balance),
            equity=float(info.equity),
            margin=float(info.margin),
            free_margin=float(info.margin_free),
            margin_level=float(info.margin_level) if info.margin_level else 0.0,
            currency=str(info.currency),
            server=str(info.server),
            name=str(info.name),
        )

    def _map_symbol(self, symbol: str) -> str:
        """Map symbol with broker suffix handling (XAUUSD -> XAUUSD.m)."""
        if not _MT5_AVAILABLE:
            return symbol
        # Try exact match first
        if self._mt5.symbol_info(symbol) is not None:
            return symbol
        # Try appending common suffixes
        for suffix in (".m", ".ecn", ".pro"):
            cand = symbol + suffix
            if self._mt5.symbol_info(cand) is not None:
                return cand
        return symbol

    async def symbol_info(self, symbol: str) -> SymbolInfo:
        self._ensure_initialized()
        mapped = self._map_symbol(symbol)
        info = self._mt5.symbol_info(mapped)
        if info is None:
            raise AdapterError(f"Symbol {symbol} not found in MT5")
        if not self._mt5.symbol_select(mapped, True):
            log.warning("symbol_select(%s) returned False", mapped)
        return SymbolInfo(
            symbol=mapped,
            base_symbol=symbol,
            suffix=mapped[len(symbol):],
            digits=int(info.digits),
            point=float(info.point),
            tick_size=float(info.trade_tick_size),
            tick_value=float(info.trade_tick_value),
            contract_size=float(info.trade_contract_size),
            volume_min=float(info.volume_min),
            volume_max=float(info.volume_max),
            volume_step=float(info.volume_step),
            trade_mode="full",
            visible=bool(info.visible),
            tradable=bool(info.visible),
            market_open=True,  # MT5 doesn't directly expose; assume if tradable
            spread=float(info.spread),
            stops_level=float(info.stops_level),
            freeze_level=float(info.freeze_level),
            filling_modes=list(getattr(info, "filling_mode", []) or []),
            margin_mode="retail_hedging",
        )

    async def tick(self, symbol: str) -> Tick:
        self._ensure_initialized()
        mapped = self._map_symbol(symbol)
        tick = self._mt5.symbol_info_tick(mapped)
        if tick is None:
            raise AdapterError(f"No tick for {symbol}")
        return Tick(
            symbol=mapped,
            bid=float(tick.bid),
            ask=float(tick.ask),
            last=float(tick.last),
            volume=float(tick.volume),
            time=int(tick.time),
        )

    def _normalize_volume(self, volume: float, info: SymbolInfo) -> float:
        step = info.volume_step
        if step > 0:
            volume = (int(volume / step)) * step
        if info.volume_max > 0:
            volume = min(volume, info.volume_max)
        if volume <= 0 or (info.volume_min > 0 and volume < info.volume_min - 1e-9):
            raise AdapterError(f"Volume {volume} outside broker limits [{info.volume_min}, {info.volume_max}]")
        return round(volume, 8)

    async def order_check(self, request: OrderRequest):
        """Pre-trade check: validates without sending. Returns MarginCheckResult-like object."""
        self._ensure_initialized()
        info = await self.symbol_info(request.symbol)
        volume = self._normalize_volume(request.volume, info)

        # Symbol tradable
        if not info.tradable:
            return _MarginResult(False, 0.0, 0.0, 0.0, "symbol not tradable")

        # Market open (market orders)
        if request.type == OrderType.MARKET and not info.market_open:
            return _MarginResult(False, 0.0, 0.0, 0.0, "market closed")

        # Spread filter
        if info.spread > 0 and request.type == OrderType.MARKET:
            tick = await self.tick(request.symbol)
            if (tick.ask - tick.bid) > info.spread * info.point * 10:
                return _MarginResult(False, 0.0, 0.0, 0.0, "spread too wide")

        # Entry price
        entry = request.price
        if entry is None or entry <= 0:
            tick = await self.tick(request.symbol)
            entry = tick.bid if request.side == OrderSide.SELL else tick.ask

        # Stop geometry
        from engine.pipeline.validate import validate_geometry
        from engine.pipeline.base import ParsedSignal
        geo = validate_geometry(
            ParsedSignal(side=request.side.value, entry=entry, sl=request.sl or 0.0, tp1=request.tp or 0.0),
            request.side.value,
        )
        if not geo.valid:
            return _MarginResult(False, 0.0, 0.0, 0.0, geo.reason)

        # Stops level check
        if request.sl is not None:
            dist = abs(entry - request.sl)
            if dist < info.stops_level * info.point:
                return _MarginResult(False, 0.0, 0.0, 0.0, "SL too close to entry (stops level)")
        if request.tp is not None:
            dist = abs(entry - request.tp)
            if dist < info.stops_level * info.point:
                return _MarginResult(False, 0.0, 0.0, 0.0, "TP too close to entry (stops level)")

        # Freeze level
        if request.sl is not None:
            dist = abs(entry - request.sl)
            if dist < info.freeze_level * info.point:
                return _MarginResult(False, 0.0, 0.0, 0.0, "SL within freeze level")

        # Margin check via MT5 order_check
        if _MT5_AVAILABLE:
            mt5_request = {
                "action": self._mt5.TRADE_ACTION_DEAL,
                "symbol": info.symbol,
                "volume": volume,
                "type": self._mt5.ORDER_TYPE_BUY if request.side == OrderSide.BUY else self._mt5.ORDER_TYPE_SELL,
                "price": entry,
                "sl": request.sl or 0.0,
                "tp": request.tp or 0.0,
                "deviation": request.deviation,
                "magic": request.magic,
                "comment": request.comment,
                "type_time": self._mt5.ORDER_TIME_GTC,
                "type_filling": request.type_filling or self._mt5.ORDER_FILLING_FOK,
            }
            result = self._mt5.order_check(mt5_request)
            if result is None:
                return _MarginResult(False, 0.0, 0.0, 0.0, "MT5 order_check returned None")
            retcode = int(result.retcode)
            if retcode != self._mt5.TRADE_RETCODE_DONE:
                return _MarginResult(False, 0.0, 0.0, 0.0, f"MT5 order_check retcode={retcode}")

        # Approximate margin
        required_margin = volume * 100.0  # placeholder; real calc via MT5
        account = await self.account_info()
        free_margin = account.free_margin
        allowed = required_margin <= free_margin

        return _MarginResult(
            allowed,
            required_margin,
            free_margin,
            (account.equity / required_margin * 100) if required_margin > 0 else 0.0,
            "ok" if allowed else "insufficient margin",
        )

    async def order_send(self, request: OrderRequest) -> OrderResult:
        """DRY-RUN: order_send is disabled. Raises AdapterError if called outside DRY-RUN."""
        raise AdapterError(
            "MT5Adapter.order_send is disabled in DRY-RUN. No orders are sent."
        )

    async def order_modify(self, ticket: int, sl: Optional[float], tp: Optional[float]) -> OrderResult:
        raise AdapterError("order_modify not available in DRY-RUN")

    async def order_close(self, ticket: int, volume: Optional[float] = None) -> OrderResult:
        raise AdapterError("order_close not available in DRY-RUN")

    async def positions(self) -> list[PositionInfo]:
        self._ensure_initialized()
        positions = self._mt5.positions_get() if _MT5_AVAILABLE else None
        if positions is None:
            return []
        result = []
        for p in positions:
            result.append(PositionInfo(
                ticket=int(p.ticket),
                symbol=str(p.symbol),
                type=OrderSide.BUY if p.type == self._mt5.ORDER_TYPE_BUY else OrderSide.SELL,
                volume=float(p.volume),
                price_open=float(p.price_open),
                sl=float(p.sl),
                tp=float(p.tp),
                price_current=float(p.price_current),
                profit=float(p.profit),
                swap=float(p.swap),
                comment=str(p.comment),
                magic=int(p.magic),
                time=int(p.time),
            ))
        return result

    async def orders(self) -> list[OrderResult]:
        self._ensure_initialized()
        pending = self._mt5.orders_get() if _MT5_AVAILABLE else None
        if pending is None:
            return []
        return [OrderResult(success=True, retcode=10009, retcode_ex=0, ticket=int(p.ticket), order=int(p.ticket), dry_run=True) for p in pending]

    async def history(self, from_date: int, to_date: int) -> list[dict]:
        self._ensure_initialized()
        return []


class _MarginResult:
    """Lightweight margin check result (stand-in for dataclass)."""

    def __init__(self, allowed, required_margin, free_margin, margin_level_after, message):
        self.allowed = allowed
        self.required_margin = required_margin
        self.free_margin = free_margin
        self.margin_level_after = margin_level_after
        self.message = message
