"""Read-only status builder for the local UI/API shell (no order_send, no live trading).
DRY-RUN only. Used by /api/v1/status."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Optional


def build_status(engine: Any | None) -> Dict[str, Any]:
    """Build a safe, read-only status payload.

    ``engine`` may be ``None`` when running in a lightweight API-only mode.
    """
    if engine is None:
        return {
            "engine": "unknown",
            "mode": "unknown",
            "dry_run": True,
            "order_send": False,
            "adapter": "unknown",
            "services": {},
            "db_path": None,
            "notes": ["Engine not attached to API app."],
        }

    mode = None
    try:
        mode = engine.config.get("engine.mode")
    except Exception:
        mode = None

    adapter_state = "stopped"
    try:
        if getattr(engine, "adapter", None) is not None:
            adapter_state = getattr(engine.adapter, "state", "stopped")
            if hasattr(adapter_state, "value"):
                adapter_state = adapter_state.value
    except Exception:
        adapter_state = "error"

    services: Dict[str, str] = {}
    try:
        # supervisor.health is async in some forms? check: returns dict in our impl
        health = engine.supervisor.health()
        if hasattr(health, "__await__"):
            # cannot await here synchronously; best effort empty
            services = {}
        else:
            services = health
    except Exception:
        services = {}

    db_path = None
    try:
        db_path = str(engine.db_path)
    except Exception:
        db_path = None

    return {
        "engine": "running" if getattr(engine, "_started", False) else "stopped",
        "mode": mode or "unknown",
        "dry_run": (mode or "").lower() == "dry_run",
        "order_send": False,
        "adapter": adapter_state,
        "services": services,
        "db_path": db_path,
        "notes": [
            "Read-only status. No order_send enabled.",
            "DRY-RUN by default; real/demo trading require explicit approval gates.",
        ],
    }
