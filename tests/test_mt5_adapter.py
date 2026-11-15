"""Phase 2: MT5Adapter tests (DRY-RUN, no order_send, MT5 not installed).

NOT VERIFIED: Live MT5 connection requires MetaTrader5 package + terminal.
These tests verify graceful degradation and DRY-RUN behavior.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from engine.adapters.execution.mt5 import MT5Adapter  # noqa: E402
from engine.adapters.execution.base import OrderRequest, OrderSide, OrderType  # noqa: E402
from engine.core.errors import AdapterError  # noqa: E402


def test_mt5_adapter_not_available():
    a = MT5Adapter()
    assert a.mt5_available is False
    assert a.state.value == "stopped"


@pytest.mark.asyncio
async def test_mt5_adapter_start_without_mt5():
    a = MT5Adapter()
    await a.start()
    assert a.state.value == "error"


@pytest.mark.asyncio
async def test_mt5_adapter_initialize_raises_without_mt5():
    a = MT5Adapter()
    with pytest.raises(AdapterError):
        await a.initialize(login=123456, server="Demo")


@pytest.mark.asyncio
async def test_mt5_adapter_order_send_disabled():
    a = MT5Adapter()
    await a.start()  # goes to error
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
    with pytest.raises(AdapterError):
        await a.order_send(req)


@pytest.mark.asyncio
async def test_mt5_adapter_order_modify_disabled():
    a = MT5Adapter()
    with pytest.raises(AdapterError):
        await a.order_modify(123, 4040.0, 4060.0)


@pytest.mark.asyncio
async def test_mt5_adapter_order_close_disabled():
    a = MT5Adapter()
    with pytest.raises(AdapterError):
        await a.order_close(123)


def test_dry_run_no_order_send():
    """Verify DRY-RUN mode: FakeAdapter order_send returns dry_run=True, never places real orders."""
    import asyncio
    from engine.adapters.execution.fake import FakeAdapter

    async def run():
        a = FakeAdapter()
        await a.initialize(login=123456)
        req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1, sl=4040.0, tp=4060.0, comment="DRY-RUN")
        res = await a.order_send(req)
        assert res.dry_run is True
        assert res.success is True
        # order_check was called (pre-trade validation happens)
        assert len(a._order_check_calls) == 1
        assert len(a._order_send_calls) == 1
    asyncio.run(run())


def test_dry_run_order_check_before_send():
    """DRY-RUN always runs order_check before order_send."""
    import asyncio
    from engine.adapters.execution.fake import FakeAdapter

    async def run():
        a = FakeAdapter()
        await a.initialize()
        req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
        res = await a.order_send(req)
        assert len(a._order_check_calls) >= 1
        assert len(a._order_send_calls) >= 1
    asyncio.run(run())
