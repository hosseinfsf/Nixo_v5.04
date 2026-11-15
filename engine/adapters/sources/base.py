"""SourceProvider interface for signal sources (Telegram, RSS, future plugins).

The pipeline never imports Telethon directly; it works through this interface.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from engine.core.errors import NixoError
from engine.core.clock import now_unix
from engine.supervisor.service import ServiceState


class SourceError(NixoError):
    pass


@dataclass
class RawMessage:
    """A raw message from a signal source, before classification/parsing."""

    source_id: str
    external_message_id: str  # platform-native message id (e.g. Telegram message id)
    text: str
    received_at: int  # unix UTC timestamp from the message date
    edit_date: Optional[int] = None
    is_forward: bool = False
    is_reply: bool = False
    sender_id: Optional[int] = None
    chat_id: Optional[int] = None
    has_media: bool = False
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceHealth:
    source_id: str
    state: ServiceState = ServiceState.STOPPED
    last_message_at: Optional[int] = None
    last_error: Optional[str] = None
    latency_ms: Optional[int] = None
    connected_at: Optional[int] = None
    authenticated_at: Optional[int] = None
    messages_received: int = 0
    messages_accepted: int = 0
    messages_rejected: int = 0
    messages_expired: int = 0
    messages_duplicate: int = 0


class SourceProvider(ABC):
    """Interface for signal sources. Implementations are pluggable."""

    name: str = "base"
    state: ServiceState = ServiceState.STOPPED

    @abstractmethod
    async def start(self) -> None:
        ...

    @abstractmethod
    async def stop(self) -> None:
        ...

    @abstractmethod
    async def health(self) -> ServiceState:
        ...

    @abstractmethod
    async def test_connection(self) -> dict[str, Any]:
        """Return {ok, latency_ms, last_error}. No secrets in output."""
        ...

    @abstractmethod
    async def stream_messages(self, handler: Callable[[RawMessage], Any]) -> None:
        """Stream raw messages to the handler. Blocks until stopped."""
        ...

    @abstractmethod
    async def get_source_health(self) -> SourceHealth:
        ...
