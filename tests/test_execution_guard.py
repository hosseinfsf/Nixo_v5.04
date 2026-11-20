"""ExecutionGuard unit tests (Phase 7).

Uses a small LimitConfig wrapper that replicates LimitManager behavior for isolation.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.adapters.execution.base import AccountInfo, OrderSide, SymbolInfo
from engine.trading.guard import ExecutionGuard, MODE_DRY_RUN, MODE_DEMO, MODE_REAL
from engine.trading.limits import LimitConfig


@pytest.fixture
def mock_limit_manager():
    """Lightweight LimitManager simulation for tests."""
    config = LimitConfig(
        max_positions=50,
        max_open_risk_pct=5.0,
        max_daily_loss_pct=2.0,
        max_drawdown_pct=10.0,
        max_trades_per_day=100,
    )
    # Minimal DB and repos stub to avoid store dependencies
    class MinimalDB:
        def execute(self, *args, **kwargs):
            return []

    class MinimalRepos:
        def __init__(self, db):
            pass

    class MockLimitManager:
        def __init__(self, config):
            self.config = config

        def evaluate_new_position(self, account, positions, open_orders, symbol, side, volume, price, sl, symbol_info, tick_value_per_lot):
            # Simple stub: allow if within max_positions and max_open_risk_pct
            from engine.trading.limits import LimitResult
            if len(positions) >= self.config.max_positions:
                return LimitResult(allowed=False, reason="max_positions")
            # Simplified risk: assume each position risk % equals volume * stop_dist * tick_value / equity * 100
            equity = account.equity if account.equity > 0 else account.balance
            if equity <= 0:
                return LimitResult(allowed=False, reason="invalid_equity")
            stop_dist = abs(price - (sl or 0.0))
            risk_pct = volume * stop_dist * tick_value_per_lot / equity * 100
            if risk_pct > self.config.max_open_risk_pct:
                return LimitResult(allowed=False, reason="max_open_risk")
            return LimitResult(allowed=True, reason="ok")

    return MockLimitManager(config)

# Minimal DB and repos stub
class MinimalDB:
    def execute(self, *args, **kwargs):
        return []

class MinimalRepos:
    def __init__(self, db):
        pass


def test_guard_mode_only():
    guard = ExecutionGuard(mode=MODE_DRY_RUN, allowed_symbols=None, limits=None)
    account = AccountInfo(
        login=123, trade_mode="demo", trade_allowed=True, trade_expert=True,
        balance=10000.0, equity=10000.0, margin=0.0, free_margin=10000.0,
        margin_level=0.0, currency="USD", server="Fake", name="Test",
    )
    result = guard.mode_allowed(account)
    assert result.allowed and result.reason == "dry_run"
    assert result.stage == "mode"

    guard2 = ExecutionGuard(mode=MODE_DEMO, allowed_symbols=None, limits=None)
    result2 = guard2.mode_allowed(account)
    assert result2.allowed and "demo_account_verified" in result2.reason

    guard3 = ExecutionGuard(mode=MODE_REAL, allowed_symbols=None, limits=None, real_confirmed=False)
    result3 = guard3.mode_allowed(account)
    assert not result3.allowed and "real_not_confirmed" in result3.reason


def test_guard_symbol_allowed():
    guard = ExecutionGuard(mode=MODE_DEMO, allowed_symbols=["XAUUSD", "EURUSD"], limits=None)
    result = guard.symbol_allowed("XAUUSD")
    assert result.allowed and "symbol_allowed" in result.reason
    result2 = guard.symbol_allowed("GBPUSD")
    assert not result2.allowed and "symbol_not_whitelisted" in result2.reason
    result3 = guard.symbol_allowed("XAUUSD", resolved_symbol="XAUUSD.m")
    assert result3.allowed

    guard4 = ExecutionGuard(mode=MODE_DEMO, allowed_symbols=[], limits=None)
    result4 = guard4.symbol_allowed("ANY")
    assert not result4.allowed and result4.reason == "symbol_whitelist_empty"

    guard5 = ExecutionGuard(mode=MODE_DEMO, allowed_symbols=None, limits=None)
    result5 = guard5.symbol_allowed("ANY")
    assert result5.allowed and result5.reason == "symbol_whitelist_not_enforced"


def test_guard_limits_allowed(mock_limit_manager):
    guard = ExecutionGuard(mode=MODE_DEMO, allowed_symbols=None, limits=mock_limit_manager)
    account = AccountInfo(
        login=123, trade_mode="demo", trade_allowed=True, trade_expert=True,
        balance=10000.0, equity=10000.0, margin=0.0, free_margin=10000.0,
        margin_level=0.0, currency="USD", server="Fake", name="Test",
    )
    symbol_info = SymbolInfo(
        symbol="XAUUSD", base_symbol="XAUUSD", suffix="", digits=2, point=0.01,
        tick_size=0.01, tick_value=1.0, contract_size=100.0,
        volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        trade_mode="full", visible=True, tradable=True, market_open=True,
        spread=2.0, stops_level=0.0, freeze_level=0.0,
        filling_modes=[1, 2], margin_mode="retail_hedging",
    )
    positions = []
    result = guard.limits_allowed(
        account=account,
        symbol="XAUUSD",
        side=OrderSide.BUY,
        volume=0.1,
        price=4050.0,
        sl=4040.0,
        symbol_info=symbol_info,
        positions=positions,
        open_orders=[],
        tick_value_per_lot=1.0,
    )
    assert result.allowed

    # Simulate breach of max_open_risk_pct via volume (tight limit)
    mock_limit_manager.config.max_open_risk_pct = 0.01
    result2 = guard.limits_allowed(
        account=account,
        symbol="XAUUSD",
        side=OrderSide.BUY,
        volume=0.5,
        price=4050.0,
        sl=4040.0,
        symbol_info=symbol_info,
        positions=[],
        open_orders=[],
        tick_value_per_lot=1.0,
    )
    assert not result2.allowed and "max_open_risk" in result2.reason


def test_guard_authorize_integration(mock_limit_manager):
    guard = ExecutionGuard(mode=MODE_DEMO, allowed_symbols=["XAUUSD"], limits=mock_limit_manager)
    account = AccountInfo(
        login=123, trade_mode="demo", trade_allowed=True, trade_expert=True,
        balance=10000.0, equity=10000.0, margin=0.0, free_margin=10000.0,
        margin_level=0.0, currency="USD", server="Fake", name="Test",
    )
    symbol_info = SymbolInfo(
        symbol="XAUUSD", base_symbol="XAUUSD", suffix="", digits=2, point=0.01,
        tick_size=0.01, tick_value=1.0, contract_size=100.0,
        volume_min=0.01, volume_max=1000.0, volume_step=0.01,
        trade_mode="full", visible=True, tradable=True, market_open=True,
        spread=2.0, stops_level=0.0, freeze_level=0.0,
        filling_modes=[1, 2], margin_mode="retail_hedging",
    )
    positions = []
    result = guard.authorize(
        account=account,
        symbol="XAUUSD",
        resolved_symbol="XAUUSD",
        positions=positions,
        side=OrderSide.BUY,
        volume=0.1,
        price=4050.0,
        sl=4040.0,
        symbol_info=symbol_info,
        tick_value_per_lot=1.0,
    )
    assert result.allowed

    result2 = guard.authorize(
        account=account,
        symbol="EURUSD",
        resolved_symbol="EURUSD",
        positions=positions,
        side=OrderSide.BUY,
        volume=0.1,
        price=1.0,
        sl=0.99,
        symbol_info=symbol_info,
        tick_value_per_lot=1.0,
    )
    assert not result2.allowed and "symbol_not_whitelisted" in result2.reason


def test_guard_real_requires_confirmation():
    guard = ExecutionGuard(mode=MODE_REAL, allowed_symbols=None, limits=None, real_confirmed=True)
    account_real = AccountInfo(
        login=123, trade_mode="real", trade_allowed=True, trade_expert=True,
        balance=10000.0, equity=10000.0, margin=0.0, free_margin=10000.0,
        margin_level=0.0, currency="USD", server="RealServer", name="Real",
    )
    result = guard.mode_allowed(account_real)
    assert result.allowed and "real_confirmed" in result.reason

    guard2 = ExecutionGuard(mode=MODE_REAL, allowed_symbols=None, limits=None, real_confirmed=False)
    result2 = guard2.mode_allowed(account_real)
    assert not result2.allowed and "real_not_confirmed" in result2.reason
