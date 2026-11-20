"""TelethonSourceProvider: real Telegram reader behind the SourceProvider interface.

Safety rules (Phase 7):
  - Telethon is imported lazily; the module imports without Telethon installed.
  - Integration stays disabled unless api_id, api_hash and a non-empty chat
    allowlist are configured. No credentials are invented and no secrets are
    logged or returned.
  - The provider degrades to OFFLINE on any failure and reconnects with capped
    exponential backoff; it never crashes the engine.
  - ``client_factory`` allows fully offline tests with a fake client.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any, Callable, Optional

from engine.adapters.sources.base import RawMessage, SourceHealth, SourceProvider, SourceError
from engine.core.clock import now_unix
from engine.supervisor.service import ServiceState

log = logging.getLogger("nixo.engine.sources.telegram")

DEFAULT_SESSION_PATH = "data/telegram/nixo.session"


def _default_client_factory(session_path: str, api_id: int, api_hash: str):
    try:
        from telethon import TelegramClient  # type: ignore
    except Exception as exc:  # pragma: no cover - depends on optional install
        raise SourceError(f"Telethon is not installed: {exc}") from exc
    return TelegramClient(session_path, api_id, api_hash)


class TelethonSourceProvider(SourceProvider):
    name = "telethon"

    def __init__(
        self,
        source_id: str = "telegram",
        api_id: Optional[str | int] = None,
        api_hash: Optional[str] = None,
        session_path: str = DEFAULT_SESSION_PATH,
        chat_allowlist: Optional[list[int | str]] = None,
        client_factory: Optional[Callable[[str, int, str], Any]] = None,
        poll_interval: float = 1.0,
        reconnect_delay: float = 0.5,
        max_reconnect_delay: float = 30.0,
        fetch_limit: int = 20,
    ):
        super().__init__()
        self.source_id = source_id
        self._api_id = api_id
        self._api_hash = api_hash
        self._session_path = str(session_path)
        self._chat_allowlist = list(chat_allowlist or [])
        self._client_factory = client_factory or _default_client_factory
        self._poll_interval = float(poll_interval)
        self._reconnect_delay = float(reconnect_delay)
        self._max_reconnect_delay = float(max_reconnect_delay)
        self._fetch_limit = int(fetch_limit)

        self._client: Any | None = None
        self._authorized = False
        self._last_error: Optional[str] = None
        self._reconnect_attempts = 0
        self._stop_event = asyncio.Event()
        self._health = SourceHealth(source_id=source_id)

    # -- configuration --

    @property
    def configured(self) -> bool:
        return bool(self._api_id and self._api_hash and self._chat_allowlist)

    @property
    def authorized(self) -> bool:
        return self._authorized

    def update_credentials(
        self,
        api_id: Optional[str | int],
        api_hash: Optional[str],
        chat_allowlist: Optional[list[int | str]] = None,
    ) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        if chat_allowlist is not None:
            self._chat_allowlist = list(chat_allowlist)

    # -- lifecycle --

    async def start(self) -> None:
        self.state = ServiceState.STARTING
        self._stop_event.clear()
        if not self.configured:
            self._last_error = "Telegram not configured (api_id, api_hash, chat allowlist required)"
            self.state = ServiceState.OFFLINE
            self._health.state = ServiceState.OFFLINE
            self._health.last_error = self._last_error
            log.warning("Telegram provider not started: %s", self._last_error)
            return
        try:
            await self._connect()
        except Exception as exc:
            self._last_error = str(exc)
            self.state = ServiceState.OFFLINE
            self._health.state = ServiceState.OFFLINE
            self._health.last_error = self._last_error
            log.error("Telegram connect failed: %s", exc)

    async def stop(self) -> None:
        self.state = ServiceState.STOPPED
        self._stop_event.set()
        client = self._client
        self._client = None
        self._authorized = False
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                log.exception("Telegram disconnect failed")
        self._health.state = ServiceState.STOPPED

    async def health(self) -> ServiceState:
        return self.state

    async def _connect(self) -> None:
        if not self.configured:
            raise SourceError("Telegram not configured")
        parent = Path(self._session_path).parent
        parent.mkdir(parents=True, exist_ok=True)
        client = self._client_factory(self._session_path, int(self._api_id), str(self._api_hash))
        await _maybe_await(client.connect())
        authorized = True
        if hasattr(client, "is_user_authorized"):
            authorized = bool(await _maybe_await(client.is_user_authorized()))
        if not authorized:
            try:
                await client.disconnect()
            except Exception:
                pass
            raise SourceError("Telegram session is not authorized")
        self._client = client
        self._authorized = True
        self._last_error = None
        self._reconnect_attempts = 0
        self.state = ServiceState.ONLINE
        self._health.state = ServiceState.ONLINE
        self._health.last_error = None
        self._health.connected_at = now_unix()
        self._health.authenticated_at = now_unix()
        log.info("Telegram provider connected (%d allowlisted chats)", len(self._chat_allowlist))

    # -- streaming --

    async def stream_messages(self, handler: Callable[[RawMessage], Any]) -> None:
        if self._client is None:
            return
        last_ids: dict[Any, int] = {}
        while not self._stop_event.is_set():
            try:
                for chat in list(self._chat_allowlist):
                    messages = await _maybe_await(
                        self._client.get_messages(
                            chat, limit=self._fetch_limit, min_id=last_ids.get(chat, 0)
                        )
                    )
                    for message in reversed(list(messages or [])):
                        if self._stop_event.is_set():
                            break
                        message_id = int(getattr(message, "id", 0) or 0)
                        if message_id <= last_ids.get(chat, 0):
                            continue
                        last_ids[chat] = message_id
                        raw = self._to_raw_message(message, chat)
                        self._health.messages_received += 1
                        self._health.last_message_at = raw.received_at
                        try:
                            result = await handler(raw)
                            self._count_result(result)
                        except Exception:
                            self._health.messages_rejected += 1
                            log.exception("Handler failed for Telegram message %s", message_id)
                self._reconnect_attempts = 0
                await asyncio.sleep(self._poll_interval)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._last_error = str(exc)
                self._health.last_error = self._last_error
                log.error("Telegram stream error: %s", exc)
                await self._recover()

    async def _recover(self) -> None:
        self.state = ServiceState.RECONNECTING
        self._health.state = ServiceState.RECONNECTING
        delay = min(self._max_reconnect_delay, self._reconnect_delay * (2 ** self._reconnect_attempts))
        self._reconnect_attempts += 1
        await asyncio.sleep(delay)
        if self._stop_event.is_set():
            return
        try:
            client = self._client
            self._client = None
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            await self._connect()
        except Exception as exc:
            self._last_error = str(exc)
            self.state = ServiceState.OFFLINE
            self._health.state = ServiceState.OFFLINE
            log.error("Telegram reconnect failed: %s", exc)

    def _count_result(self, result: Any) -> None:
        if result is True:
            self._health.messages_accepted += 1
        elif result == "rejected":
            self._health.messages_rejected += 1
        elif result == "expired":
            self._health.messages_expired += 1
        elif result == "duplicate":
            self._health.messages_duplicate += 1

    def _to_raw_message(self, message: Any, chat: Any) -> RawMessage:
        text = getattr(message, "message", None)
        if text is None:
            text = getattr(message, "text", "") or ""
        date = getattr(message, "date", None)
        received_at = _as_unix(date)
        edit_date_value = getattr(message, "edit_date", None)
        sender_id = getattr(message, "sender_id", None)
        chat_id = getattr(message, "chat_id", None)
        if chat_id is None and isinstance(chat, int):
            chat_id = chat
        has_media = bool(
            getattr(message, "media", None) or getattr(message, "photo", None)
        )
        return RawMessage(
            source_id=self.source_id,
            external_message_id=str(getattr(message, "id", "")),
            text=str(text),
            received_at=received_at,
            edit_date=_as_unix(edit_date_value) if edit_date_value else None,
            is_forward=getattr(message, "fwd_from", None) is not None,
            is_reply=(
                getattr(message, "reply_to_msg_id", None) is not None
                or getattr(message, "reply_to", None) is not None
            ),
            sender_id=int(sender_id) if isinstance(sender_id, int) else None,
            chat_id=int(chat_id) if isinstance(chat_id, int) else None,
            has_media=has_media,
            raw_payload={"chat": str(chat)},
        )

    async def test_connection(self) -> dict[str, Any]:
        return {
            "ok": self._client is not None and self.state == ServiceState.ONLINE,
            "latency_ms": None,
            "last_error": self._last_error,
            "configured": self.configured,
            "authorized": self._authorized,
            "source_id": self.source_id,
        }

    async def get_source_health(self) -> SourceHealth:
        return self._health


async def _maybe_await(value: Any) -> Any:
    if hasattr(value, "__await__"):
        return await value
    return value


def _as_unix(value: Any) -> int:
    if value is None:
        return now_unix()
    if hasattr(value, "timestamp"):
        try:
            return int(value.timestamp())
        except Exception:
            return now_unix()
    try:
        return int(value)
    except Exception:
        return now_unix()
