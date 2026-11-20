"""AI Center (Suggest-only) — Phase 6 scaffold.

Safety invariants:
- Disabled by default; mode is always "suggest_only" in Phase 6.
- No real network/LLM calls, no MT5, no Telethon, no trading actions, no order_send.
- Keys/credentials (if ever configured) must come from keyring/SecretStore; never hardcoded/logged.
- Records ai_calls as suggest-only/local with explicit no-side-effects metadata.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Optional

from engine.core.clock import now_unix

AI_MODES = ("suggest_only",)
DEFAULT_MODE = "suggest_only"


def get_ai_status(engine: Any | None = None) -> Dict[str, Any]:
    """Return read-only AI Center status. Always suggest-only and non-executing in Phase 6."""
    enabled = False
    mode = DEFAULT_MODE
    provider_configured = False
    notes = [
        "AI Center is suggest-only in Phase 6.",
        "Disabled by default. No network/LLM calls, no MT5/Telethon, no trading actions, no order_send.",
        "If enabled/configured in future phases, API keys must be stored via keyring/SecretStore only.",
    ]
    if engine is not None:
        try:
            cfg = getattr(engine, "config", None)
            if cfg is not None:
                enabled = bool(cfg.get("ai.enabled", False))
                # force suggest_only regardless of stored value in Phase 6
                _m = cfg.get("ai.mode", DEFAULT_MODE) or DEFAULT_MODE
                mode = "suggest_only"
                if _m != "suggest_only":
                    notes.append(f"Requested ai.mode '{_m}' coerced to 'suggest_only' (Phase 6).")
        except Exception:
            enabled = False
            mode = "suggest_only"
        try:
            ss = getattr(engine, "secret_store", None)
            if ss is not None and hasattr(ss, "exists"):
                # check presence only; never expose values
                provider_configured = bool(
                    ss.exists("ai.api_key") or ss.exists("openai.api_key") or ss.exists("ai.provider_key")
                )
        except Exception:
            provider_configured = False
    return {
        "available": True,
        "enabled": bool(enabled),
        "mode": mode,
        "suggest_only": True,
        "network_calls": False,
        "order_send": False,
        "trading_actions": False,
        "provider_configured": bool(provider_configured),
        "notes": notes,
    }


def generate_suggestion(task: str, context: Optional[Dict[str, Any]] = None, engine: Any | None = None) -> Dict[str, Any]:
    """Generate a local, deterministic suggestion (no network, no side effects).

    Records an ai_calls row when engine.repos is available (metadata only, no secrets).
    """
    task_clean = (task or "general").strip() or "general"
    ctx = context or {}
    # Local heuristic suggestions based on task/context; never executes anything.
    hints = []
    t = task_clean.lower()
    if "diagnostic" in t or "error" in t or "health" in t:
        hints.append("Export redacted diagnostics and review recent audit/system events for errors.")
        hints.append("Verify engine is running in DRY-RUN and API health is OK before troubleshooting.")
    if "risk" in t or "lot" in t or "sl" in t:
        hints.append("Confirm symbol whitelist, default SL distance, and risk limits in settings; keep DRY-RUN.")
    if "telegram" in t or "signal" in t:
        hints.append("Use mocked sources only unless separate approval is granted; review signal decisions/audit log.")
    if "autostart" in t or "tray" in t or "installer" in t:
        hints.append("Use user-level reversible toggles/scripts; ensure engine is not stopped unintentionally.")
    if not hints:
        hints = [
            "Review current status/diagnostics (read-only) and recent audit events.",
            "Keep DRY-RUN enabled and order_send disabled; require explicit approval before any live action.",
        ]
    summary = "; ".join(hints[:3])
    suggestion = {
        "task": task_clean[:200],
        "mode": "suggest_only",
        "summary": summary,
        "hints": hints,
        "applied": False,
        "executed": False,
        "side_effects": False,
        "order_send": False,
        "network_calls": False,
        "generated_at": now_unix(),
        "context_keys": sorted([str(k) for k in list(ctx.keys())[:20]]),
    }

    record_id = None
    if engine is not None:
        try:
            repos = getattr(engine, "repos", None)
            if repos is not None and hasattr(repos, "insert_ai_call"):
                # store metadata only; never store secrets or raw prompts containing credentials
                safe_input = {"task": task_clean[:200], "context_keys": suggestion["context_keys"]}
                safe_output = {"summary": summary, "hints": hints, "suggest_only": True}
                record_id = repos.insert_ai_call(
                    task=task_clean[:120],
                    provider="local",
                    model="suggest_only_stub",
                    prompt_hash=None,
                    input_hash=None,
                    output_json=json.dumps(safe_output, ensure_ascii=False),
                    latency_ms=0,
                    success=True,
                    error=None,
                    budget_cost=0.0,
                )
                suggestion["record_id"] = record_id
        except Exception:
            # suggestion generation must remain read-only/safe even if logging fails
            pass
    return suggestion
