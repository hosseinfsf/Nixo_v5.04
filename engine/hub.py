"""Fake Hub for testing (Addendum A3): local Hub interface implementation.

In v1 only the interface and a local fake hub exist. Real Hub relay is future.
"""

from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from engine.core.clock import now_unix


@dataclass
class HubCommand:
    id: str
    device_id: str
    command: str
    payload: dict[str, Any]
    expiry: int
    acknowledged: bool = False
    result: Optional[Any] = None


class FakeHub:
    """Local fake Hub for tests. No outbound connection, no real relay."""

    def __init__(self):
        self._commands: dict[str, HubCommand] = {}
        self._registered = False
        self._device_id = f"dev:{secrets.token_hex(8)}"

    async def register(self) -> str:
        self._registered = True
        return self._device_id

    async def send_command(self, command: str, payload: dict, ttl: int = 300) -> str:
        cmd_id = f"cmd:{secrets.token_hex(8)}"
        self._commands[cmd_id] = HubCommand(
            id=cmd_id,
            device_id=self._device_id,
            command=command,
            payload=payload,
            expiry=now_unix() + ttl,
        )
        return cmd_id

    async def acknowledge(self, cmd_id: str, result: Any = None) -> bool:
        cmd = self._commands.get(cmd_id)
        if cmd:
            cmd.acknowledged = True
            cmd.result = result
            return True
        return False

    def is_registered(self) -> bool:
        return self._registered
