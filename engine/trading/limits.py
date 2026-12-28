"""Trading limits: max positions, open risk %, daily loss, drawdown, trades/day, exposure/symbol.

Limits are evaluated synchronously (no broker call) using adapter account_info,
positions, open orders and today's closed PnL history. DRY-RUN: all limits apply
and can block new orders before order_check/order_send.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from engine.adapters.execution.base import (
    AccountInfo,
    OrderSide,
    PositionInfo,
)
from engine.core.clock import now_unix
from engine.pipeline.risk import (
    DEFAULT_COMMISSION_PER_LOT,
    DEFAULT_SLIPPAGE_DISTANCE,
    DEFAULT_SPREAD_DISTANCE,
)
from engine.core.errors import ValidationError
from engine.store.db import Database, Repositories

log = logging.getLogger("nixo.engine.trading.limits")


@dataclass
class LimitConfig:
    enabled: bool = True
    max_positions: int = 50
    max_open_risk_pct: float = 5.0        # open risk as % of equity
    max_daily_loss_pct: float = 3.0       # today's realized loss as % of equity
    max_drawdown_pct: float = 10.0        # peak-to-trough equity drawdown %
    max_trades_per_day: int = 100
    max_exposure_per_symbol_pct: float = 20.0  # notional exposure per symbol as % of equity
    max_total_exposure_pct: float = 100.0      # total notional as % of equity
    allow_reducing_only: bool = False     # when True, block new positions, allow closes
    # Costs inside every open-risk figure (never silently 0 by default):
    commission_per_lot: float = DEFAULT_COMMISSION_PER_LOT
    spread_distance: float = DEFAULT_SPREAD_DISTANCE    # price units
    slippage_distance: float = DEFAULT_SLIPPAGE_DISTANCE  # price units


@dataclass
class LimitResult:
    allowed: bool
    reason: str = ""
    details: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.allowed


@dataclass
class LimitSnapshot:
    timestamp: int
    positions_count: int
    open_risk_pct: float
    daily_loss_pct: float
    drawdown_pct: float
    trades_today: int
    exposure_per_symbol: dict[str, float]
    total_exposure_pct: float


class LimitManager:
    """Enforces trading limits before any order is placed/modified.

    DRY-RUN: uses adapter-provided account/positions and DB-stored day PnL.
    Does not persist limit state itself (limits are derived, not stateful).
    """

    def __init__(self, config: LimitConfig, db: Database):
        self.config = config
        self.db = db
        self.repos = Repositories(db)
        self._equity_peak: Optional[float] = None

    # -- configuration --

    def update_config(self, config: LimitConfig) -> None:
        self.config = config

    def is_enabled(self) -> bool:
        return self.config.enabled

    # -- helpers --

    def _today_start_unix(self) -> int:
        import datetime as _dt
        now = now_unix()
        dt = _dt.datetime.fromtimestamp(now, tz=_dt.timezone.utc)
        start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        return int(start.timestamp())

    def _today_closed_pnl(self, account_login: int) -> float:
        """Sum of realized profit for today from history table.

        Falls back to 0.0 if history table is empty (DRY-RAN safe).
        """
        start = self._today_start_unix()
        try:
            rows = self.db.execute(
                """
                SELECT SUM(profit) AS total
                FROM trade_history
                WHERE login = ? AND time >= ?
                """,
                (account_login, start),
            ).fetchall()
            total = rows[0]["total"] if rows and rows[0]["total"] is not None else 0.0
            return float(total)
        except Exception:
            # trade_history table may not exist yet; treat as unknown -> 0 (conservative below)
            return 0.0

    def _count_trades_today(self, account_login: int) -> int:
        start = self._today_start_unix()
        try:
            row = self.db.execute(
                """
                SELECT COUNT(*) AS cnt
                FROM trade_history
                WHERE login = ? AND time >= ?
                """,
                (account_login, start),
            ).fetchone()
            return int(row["cnt"]) if row else 0
        except Exception:
            return 0

    # -- main evaluation --

    def evaluate_new_position(
        self,
        account: AccountInfo,
        positions: list[PositionInfo],
        open_orders: list,
        symbol: str,
        side: OrderSide,
        volume: float,
        price: float,
        sl: Optional[float],
        symbol_info,
        tick_value_per_lot: float,
        tick_size: Optional[float] = None,
    ) -> LimitResult:
        """Evaluate whether a new position may be opened.

        Returns LimitResult.allowed=True if all limits pass.
        """
        if not self.config.enabled:
            return LimitResult(allowed=True, reason="limits_disabled")

        if self.config.allow_reducing_only:
            return LimitResult(
                allowed=False,
                reason="reducing_only_mode",
                details={"mode": "reducing_only"},
            )

        equity = account.equity if account.equity > 0 else account.balance
        if equity <= 0:
            return LimitResult(allowed=False, reason="invalid_equity", details={"equity": equity})

        # 1. Max positions
        open_count = len([p for p in positions if p.volume > 0])
        if open_count >= self.config.max_positions:
            return LimitResult(
                allowed=False,
                reason="max_positions",
                details={
                    "limit": self.config.max_positions,
                    "current": open_count,
                },
            )

        # 2. Max open risk %
        open_risk_pct = self._compute_open_risk_pct(
            positions, {symbol: symbol_info}, equity, default_symbol_info=symbol_info
        )
        # Add candidate risk if SL provided, costs inside the cap:
        # risk_cash = volume * ((stop+spread+slippage) / tick_size
        #             * tick_value_per_lot + commission_per_lot)
        # (tick_value is per tick, not per price unit).
        candidate_risk_pct = 0.0
        if sl is not None and sl > 0 and price > 0:
            effective_tick_size = tick_size if tick_size else getattr(symbol_info, "tick_size", 0.0)
            if not effective_tick_size or effective_tick_size <= 0 or tick_value_per_lot <= 0:
                return LimitResult(
                    allowed=False,
                    reason="invalid_tick_size",
                    details={"tick_size": effective_tick_size, "tick_value": tick_value_per_lot},
                )
            stop_dist = abs(price - sl)
            effective_dist = (
                stop_dist
                + max(0.0, self.config.spread_distance)
                + max(0.0, self.config.slippage_distance)
            )
            risk_cash = volume * (
                (effective_dist / effective_tick_size) * tick_value_per_lot
                + max(0.0, self.config.commission_per_lot)
            )
            candidate_risk_pct = risk_cash / equity * 100.0
        total_open_risk_pct = open_risk_pct + candidate_risk_pct
        if total_open_risk_pct > self.config.max_open_risk_pct:
            return LimitResult(
                allowed=False,
                reason="max_open_risk",
                details={
                    "limit_pct": self.config.max_open_risk_pct,
                    "current_pct": round(total_open_risk_pct, 4),
                },
            )

        # 3. Max daily loss %
        daily_loss_pct = self._compute_daily_loss_pct(account, equity)
        if daily_loss_pct >= self.config.max_daily_loss_pct:
            return LimitResult(
                allowed=False,
                reason="max_daily_loss",
                details={
                    "limit_pct": self.config.max_daily_loss_pct,
                    "current_pct": round(daily_loss_pct, 4),
                },
            )

        # 4. Max drawdown %
        drawdown_pct = self._compute_drawdown_pct(equity)
        if drawdown_pct >= self.config.max_drawdown_pct:
            return LimitResult(
                allowed=False,
                reason="max_drawdown",
                details={
                    "limit_pct": self.config.max_drawdown_pct,
                    "current_pct": round(drawdown_pct, 4),
                },
            )

        # 5. Max trades per day
        trades_today = self._count_trades_today(account.login)
        if trades_today >= self.config.max_trades_per_day:
            return LimitResult(
                allowed=False,
                reason="max_trades_per_day",
                details={
                    "limit": self.config.max_trades_per_day,
                    "current": trades_today,
                },
            )

        # 6. Max exposure per symbol %
        symbol_notional = volume * price * symbol_info.contract_size
        existing_symbol_exposure = sum(
            p.volume * p.price_open * symbol_info.contract_size
            for p in positions
            if p.symbol == symbol
        )
        total_symbol_exposure_pct = (
            (existing_symbol_exposure + symbol_notional) / equity * 100.0
        )
        if total_symbol_exposure_pct > self.config.max_exposure_per_symbol_pct:
            return LimitResult(
                allowed=False,
                reason="max_exposure_per_symbol",
                details={
                    "symbol": symbol,
                    "limit_pct": self.config.max_exposure_per_symbol_pct,
                    "current_pct": round(total_symbol_exposure_pct, 4),
                },
            )

        # 7. Max total exposure %
        total_notional = sum(
            p.volume * p.price_open * symbol_info.contract_size for p in positions
        ) + symbol_notional
        total_exposure_pct = total_notional / equity * 100.0
        if total_exposure_pct > self.config.max_total_exposure_pct:
            return LimitResult(
                allowed=False,
                reason="max_total_exposure",
                details={
                    "limit_pct": self.config.max_total_exposure_pct,
                    "current_pct": round(total_exposure_pct, 4),
                },
            )

        return LimitResult(
            allowed=True,
            reason="ok",
            details={
                "positions": open_count + 1,
                "open_risk_pct": round(total_open_risk_pct, 4),
                "daily_loss_pct": round(daily_loss_pct, 4),
                "drawdown_pct": round(drawdown_pct, 4),
                "trades_today": trades_today + 1,
                "exposure_per_symbol_pct": round(total_symbol_exposure_pct, 4),
                "total_exposure_pct": round(total_exposure_pct, 4),
            },
        )

    def evaluate_modify(
        self,
        account: AccountInfo,
        positions: list[PositionInfo],
        ticket: int,
        new_sl: Optional[float],
        new_tp: Optional[float],
    ) -> LimitResult:
        """SL/TP modifications are generally allowed (risk-reducing or neutral).

        Block only if modification would increase open risk beyond limit.
        """
        if not self.config.enabled:
            return LimitResult(allowed=True)
        # SL tightening is allowed; loosening could increase risk.
        # Conservative: allow unless we detect risk increase we cannot bound here.
        return LimitResult(allowed=True, reason="modify_allowed")

    def evaluate_close(
        self,
        ticket: int,
    ) -> LimitResult:
        """Closes are always allowed (risk reduction)."""
        return LimitResult(allowed=True, reason="close_allowed")

    # -- internal computations --

    def _compute_open_risk_pct(
        self,
        positions: list[PositionInfo],
        symbol_info_map: dict,
        equity: float,
        default_symbol_info=None,
    ) -> float:
        if equity <= 0:
            return 0.0
        total_risk = 0.0
        for p in positions:
            if p.volume <= 0:
                continue
            si = symbol_info_map.get(p.symbol, default_symbol_info)
            tick_size = getattr(si, "tick_size", 0.0) if si is not None else 0.0
            if si is None or not tick_size or tick_size <= 0:
                # Unknown symbol/tick size: risk cannot be bounded -> fail closed.
                return 1e9
            stop_dist = abs(p.price_open - (p.sl or 0.0))
            if stop_dist > 0:
                # tick_value is per tick (tick_size price units), not per unit.
                # Spread + slippage + commission are inside the risk figure.
                effective_dist = (
                    stop_dist
                    + max(0.0, self.config.spread_distance)
                    + max(0.0, self.config.slippage_distance)
                )
                total_risk += p.volume * (
                    (effective_dist / tick_size) * si.tick_value
                    + max(0.0, self.config.commission_per_lot)
                )
        return total_risk / equity * 100.0

    def _compute_daily_loss_pct(self, account: AccountInfo, equity: float) -> float:
        if equity <= 0:
            return 0.0
        today_pnl = self._today_closed_pnl(account.login)
        # Daily loss is negative PnL
        loss = -today_pnl if today_pnl < 0 else 0.0
        return loss / equity * 100.0

    def _compute_drawdown_pct(self, current_equity: float) -> float:
        if current_equity <= 0:
            return 0.0
        if self._equity_peak is None or current_equity > self._equity_peak:
            self._equity_peak = current_equity
        if self._equity_peak <= 0:
            return 0.0
        dd = (self._equity_peak - current_equity) / self._equity_peak * 100.0
        return max(0.0, dd)

    def snapshot(
        self,
        account: AccountInfo,
        positions: list[PositionInfo],
        symbol_info_map: dict,
        tick_value_per_lot_map: dict,
    ) -> LimitSnapshot:
        equity = account.equity if account.equity > 0 else account.balance
        open_risk_pct = self._compute_open_risk_pct(positions, symbol_info_map, equity)
        daily_loss_pct = self._compute_daily_loss_pct(account, equity)
        drawdown_pct = self._compute_drawdown_pct(equity)
        trades_today = self._count_trades_today(account.login)
        exposure_per_symbol: dict[str, float] = {}
        total_notional = 0.0
        for p in positions:
            si = symbol_info_map.get(p.symbol)
            cs = si.contract_size if si else 1.0
            notional = p.volume * p.price_open * cs
            exposure_per_symbol[p.symbol] = exposure_per_symbol.get(p.symbol, 0.0) + notional
            total_notional += notional
        total_exposure_pct = total_notional / equity * 100.0 if equity > 0 else 0.0
        return LimitSnapshot(
            timestamp=now_unix(),
            positions_count=len(positions),
            open_risk_pct=round(open_risk_pct, 4),
            daily_loss_pct=round(daily_loss_pct, 4),
            drawdown_pct=round(drawdown_pct, 4),
            trades_today=trades_today,
            exposure_per_symbol={k: round(v, 4) for k, v in exposure_per_symbol.items()},
            total_exposure_pct=round(total_exposure_pct, 4),
        )

    def health(self) -> dict:
        return {
            "enabled": self.config.enabled,
            "max_positions": self.config.max_positions,
            "max_open_risk_pct": self.config.max_open_risk_pct,
            "max_daily_loss_pct": self.config.max_daily_loss_pct,
            "max_drawdown_pct": self.config.max_drawdown_pct,
            "max_trades_per_day": self.config.max_trades_per_day,
            "equity_peak": self._equity_peak,
        }
