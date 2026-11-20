"""ExecutionGuard: single authorization gate before any order execution.

Every DEMO/REAL execution path must pass:
  1. mode/account authorization (DEMO account for demo, explicit REAL confirmation),
  2. symbol whitelist (exact match only, never wildcards),
  3. risk limits (LimitManager), when limits are configured.

DRY-RUN bypasses execution authorization because no order is sent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from engine.adapters.execution.base import AccountInfo, OrderSide, PositionInfo, SymbolInfo

MODE_DRY_RUN = "dry_run"
MODE_DEMO = "demo"
MODE_REAL = "real"


@dataclass
class GuardResult:
    allowed: bool
    reason: str = "ok"
    stage: str = "ok"
    details: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return self.allowed


class ExecutionGuard:
    """Centralized DEMO/REAL authorization and risk gate.

    ``allowed_symbols=None`` means the whitelist is not enforced (DRY-RUN use).
    An empty set denies every symbol.
    """

    def __init__(
        self,
        mode: str = MODE_DRY_RUN,
        allowed_symbols: Optional[set[str] | list[str]] = None,
        limits=None,
        real_confirmed: bool = False,
    ):
        self.mode = (mode or MODE_DRY_RUN).lower()
        if allowed_symbols is None:
            self.allowed_symbols: Optional[set[str]] = None
        else:
            self.allowed_symbols = {
                str(s).strip() for s in allowed_symbols if str(s).strip()
            }
        self.limits = limits
        self.real_confirmed = bool(real_confirmed)

    # -- individual checks --

    def mode_allowed(self, account: Optional[AccountInfo]) -> GuardResult:
        if self.mode == MODE_DRY_RUN:
            return GuardResult(True, "dry_run", "mode")
        if account is None:
            return GuardResult(False, "account_unavailable", "mode")
        trade_mode = (account.trade_mode or "").lower()
        if self.mode == MODE_DEMO:
            if trade_mode != "demo":
                return GuardResult(
                    False, "account_not_demo", "mode", {"trade_mode": trade_mode}
                )
            return GuardResult(True, "demo_account_verified", "mode")
        if self.mode == MODE_REAL:
            if not self.real_confirmed:
                return GuardResult(False, "real_not_confirmed", "mode")
            if trade_mode != "real":
                return GuardResult(
                    False, "account_not_real", "mode", {"trade_mode": trade_mode}
                )
            return GuardResult(True, "real_confirmed", "mode")
        return GuardResult(False, "unknown_mode", "mode", {"mode": self.mode})

    def symbol_allowed(
        self, symbol: str, resolved_symbol: Optional[str] = None
    ) -> GuardResult:
        if self.allowed_symbols is None:
            return GuardResult(True, "symbol_whitelist_not_enforced", "symbol")
        if not self.allowed_symbols:
            return GuardResult(False, "symbol_whitelist_empty", "symbol")
        candidates = [symbol]
        if resolved_symbol and resolved_symbol != symbol:
            candidates.append(resolved_symbol)
        for candidate in candidates:
            if candidate in self.allowed_symbols:
                return GuardResult(True, "symbol_allowed", "symbol", {"symbol": candidate})
        return GuardResult(
            False,
            "symbol_not_whitelisted",
            "symbol",
            {"symbol": symbol, "resolved": resolved_symbol},
        )

    def limits_allowed(
        self,
        account: AccountInfo,
        symbol: str,
        side: Optional[OrderSide],
        volume: float,
        price: float,
        sl: Optional[float],
        symbol_info: Optional[SymbolInfo],
        positions: Optional[list[PositionInfo]],
        open_orders: Optional[list] = None,
        tick_value_per_lot: float = 0.0,
    ) -> GuardResult:
        if self.mode == MODE_DRY_RUN or self.limits is None:
            return GuardResult(True, "limits_not_required", "limits")
        if positions is None:
            return GuardResult(False, "limits_state_missing", "limits")
        result = self.limits.evaluate_new_position(
            account=account,
            positions=positions,
            open_orders=open_orders or [],
            symbol=symbol_info.symbol if symbol_info is not None else symbol,
            side=side,
            volume=volume,
            price=price,
            sl=sl,
            symbol_info=symbol_info,
            tick_value_per_lot=tick_value_per_lot,
        )
        if not bool(result):
            return GuardResult(False, f"limit:{result.reason}", "limits", result.details)
        return GuardResult(True, "limits_ok", "limits", result.details)

    # -- combined check --

    def authorize(
        self,
        *,
        account: Optional[AccountInfo],
        symbol: str,
        resolved_symbol: Optional[str] = None,
        positions: Optional[list[PositionInfo]] = None,
        open_orders: Optional[list] = None,
        side: Optional[OrderSide] = None,
        volume: float = 0.0,
        price: float = 0.0,
        sl: Optional[float] = None,
        symbol_info: Optional[SymbolInfo] = None,
        tick_value_per_lot: float = 0.0,
    ) -> GuardResult:
        mode = self.mode_allowed(account)
        if not mode.allowed:
            return mode
        symbol_result = self.symbol_allowed(symbol, resolved_symbol)
        if not symbol_result.allowed:
            return symbol_result
        if account is None:
            return GuardResult(False, "account_unavailable", "mode")
        return self.limits_allowed(
            account=account,
            symbol=symbol,
            side=side,
            volume=volume,
            price=price,
            sl=sl,
            symbol_info=symbol_info,
            positions=positions,
            open_orders=open_orders,
            tick_value_per_lot=tick_value_per_lot,
        )
