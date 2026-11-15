"""Async event bus for the engine.

Services publish and subscribe to typed events. The bus is the central
nervous system; no service imports another service directly.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

log = logging.getLogger("nixo.engine.events")


@dataclass
class Event:
    type: str
    payload: dict[str, Any]
    source: str = "engine"
    id: str = field(default_factory=lambda: f"evt:{__import__('secrets').token_hex(8)}")
    ts: int = field(default_factory=lambda: __import__('time').time_ns() // 1_000_000_000)


class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, list[Callable[[Event], Any]]] = defaultdict(list)
        self._started = False

    def subscribe(self, event_type: str, handler: Callable[[Event], Any]) -> None:
        self._subscribers[event_type].append(handler)

    def unsubscribe(self, event_type: str, handler: Callable[[Event], Any]) -> None:
        handlers = self._subscribers.get(event_type, [])
        self._subscribers[event_type] = [h for h in handlers if h is not handler]

    def publish(self, event: Event) -> None:
        if not self._started:
            log.warning("EventBus not started; dropping event %s", event.type)
            return
        handlers = list(self._subscribers.get(event.type, []))
        for h in handlers:
            try:
                result = h(event)
                if asyncio.iscoroutine(result):
                    # Fire-and-forget async handlers; caller is responsible for awaiting.
                    asyncio.ensure_future(result)
            except Exception:
                log.exception("Event handler failed for type=%s handler=%s", event.type, getattr(h, "__name__", h))

    def start(self) -> None:
        self._started = True

    def stop(self) -> None:
        self._started = False
