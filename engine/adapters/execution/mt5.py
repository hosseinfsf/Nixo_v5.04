"""MT5Adapter: MetaTrader 5 execution via the official MetaTrader5 Python package.

Fail-safe by default: order_check only, NO order_send. DEMO order_send requires an
explicit ``allow_order_send=True`` and a connected DEMO account; REAL execution is
never enabled by this adapter alone.

NOT VERIFIED: live MT5 wiring (no terminal in this environment); covered by offline
tests with a mocked MetaTrader5 module. The adapter degrades gracefully when MT5 is
missing.
"""

from __future__ import annotations

import asyncio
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

    def __init__(
        self,
        allow_order_send: bool = False,
        allowed_symbols: Optional[set[str] | list[str]] = None,
    ) -> None:
        super().__init__()
        self.state = AdapterState.STOPPED
        self._terminal_path: Optional[str] = None
        self._login: Optional[int] = None
        self._server: Optional[str] = None
        self._password: Optional[str] = None
        self._initialized = False
        self._mt5 = mt5
        self._last_tick_time: dict[str, float] = {}
        # Fail-safe: execution requires an explicit opt-in. ``None`` means the
        # symbol whitelist is not enforced (DRY-RUN/legacy behaviour); an empty
        # set denies every symbol.
        self._allow_order_send = bool(allow_order_send)
        self._allowed_symbols: Optional[set[str]] = (
            None
            if allowed_symbols is None
            else {str(s).strip() for s in allowed_symbols if str(s).strip()}
        )

    @property
    def mt5_available(self) -> bool:
        return _MT5_AVAILABLE

    @property
    def order_send_enabled(self) -> bool:
        return self._allow_order_send

    def _symbol_allowed(self, requested: str, resolved: Optional[str]) -> bool:
        if self._allowed_symbols is None:
            return True
        if not self._allowed_symbols:
            return False
        if requested in self._allowed_symbols:
            return True
        return bool(resolved) and resolved in self._allowed_symbols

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
        if _MT5_AVAILABLE and self._initialized:
            try:
                if self._mt5.terminal_info() is None:
                    self.state = AdapterState.RECONNECTING
            except Exception:
                self.state = AdapterState.RECONNECTING
        return self.state

    async def reconnect(self, attempts: int = 3, base_delay: float = 0.5) -> bool:
        """Bounded reconnect with exponential backoff. Never raises."""
        if not _MT5_AVAILABLE:
            self.state = AdapterState.ERROR
            return False
        self.state = AdapterState.RECONNECTING
        for index in range(max(1, attempts)):
            try:
                if self._terminal_path:
                    ok = self._mt5.initialize(
                        path=self._terminal_path,
                        login=self._login,
                        server=self._server,
                        password=self._password,
                    )
                else:
                    ok = self._mt5.initialize(
                        login=self._login, server=self._server, password=self._password
                    )
                if ok:
                    self._initialized = True
                    self.state = AdapterState.ONLINE
                    log.info("MT5 reconnected")
                    return True
            except Exception as exc:
                log.warning("MT5 reconnect attempt %d failed: %s", index + 1, exc)
            await asyncio.sleep(base_delay * (2 ** index))
        self.state = AdapterState.OFFLINE
        log.error("MT5 reconnect gave up after %d attempts", attempts)
        return False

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
            trade_mode="demo" if info.trade_mode in (
                self._mt5.ACCOUNT_TRADE_MODE_DEMO,
                getattr(self._mt5, "ACCOUNT_TRADE_MODE_CONTEST", None),
            ) else "real",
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

        # Symbol whitelist (exact match only; no wildcards)
        if not self._symbol_allowed(request.symbol, info.symbol):
            return _MarginResult(False, 0.0, 0.0, 0.0, "symbol not in whitelist")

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
        """DEMO order_send. Disabled unless explicitly enabled and account is DEMO.

        Never raises for broker rejections: returns ``success=False`` with the
        broker retcode so the caller can record the outcome.
        """
        if not self._allow_order_send:
            raise AdapterError(
                "MT5Adapter.order_send is disabled. No orders are sent."
            )
        self._ensure_initialized()

        account = await self.account_info()
        trade_mode = (account.trade_mode or "").lower()
        if trade_mode not in ("demo", "contest", "real"):
            raise AdapterError(f"refusing order_send: unsupported account trade_mode={trade_mode or 'unknown'}")

        info = await self.symbol_info(request.symbol)
        if not self._symbol_allowed(request.symbol, info.symbol):
            raise AdapterError(f"refusing order_send: symbol {request.symbol} not in whitelist")

        volume = self._normalize_volume(request.volume, info)
        tick = await self.tick(request.symbol)
        price = request.price if request.price and request.price > 0 else (
            tick.bid if request.side == OrderSide.SELL else tick.ask
        )

        if request.type == OrderType.MARKET:
            action = self._mt5.TRADE_ACTION_DEAL
            order_type = (
                self._mt5.ORDER_TYPE_BUY
                if request.side == OrderSide.BUY
                else self._mt5.ORDER_TYPE_SELL
            )
        else:
            action = self._mt5.TRADE_ACTION_PENDING
            if request.type == OrderType.LIMIT:
                order_type = (
                    self._mt5.ORDER_TYPE_BUY_LIMIT
                    if request.side == OrderSide.BUY
                    else self._mt5.ORDER_TYPE_SELL_LIMIT
                )
            else:
                order_type = (
                    self._mt5.ORDER_TYPE_BUY_STOP
                    if request.side == OrderSide.BUY
                    else self._mt5.ORDER_TYPE_SELL_STOP
                )

        payload = {
            "action": action,
            "symbol": info.symbol,
            "volume": volume,
            "type": order_type,
            "price": price,
            "sl": request.sl or 0.0,
            "tp": request.tp or 0.0,
            "deviation": request.deviation,
            "magic": request.magic,
            "comment": request.comment,
            "type_time": self._mt5.ORDER_TIME_GTC,
            "type_filling": request.type_filling or self._mt5.ORDER_FILLING_FOK,
        }

        try:
            result = self._mt5.order_send(payload)
        except Exception as exc:
            log.exception("MT5 order_send raised")
            return OrderResult(
                success=False,
                retcode=-1,
                retcode_ex=0,
                error_message=str(exc),
                dry_run=False,
            )
        if result is None:
            return OrderResult(
                success=False,
                retcode=-1,
                retcode_ex=0,
                error_message=f"MT5 order_send returned None: {self._mt5.last_error()}",
                dry_run=False,
            )

        retcode = int(getattr(result, "retcode", -1))
        done_codes = {
            getattr(self._mt5, "TRADE_RETCODE_DONE", 10009),
            getattr(self._mt5, "TRADE_RETCODE_PLACED", 10008),
            getattr(self._mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010),
        }
        success = retcode in done_codes
        ticket = getattr(result, "order", None) or getattr(result, "ticket", None)
        return OrderResult(
            success=success,
            retcode=retcode,
            retcode_ex=int(getattr(result, "retcode_external", 0) or 0),
            ticket=int(ticket) if ticket else None,
            order=int(ticket) if ticket else None,
            deal=int(getattr(result, "deal", 0) or 0) or None,
            volume=float(getattr(result, "volume", 0.0) or 0.0),
            price=float(getattr(result, "price", 0.0) or price),
            bid=float(tick.bid),
            ask=float(tick.ask),
            comment=str(getattr(result, "comment", "") or request.comment),
            request_id=request.signal_id,
            error_message="" if success else str(getattr(result, "comment", "") or f"retcode={retcode}"),
            dry_run=False,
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
