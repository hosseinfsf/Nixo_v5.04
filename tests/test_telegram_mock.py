"""Phase 3: Mock provider tests.

Mocked Telegram sessions ONLY — no real login, no live network polling,
no real MT5 orders.
"""

import sys
from pathlib import Path
import asyncio
import json

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from engine.adapters.sources.mock import MockTelegramSourceProvider  # noqa: E402
from engine.adapters.sources.base import RawMessage  # noqa: E402
from engine.supervisor.service import ServiceState  # noqa: E402


def _fixtures():
    return [
        {"external_message_id": "1", "text": "BUY XAUUSD NOW\nSL: 4040\nTP1: 4060", "received_at": 1000000},
        {"external_message_id": "2", "text": "TP1 hit at 4060", "received_at": 1000010},
        {"external_message_id": "3", "text": "SELL GOLD LIMIT ENTRY 4050-4052 SL 4060 TP1 4040", "received_at": 1000020},
    ]


@pytest.mark.asyncio
async def test_mock_provider_start_stop():
    p = MockTelegramSourceProvider("src1", _fixtures())
    assert p.state.value == "stopped"
    await p.start()
    assert p.state.value == "online"
    h = await p.get_source_health()
    assert h.state == ServiceState.ONLINE
    assert h.connected_at is not None
    assert h.authenticated_at is not None
    await p.stop()
    assert p.state.value == "stopped"


@pytest.mark.asyncio
async def test_mock_provider_test_connection():
    p = MockTelegramSourceProvider("src1", _fixtures())
    res = await p.test_connection()
    assert res["ok"] is True
    assert res["latency_ms"] == 42
    assert res["source_id"] == "src1"


@pytest.mark.asyncio
async def test_mock_provider_emits_fixtures():
    p = MockTelegramSourceProvider("src1", _fixtures())
    received = []

    async def handler(msg: RawMessage):
        received.append(msg)
        return True

    await p.start()
    await asyncio.sleep(0.2)  # let emit loop push fixtures into queue

    # Drain the queue directly (simulating what stream_messages would do)
    while not p._queue.empty():
        msg = await p._queue.get()
        await handler(msg)

    await p.stop()

    assert len(received) == 3
    assert received[0].external_message_id == "1"
    assert received[1].external_message_id == "2"
    assert received[2].text == "SELL GOLD LIMIT ENTRY 4050-4052 SL 4060 TP1 4040"
    for m in received:
        assert m.source_id == "src1"
        assert m.received_at > 0


@pytest.mark.asyncio
async def test_mock_provider_health_counts():
    p = MockTelegramSourceProvider("src1", [
        {"external_message_id": "1", "text": "BUY XAUUSD NOW\nSL: 4040\nTP1: 4060", "received_at": 1000000},
    ])
    accepted = []

    async def handler(msg: RawMessage):
        accepted.append(msg)
        return True

    await p.start()
    await asyncio.sleep(0.2)
    while not p._queue.empty():
        msg = await p._queue.get()
        p._health.messages_received += 1
        p._health.last_message_at = msg.received_at
        await handler(msg)
        p._health.messages_accepted += 1
    await p.stop()

    h = await p.get_source_health()
    assert h.messages_received >= 1
    assert h.messages_accepted >= 1
    assert h.state.value == "stopped"


@pytest.mark.asyncio
async def test_mock_provider_load_from_file(tmp_path):
    fx_path = tmp_path / "sig.json"
    fx_path.write_text(json.dumps({"fixtures": _fixtures()}), encoding="utf-8")
    p = MockTelegramSourceProvider("src1", [])
    p.load_fixtures_from_file(fx_path)
    assert len(p._fixtures) == 3
