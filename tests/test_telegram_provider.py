"""Telegram provider (Phase 7) unit tests – offline mocks only.

Telethon is never imported during test; a fake client_factory is used to simulate
connections, authentication, and message streams without network or real API.
"""
import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.adapters.sources.telegram.provider import TelethonSourceProvider, DEFAULT_SESSION_PATH


@pytest.fixture
def fake_telethon_client():
    """A mock TelethonClient that simulates connection and messages."""
    client = AsyncMock()
    # Simulate authorized session
    client.is_user_authorized.return_value = True
    # Simulate chats
    client.get_messages = AsyncMock(side_effect=lambda chat, limit, min_id: [])
    client.connect = AsyncMock()
    client.disconnect = AsyncMock()
    return client


def test_telegram_provider_disabled_by_default():
    # Without api_id / api_hash, provider should not start
    provider = TelethonSourceProvider(source_id="telegram")
    assert not provider.configured
    assert not provider.authorized
    # start() should not crash, provider stays OFFLINE
    asyncio.run(provider.start())
    assert provider.state.value == "offline"
    assert not provider.authorized


def test_telegram_provider_configured_and_authorized():
    provider = TelethonSourceProvider(
        source_id="telegram",
        api_id="1234",
        api_hash="abcd",
        session_path=DEFAULT_SESSION_PATH,
        chat_allowlist=[123456, 789],
    )
    assert provider.configured
    assert not provider.authorized
    # Mock client_factory to return a fake client
    fake_client = MagicMock()
    fake_client.is_user_authorized = MagicMock(return_value=True)
    fake_client.connect = MagicMock(return_value=None)
    fake_client.get_messages = MagicMock(return_value=[])
    fake_client.disconnect = MagicMock(return_value=None)

    with patch.object(provider, '_client_factory', return_value=fake_client):
        asyncio.run(provider.start())
    assert provider.authorized
    assert provider.state.value == "online"


def test_telegram_provider_stream_messages():
    # Set up provider with a fake client that yields messages via stream_messages
    fake_client = MagicMock()
    fake_client.is_user_authorized = MagicMock(return_value=True)
    fake_client.connect = MagicMock(return_value=None)
    # Simulate a chat with a fake message
    mock_msg = MagicMock()
    mock_msg.id = 1
    mock_msg.message = "hello"
    mock_msg.date = 1234567890
    fake_client.get_messages = MagicMock(return_value=[mock_msg])
    fake_client.disconnect = MagicMock(return_value=None)

    provider = TelethonSourceProvider(
        source_id="telegram",
        api_id="1234",
        api_hash="abcd",
        session_path=DEFAULT_SESSION_PATH,
        chat_allowlist=[123456],
    )
    with patch.object(provider, '_client_factory', return_value=fake_client):
        asyncio.run(provider.start())
        # Simulate stream_messages with a dummy handler that records calls
        handler_calls = []
        async def dummy_handler(msg):
            handler_calls.append(msg)
            return True
        # Run stream_messages with short loop, then stop
        async def run_stream():
            stream_task = asyncio.create_task(provider.stream_messages(dummy_handler))
            await asyncio.sleep(0.01)
            provider._stop_event.set()
            await stream_task
        asyncio.run(run_stream())
    # Expect at least one message processed
    assert len(handler_calls) >= 1


def test_telegram_provider_test_connection():
    provider = TelethonSourceProvider(
        source_id="telegram",
        api_id="1234",
        api_hash="abcd",
        session_path=DEFAULT_SESSION_PATH,
        chat_allowlist=[123],
    )
    # Not connected yet -> ok false
    result = asyncio.run(provider.test_connection())
    assert result["configured"] is True
    assert result["authorized"] is False
    assert result["ok"] is False

    # Connect simulated
    fake_client = MagicMock()
    fake_client.is_user_authorized = MagicMock(return_value=True)
    fake_client.connect = MagicMock(return_value=None)
    with patch.object(provider, '_client_factory', return_value=fake_client):
        asyncio.run(provider.start())
        result = asyncio.run(provider.test_connection())
    assert result["configured"] is True
    assert result["authorized"] is True
    assert result["ok"] is True


def test_telegram_provider_reconnect_on_failure():
    provider = TelethonSourceProvider(
        source_id="telegram",
        api_id="1234",
        api_hash="abcd",
        session_path=DEFAULT_SESSION_PATH,
        chat_allowlist=[123],
        reconnect_delay=0.01,
        max_reconnect_delay=0.05,
    )
    # Make _connect raise an exception to trigger recover loop
    connect_calls = []
    async def failing_connect():
        connect_calls.append(1)
        raise RuntimeError("simulated disconnect")
    provider._connect = failing_connect
    asyncio.run(provider.start())
    # After start, state should be OFFLINE due to failure in _connect
    assert provider.state.value == "offline"
    # Run recover in isolation
    async def run_recover():
        await provider._recover()
    # Expect that _recover attempts _connect again (mock)
    asyncio.run(run_recover())
    # In test, we patched _connect to fail; state remains OFFLINE
    assert provider.state.value == "offline"