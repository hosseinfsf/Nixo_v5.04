"""FakeAdapter unit tests with failure injection."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.adapters.execution.fake import FakeAdapter  # noqa: E402
from engine.adapters.execution.base import OrderType, OrderSide  # noqa: E402


@pytest.mark.asyncio
async def test_fake_adapter_start_stop():
    a = FakeAdapter()
    await a.start()
    assert a.state.value == "online"
    await a.stop()
    assert a.state.value == "stopped"


@pytest.mark.asyncio
async def test_fake_adapter_initialize():
    a = FakeAdapter()
    ok = await a.initialize(login=123456, server="Demo")
    assert ok is True
    info = await a.account_info()
    assert info.login == 123456
    assert info.trade_mode == "demo"


@pytest.mark.asyncio
async def test_fake_adapter_symbol_info():
    a = FakeAdapter()
    await a.initialize()
    info = await a.symbol_info("XAUUSD")
    assert info.symbol == "XAUUSD"
    # suffix mapping
    info2 = await a.symbol_info("XAUUSD.m")
    assert info2.symbol == "XAUUSD.m"


@pytest.mark.asyncio
async def test_fake_adapter_tick():
    a = FakeAdapter()
    await a.initialize()
    tick = await a.tick("XAUUSD")
    assert tick.bid > 0
    assert tick.ask > tick.bid


@pytest.mark.asyncio
async def test_fake_adapter_order_check_ok():
    a = FakeAdapter()
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1, sl=4040.0, tp=4060.0)
    res = await a.order_check(req)
    assert res.allowed is True


@pytest.mark.asyncio
async def test_fake_adapter_order_check_market_closed():
    a = FakeAdapter()
    a.failures.market_closed = True
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
    res = await a.order_check(req)
    assert res.allowed is False


@pytest.mark.asyncio
async def test_fake_adapter_dry_run_order_send_ok():
    a = FakeAdapter()
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1, sl=4040.0, tp=4060.0, comment="DRY-RUN test")
    res = await a.order_send(req)
    assert res.dry_run is True
    assert res.success is True
    assert res.ticket is not None


@pytest.mark.asyncio
async def test_fake_adapter_requote():
    a = FakeAdapter()
    a.failures.requote = True
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
    res = await a.order_send(req)
    assert res.success is False
    assert res.retcode == 10036


@pytest.mark.asyncio
async def test_fake_adapter_off_quotes():
    a = FakeAdapter()
    a.failures.off_quotes = True
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
    res = await a.order_send(req)
    assert res.success is False
    assert res.retcode == 10026


@pytest.mark.asyncio
async def test_fake_adapter_no_money():
    a = FakeAdapter()
    a.failures.no_money = True
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
    res = await a.order_send(req)
    assert res.success is False
    assert res.retcode == 10019


@pytest.mark.asyncio
async def test_fake_adapter_disconnect_mid_order():
    a = FakeAdapter()
    a.failures.disconnect_mid_order = True
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=0.1)
    res = await a.order_send(req)
    assert res.success is False
    assert a.state.value == "reconnecting"


@pytest.mark.asyncio
async def test_fake_adapter_partial_fill():
    a = FakeAdapter()
    a.failures.partial_fill = True
    await a.initialize()
    from engine.adapters.execution.base import OrderRequest
    req = OrderRequest(symbol="XAUUSD", side=OrderSide.BUY, type=OrderType.MARKET, volume=1.0)
    res = await a.order_send(req)
    assert res.success is True
    assert res.volume == 0.5  # half


@pytest.mark.asyncio
async def test_fake_adapter_terminal_restart():
    a = FakeAdapter()
    a.failures.terminal_restart = True
    ok = await a.initialize()
    assert ok is False
    assert a.state.value == "error"
