"""Service lifecycle state machine: starting, online, degraded, reconnecting, offline, error, stopped."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Optional

from engine.core.clock import now_unix
from engine.core.errors import NixoError

log = logging.getLogger("nixo.engine.supervisor")


class ServiceState(str, Enum):
    STARTING = "starting"
    ONLINE = "online"
    DEGRADED = "degraded"
    RECONNECTING = "reconnecting"
    OFFLINE = "offline"
    ERROR = "error"
    STOPPED = "stopped"


@dataclass
class ServiceInfo:
    name: str
    state: ServiceState = ServiceState.STOPPED
    last_heartbeat: float = field(default_factory=time.time)
    last_error: Optional[str] = None
    restart_count: int = 0
    start_time: Optional[float] = None
    stop_time: Optional[float] = None


class Service:
    """Base service with lifecycle state machine."""

    def __init__(self, name: str):
        self.name = name
        self.info = ServiceInfo(name=name)
        self._started = False
        self._stop_event = asyncio.Event()

    @property
    def state(self) -> ServiceState:
        return self.info.state

    async def start(self) -> None:
        self.info.state = ServiceState.STARTING
        self.info.start_time = time.time()
        try:
            await self._on_start()
            self.info.state = ServiceState.ONLINE
            self.info.last_heartbeat = time.time()
            self._started = True
            self._stop_event.clear()
            log.info("Service %s started", self.name)
        except Exception as exc:
            self.info.state = ServiceState.ERROR
            self.info.last_error = str(exc)
            log.exception("Service %s failed to start: %s", self.name, exc)
            raise

    async def stop(self) -> None:
        self.info.state = ServiceState.STOPPED
        self.info.stop_time = time.time()
        self._started = False
        self._stop_event.set()
        try:
            await self._on_stop()
        except Exception:
            log.exception("Service %s error during stop", self.name)
        log.info("Service %s stopped", self.name)

    async def heartbeat(self) -> None:
        self.info.last_heartbeat = time.time()
        if self.info.state == ServiceState.ONLINE:
            return

    async def fail(self, error: str) -> None:
        self.info.state = ServiceState.ERROR
        self.info.last_error = error
        log.error("Service %s failed: %s", self.name, error)

    async def recover(self) -> None:
        self.info.state = ServiceState.ONLINE
        self.info.last_error = None
        self.info.last_heartbeat = time.time()
        log.info("Service %s recovered", self.name)

    async def _on_start(self) -> None:
        """Override in subclasses."""
        pass

    async def _on_stop(self) -> None:
        """Override in subclasses."""
        pass


class Supervisor:
    """Supervises multiple services with restart policies and circuit breaker."""

    def __init__(self, max_restarts: int = 5, backoff_base: float = 1.0, backoff_max: float = 60.0):
        self.services: dict[str, Service] = {}
        self.max_restarts = max_restarts
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self._running = False
        self._tasks: dict[str, asyncio.Task] = {}

    def register(self, service: Service) -> None:
        self.services[service.name] = service

    async def start_all(self) -> None:
        self._running = True
        for name, service in self.services.items():
            await self._start_service(name, service)

    async def _start_service(self, name: str, service: Service) -> None:
        try:
            await service.start()
        except Exception:
            log.exception("Failed to start service %s", name)

    async def stop_all(self) -> None:
        self._running = False
        for name, service in list(self.services.items()):
            await service.stop()

    async def health(self) -> dict[str, str]:
        return {name: svc.state.value for name, svc in self.services.items()}

    def get(self, name: str) -> Optional[Service]:
        return self.services.get(name)
