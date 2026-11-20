"""Tests for AI Center (Phase 6, suggest-only, no network/trading)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.ai import generate_suggestion, get_ai_status
from engine.store.db import Database, MigrationRunner, Repositories


class _Cfg:
    def __init__(self, vals=None):
        self._vals = vals or {}
    def get(self, key, default=None):
        return self._vals.get(key, default)


def test_ai_status_defaults_suggest_only_disabled_no_network():
    st = get_ai_status(None)
    assert st["available"] is True
    assert st["enabled"] is False
    assert st["mode"] == "suggest_only"
    assert st["suggest_only"] is True
    assert st["network_calls"] is False
    assert st["order_send"] is False
    assert st["trading_actions"] is False


def test_ai_status_coerces_mode_to_suggest_only():
    eng = type("E", (), {"config": _Cfg({"ai.enabled": True, "ai.mode": "auto"})})()
    st = get_ai_status(eng)
    assert st["mode"] == "suggest_only"
    assert st["suggest_only"] is True
    assert st["network_calls"] is False


def test_generate_suggestion_is_local_and_records_ai_call():
    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / "nixo_engine.db"
        db = Database(dbp)
        try:
            MigrationRunner(db).migrate()
            repos = Repositories(db)
            eng = type("E", (), {"repos": repos, "config": _Cfg({"ai.enabled": False})})()
            out = generate_suggestion("check diagnostics and risk", {"k": "v"}, engine=eng)
            assert out["mode"] == "suggest_only"
            assert out["executed"] is False
            assert out["side_effects"] is False
            assert out["order_send"] is False
            assert out["network_calls"] is False
            assert out["applied"] is False
            assert isinstance(out.get("hints"), list) and out["hints"]
            assert out.get("record_id")
            calls = repos.list_ai_calls()
            assert len(calls) >= 1
            assert calls[0]["model"] == "suggest_only_stub"
            assert calls[0]["provider"] == "local"
            # ensure no secrets/order actions recorded
            dump = json.dumps(calls[0])
            assert "order_send" not in dump or "true" not in dump.lower()
        finally:
            db.close()
