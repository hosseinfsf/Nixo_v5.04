"""Read-only status builder for the local UI/API shell.

No trading actions are exposed here. The payload reports the effective execution
mode, enabled components and whether order_send is actually possible. REAL is
always reported as disabled unless explicitly authorized at startup.
"""
from __future__ import annotations

from typing import Any, Dict


def _safe(value: Any, fallback: Any) -> Any:
    try:
        return value() if callable(value) else value
    except Exception:
        return fallback


def build_status(engine: Any | None) -> Dict[str, Any]:
    """Build a safe, read-only status payload.

    ``engine`` may be ``None`` when running in a lightweight API-only mode.
    """
    if engine is None:
        return {
            "engine": "unknown",
            "mode": "unknown",
            "effective_mode": "unknown",
            "dry_run": True,
            "order_send": False,
            "real_enabled": False,
            "adapter": "unknown",
            "components": {},
            "startup": {},
            "services": {},
            "db_path": None,
            "notes": ["Engine not attached to API app."],
        }

    config = getattr(engine, "config", None)
    mode = None
    try:
        mode = config.get("engine.mode") if config is not None else None
    except Exception:
        mode = None
    effective = getattr(engine, "execution_mode", None) or mode or "unknown"

    adapter_state = "stopped"
    try:
        adapter = getattr(engine, "adapter", None)
        if adapter is not None:
            adapter_state = getattr(adapter, "state", "stopped")
            if hasattr(adapter_state, "value"):
                adapter_state = adapter_state.value
    except Exception:
        adapter_state = "error"

    services: Dict[str, str] = {}
    try:
        health = engine.supervisor.health()
        if hasattr(health, "__await__"):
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

    adapter = getattr(engine, "adapter", None)
    order_send_possible = bool(getattr(adapter, "order_send_enabled", False))
    order_send = order_send_possible and effective in ("demo", "real")
    real_enabled = bool(
        effective == "real"
        and order_send_possible
        and getattr(engine, "startup", {}).get("order_send_enabled", False)
    )

    startup = getattr(engine, "startup", {}) or {}
    signal_processing = False
    telegram_enabled = False
    mt5_enabled = False
    try:
        signal_processing = bool(config.get("engine.signal_processing_enabled"))
        telegram_enabled = bool(config.get("telegram.enabled"))
        mt5_enabled = bool(config.get("mt5.enabled"))
    except Exception:
        pass

    provider = getattr(engine, "telegram_provider", None)
    telegram_state = "disabled"
    if telegram_enabled and provider is not None:
        telegram_state = _safe(getattr(getattr(provider, "state", None), "value", "configured"), "configured")
        if provider is not None and not _safe(getattr(provider, "configured", False), False):
            telegram_state = "not_configured"

    components = {
        "mt5": mt5_enabled,
        "telegram": telegram_state,
        "signal_processing": signal_processing,
        "execution": (
            "order_send" if order_send else ("check_only" if effective in ("demo", "real") else "dry_run")
        ),
    }

    return {
        "engine": "running" if getattr(engine, "_started", False) else "stopped",
        "mode": mode or "unknown",
        "effective_mode": effective,
        "dry_run": effective == "dry_run",
        "order_send": order_send,
        "real_enabled": real_enabled,
        "adapter": adapter_state,
        "components": components,
        "startup": {
            "blocked": startup.get("blocked"),
            "confirmed": bool(startup.get("confirmed", False)),
            "effective_mode": startup.get("effective_mode"),
            "order_send_enabled": bool(startup.get("order_send_enabled", False)),
            "mt5_error": startup.get("mt5_error"),
            "sources": startup.get("sources"),
        },
        "services": services,
        "db_path": db_path,
        "notes": [
            "Read-only status. No trading actions exposed.",
            "Shipped default is DRY-RUN; DEMO requires a confirmed local profile.",
            "REAL execution requires separate explicit authorization.",
        ],
    }
