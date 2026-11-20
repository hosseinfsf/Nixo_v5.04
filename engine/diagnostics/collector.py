"""Diagnostics collector (read-only, DRY-RUN safe). All output must be redacted."""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from typing import Any, Optional

from engine import __version__
from engine.api.status import build_status
from engine.core.clock import now_unix
from engine.diagnostics.redact import redact_diagnostics


def _safe_count(fn, default: int = 0) -> int:
    try:
        v = fn()
        if isinstance(v, list):
            return len(v)
        return int(v)
    except Exception:
        return default


def _safe_list(fn, limit: int = 20) -> list:
    try:
        items = fn()
        if isinstance(items, list):
            return items[:limit]
        return []
    except Exception:
        return []


def _mask_sensitive_config(config: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if config is None:
        return result
    try:
        schemas = {s.get("key"): s for s in config.list_schemas()} if hasattr(config, "list_schemas") else {}
        all_vals = config.all() if hasattr(config, "all") else {}
        for k, v in all_vals.items():
            meta = schemas.get(k) or {}
            if meta.get("sensitive"):
                result[k] = "***REDACTED***" if v not in (None, "") else v
            else:
                result[k] = v
    except Exception:
        pass
    return result


def collect_diagnostics(
    engine: Any | None = None,
    db_path: str | Path | None = None,
    recent_limit: int = 20,
) -> dict[str, Any]:
    """Collect diagnostics snapshot. Never includes secrets, never enables trading."""
    payload: dict[str, Any] = {
        "generated_at": now_unix(),
        "engine_version": __version__,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "safety": {
            "dry_run_default": True,
            "order_send_enabled": False,
            "real_mt5_connection": False,
            "real_telethon": False,
            "trading_actions": False,
        },
        "status": {},
        "config": {},
        "counts": {},
        "services": [],
        "recent": {"system_events": [], "audit_log": []},
        "notes": [
            "Read-only diagnostics. Secrets redacted. No order_send, no live trading actions.",
        ],
    }

    repos = None
    if engine is not None:
        try:
            payload["status"] = build_status(engine)
        except Exception as exc:
            payload["status"] = {"error": f"status_unavailable: {type(exc).__name__}"}
        try:
            payload["config"] = _mask_sensitive_config(getattr(engine, "config", None))
        except Exception:
            payload["config"] = {}
        try:
            repos = getattr(engine, "repos", None)
        except Exception:
            repos = None
        if not db_path:
            try:
                db_path = getattr(engine, "db_path", None)
            except Exception:
                db_path = None
    else:
        payload["status"] = build_status(None)

    payload["db_path"] = str(db_path) if db_path else None

    _own_db = False
    if repos is None and db_path:
        try:
            from engine.store.db import Database, MigrationRunner, Repositories
            p = Path(db_path)
            if p.exists():
                db = Database(p)
                try:
                    MigrationRunner(db).migrate()
                except Exception:
                    pass
                repos = Repositories(db)
                _own_db = True
        except Exception:
            repos = None

    if repos is not None:
        try:
            payload["counts"] = {
                "sources": _safe_count(lambda: repos.list_sources()),
                "signals": _safe_count(lambda: repos.list_signals(limit=10000)),
                "signal_decisions": _safe_count(lambda: repos.list_signal_decisions(limit=10000)),
                "orders": _safe_count(lambda: repos.list_orders(limit=10000)),
                "order_sets": _safe_count(lambda: repos.list_order_sets(limit=10000)),
                "positions_ref": _safe_count(lambda: repos.list_positions_ref(limit=10000)),
                "roulette_states": _safe_count(lambda: repos.list_roulette_states()),
                "audit_log": _safe_count(lambda: repos.list_audit_log(limit=10000)),
            }
        except Exception:
            payload["counts"] = {}
        try:
            audit = _safe_list(lambda: repos.list_audit_log(limit=recent_limit), recent_limit)
            payload["recent"]["audit_log"] = audit
        except Exception:
            payload["recent"]["audit_log"] = []
        try:
            if hasattr(repos, "list_system_events"):
                payload["recent"]["system_events"] = _safe_list(
                    lambda: repos.list_system_events(limit=recent_limit), recent_limit
                )
        except Exception:
            payload["recent"]["system_events"] = []
        try:
            if hasattr(repos, "list_service_status"):
                payload["services"] = _safe_list(lambda: repos.list_service_status(), 100)
        except Exception:
            payload["services"] = []

    if _own_db:
        try:
            repos.close()
        except Exception:
            pass

    return redact_diagnostics(payload)  # type: ignore[return-value]


def export_diagnostics_json(
    output_path: str | Path,
    engine: Any | None = None,
    db_path: str | Path | None = None,
    recent_limit: int = 20,
) -> Path:
    """Collect and write redacted diagnostics JSON to output_path."""
    data = collect_diagnostics(engine=engine, db_path=db_path, recent_limit=recent_limit)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return path
