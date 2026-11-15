"""MockTelegramSourceProvider: canned message source for testing (no network).

Phase 3 initial implementation. Uses in-memory fixtures only — no Telethon,
no real Telegram login, no live network polling.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from pathlib import Path
from typing import Any, Callable

from engine.adapters.sources.base import RawMessage, SourceHealth, SourceProvider, SourceError
from engine.core.clock import now_unix
from engine.supervisor.service import ServiceState

log = logging.getLogger("nixo.engine.sources.mock")


class MockTelegramSourceProvider(SourceProvider):
    name = "mock_telegram"

    def __init__(self, source_id: str, fixtures: list[dict[str, Any]], emit_delay: float = 0.01):
        super().__init__()
        self.source_id = source_id
        self._fixtures = list(fixtures)
        self._emit_delay = emit_delay
        self._queue: asyncio.Queue[RawMessage] = asyncio.Queue()
        self._task: Optional[asyncio.Task] = None
        self._stop_event = asyncio.Event()
        self._health = SourceHealth(source_id=source_id)
        self._connected = False
        self._authenticated = False

    async def start(self) -> None:
        self.state = ServiceState.STARTING
        # Simulate connection + authentication
        await asyncio.sleep(0.05)
        self._connected = True
        self._authenticated = True
        self._health.state = ServiceState.ONLINE
        self._health.connected_at = now_unix()
        self._health.authenticated_at = now_unix()
        self._health.last_error = None
        self._stop_event.clear()
        self._task = asyncio.create_task(self._emit_loop())
        self.state = ServiceState.ONLINE
        log.info("Mock source %s started (%d fixtures)", self.source_id, len(self._fixtures))

    async def stop(self) -> None:
        self.state = ServiceState.STOPPED
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._health.state = ServiceState.STOPPED
        self._connected = False
        self._authenticated = False
        log.info("Mock source %s stopped", self.source_id)

    async def health(self) -> ServiceState:
        return self.state

    async def test_connection(self) -> dict[str, Any]:
        return {
            "ok": True,
            "latency_ms": 42,
            "last_error": None,
            "connected": self._connected,
            "authenticated": self._authenticated,
            "source_id": self.source_id,
        }

    async def stream_messages(self, handler: Callable[[RawMessage], Any]) -> None:
        """Emit queued messages to handler until stopped."""
        while not self._stop_event.is_set():
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            if self._stop_event.is_set():
                break
            self._health.messages_received += 1
            self._health.last_message_at = msg.received_at
            try:
                result = await handler(msg)
                if result is True:
                    self._health.messages_accepted += 1
                elif result == "rejected":
                    self._health.messages_rejected += 1
                elif result == "expired":
                    self._health.messages_expired += 1
                elif result == "duplicate":
                    self._health.messages_duplicate += 1
            except Exception:
                log.exception("Handler failed for message %s", msg.external_message_id)
                self._health.messages_rejected += 1

    async def get_source_health(self) -> SourceHealth:
        return self._health

    # -- fixture injection (test API) --

    def load_fixtures(self, fixtures: list[dict[str, Any]]) -> None:
        """Replace fixture list and enqueue them as RawMessages."""
        self._fixtures = list(fixtures)
        self._enqueue_all()

    def load_fixtures_from_file(self, path: Path) -> None:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            fixtures = data.get("fixtures", [])
        else:
            fixtures = data
        self.load_fixtures(fixtures)

    def add_fixture(self, fixture: dict[str, Any]) -> None:
        self._fixtures.append(fixture)
        self._enqueue_one(fixture)

    def _enqueue_all(self) -> None:
        # Clear existing queue
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        for fx in self._fixtures:
            self._enqueue_one(fx)

    def _enqueue_one(self, fixture: dict[str, Any]) -> None:
        msg = RawMessage(
            source_id=self.source_id,
            external_message_id=str(fixture.get("external_message_id", secrets.token_hex(8))),
            text=fixture.get("text", ""),
            received_at=int(fixture.get("received_at", now_unix())),
            edit_date=fixture.get("edit_date"),
            is_forward=bool(fixture.get("is_forward", False)),
            is_reply=bool(fixture.get("is_reply", False)),
            sender_id=fixture.get("sender_id"),
            chat_id=fixture.get("chat_id"),
            has_media=bool(fixture.get("has_media", False)),
            raw_payload=fixture.get("raw_payload", {}),
        )
        self._queue.put_nowait(msg)

    async def _emit_loop(self) -> None:
        """Emit all fixtures once with a small delay, then stop."""
        for fx in self._fixtures:
            if self._stop_event.is_set():
                break
            await asyncio.sleep(self._emit_delay)
            msg = RawMessage(
                source_id=self.source_id,
                external_message_id=str(fx.get("external_message_id", secrets.token_hex(8))),
                text=fx.get("text", ""),
                received_at=int(fx.get("received_at", now_unix())),
                edit_date=fx.get("edit_date"),
                is_forward=bool(fx.get("is_forward", False)),
                is_reply=bool(fx.get("is_reply", False)),
                sender_id=fx.get("sender_id"),
                chat_id=fx.get("chat_id"),
                has_media=bool(fx.get("has_media", False)),
                raw_payload=fx.get("raw_payload", {}),
            )
            await self._queue.put(msg)
        # After fixtures exhausted, keep stream_messages alive waiting (until stop)

    def set_connection_failure(self, fail: bool) -> None:
        """For tests: make test_connection fail."""
        self._connect_fail = fail
