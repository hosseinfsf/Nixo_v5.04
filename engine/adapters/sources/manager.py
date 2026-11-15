"""SourceManager: starts/stops/tracks multiple SourceProviders and routes messages to the pipeline.

Each source runs independently; one source failing does not crash others.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Optional

from engine.adapters.sources.base import RawMessage, SourceHealth, SourceProvider
from engine.core.clock import now_unix
from engine.core.errors import NixoError
from engine.supervisor.service import ServiceState
from engine.store.db import Database, Repositories

log = logging.getLogger("nixo.engine.sources.manager")


class SourceManagerError(NixoError):
    pass


class SourceManager:
    def __init__(self, db: Database, pipeline_handler: Optional[Callable[[RawMessage], Any]] = None):
        self.db = db
        self.repos = Repositories(db)
        self._providers: dict[str, SourceProvider] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._pipeline_handler = pipeline_handler
        self._lock = asyncio.Lock()
        self._stop_event = asyncio.Event()

    def register(self, provider: SourceProvider) -> None:
        self._providers[provider.source_id if hasattr(provider, "source_id") else provider.name] = provider

    def register_mock(self, provider: SourceProvider) -> None:
        sid = getattr(provider, "source_id", None) or provider.name
        self._providers[sid] = provider

    async def start_all(self) -> None:
        async with self._lock:
            for sid, provider in list(self._providers.items()):
                try:
                    await provider.start()
                    if self._pipeline_handler:
                        task = asyncio.create_task(self._run_provider(sid, provider))
                        self._tasks[sid] = task
                    log.info("Source manager started source %s", sid)
                except Exception:
                    log.exception("Failed to start source %s", sid)

    async def _run_provider(self, sid: str, provider: SourceProvider) -> None:
        try:
            await provider.stream_messages(self._pipeline_handler)
        except asyncio.CancelledError:
            pass
        except Exception:
            log.exception("Source %s stream crashed", sid)

    async def stop_all(self) -> None:
        self._stop_event.set()
        for sid, task in list(self._tasks.items()):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        for sid, provider in self._providers.items():
            try:
                await provider.stop()
            except Exception:
                log.exception("Error stopping source %s", sid)
        self._tasks.clear()

    async def start_source(self, sid: str) -> None:
        provider = self._providers.get(sid)
        if not provider:
            raise SourceManagerError(f"Source {sid} not registered")
        await provider.start()
        if self._pipeline_handler:
            self._tasks[sid] = asyncio.create_task(self._run_provider(sid, provider))

    async def stop_source(self, sid: str) -> None:
        provider = self._providers.get(sid)
        if not provider:
            raise SourceManagerError(f"Source {sid} not registered")
        task = self._tasks.pop(sid, None)
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await provider.stop()

    async def health_all(self) -> dict[str, ServiceState]:
        return {sid: await p.health() for sid, p in self._providers.items()}

    async def health_source(self, sid: str) -> ServiceState:
        provider = self._providers.get(sid)
        if not provider:
            raise SourceManagerError(f"Source {sid} not registered")
        return await provider.health()

    async def test_connection(self, sid: str) -> dict[str, Any]:
        provider = self._providers.get(sid)
        if not provider:
            raise SourceManagerError(f"Source {sid} not registered")
        return await provider.test_connection()

    async def get_source_health(self, sid: str) -> SourceHealth:
        provider = self._providers.get(sid)
        if not provider:
            raise SourceManagerError(f"Source {sid} not registered")
        return await provider.get_source_health()

    def list_sources(self) -> list[str]:
        return list(self._providers.keys())

    def set_pipeline_handler(self, handler: Callable[[RawMessage], Any]) -> None:
        self._pipeline_handler = handler
