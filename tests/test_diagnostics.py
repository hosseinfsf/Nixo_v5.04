"""Unit tests for diagnostics (redaction, collection, export) — DRY-RUN/read-only only."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.diagnostics import collect_diagnostics, export_diagnostics_json, redact_diagnostics
from engine.store.db import Database, MigrationRunner, Repositories


def test_redact_diagnostics_masks_sensitive_keys_and_tokens():
    payload = {
        "token": "abc123SECRET",
        "nested": {
            "telegram_api_hash": "hashvalue",
            "api_key": "sk-verysecret",
            "password": "p@ss",
            "safe": "ok",
        },
        "list": [{"bearer": "Bearer TOPSECRET"}, {"authorization": "Bearer OTHER"}],
        "text": "Authorization: Bearer abc.def.ghi and api_key=SHOULDHIDE",
        "url": "https://user:pass@example.com/path",
        "long": "A" * 40,
    }
    red = redact_diagnostics(payload)
    assert red["token"] == "***REDACTED***"
    assert red["nested"]["telegram_api_hash"] == "***REDACTED***"
    assert red["nested"]["api_key"] == "***REDACTED***"
    assert red["nested"]["password"] == "***REDACTED***"
    assert red["nested"]["safe"] == "ok"
    assert "TOPSECRET" not in json.dumps(red)
    assert "SHOULDHIDE" not in json.dumps(red)
    assert "user:pass@" not in json.dumps(red)
    assert red["long"] == "***REDACTED***"


def test_collect_diagnostics_without_engine_is_safe_and_redacted():
    data = collect_diagnostics(engine=None, db_path=None, recent_limit=5)
    assert isinstance(data, dict)
    assert data["safety"]["dry_run_default"] is True
    assert data["safety"]["order_send_enabled"] is False
    assert data["safety"]["real_mt5_connection"] is False
    assert data["safety"]["real_telethon"] is False
    assert "status" in data and "counts" in data and "recent" in data
    # ensure no bearer/token-like leaks in dump
    dump = json.dumps(data)
    assert "Bearer " not in dump


class _Cfg:
    def __init__(self):
        self._vals = {
            "engine.mode": "dry_run",
            "telegram.api_id": "123456",
            "telegram.api_hash": "SECRET_HASH",
            "security.require_auth": True,
        }

    def get(self, key, default=None):
        return self._vals.get(key, default)

    def all(self):
        return dict(self._vals)

    def list_schemas(self):
        return [
            {"key": "engine.mode", "sensitive": False},
            {"key": "telegram.api_id", "sensitive": True},
            {"key": "telegram.api_hash", "sensitive": True},
            {"key": "security.require_auth", "sensitive": False},
        ]


class _Engine:
    def __init__(self, db_path: Path):
        self._started = True
        self.db_path = db_path
        self.db = Database(db_path)
        MigrationRunner(self.db).migrate()
        self.repos = Repositories(self.db)
        self.supervisor = type("S", (), {"health": lambda self: {"api": "online"}})()
        self.config = _Cfg()
        self.adapter = None


def test_collect_diagnostics_with_engine_masks_sensitive_config_and_reads_db():
    with tempfile.TemporaryDirectory() as td:
        dbp = Path(td) / "nixo_engine.db"
        eng = _Engine(dbp)
        try:
            eng.repos.upsert_source({"id": "src1", "name": "S1", "enabled": True})
            eng.repos.insert_audit_log("owner", "diag_test", "src1", {"note": "ok", "token": "LEAK"})
            eng.repos.insert_system_event("info", "test", "hello", {"password": "LEAK2"})
            data = collect_diagnostics(engine=eng, db_path=dbp, recent_limit=10)
            assert data["counts"].get("sources", 0) >= 1
            assert data["config"].get("telegram.api_hash") == "***REDACTED***"
            assert data["config"].get("telegram.api_id") == "***REDACTED***"
            assert data["config"].get("engine.mode") == "dry_run"
            dump = json.dumps(data)
            assert "SECRET_HASH" not in dump
            assert "123456" not in dump
            assert "LEAK" not in dump
            assert "LEAK2" not in dump
        finally:
            eng.db.close()


def test_export_diagnostics_json_writes_redacted_file():
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "diag.json"
        data_in = {"token": "SECRET", "ok": 1}
        # use collect(None) path; ensure export writes file
        p = export_diagnostics_json(out, engine=None, db_path=None, recent_limit=5)
        assert p.exists()
        loaded = json.loads(p.read_text(encoding="utf-8"))
        assert loaded["safety"]["order_send_enabled"] is False
        dump = json.dumps(loaded)
        assert "SECRET" not in dump
