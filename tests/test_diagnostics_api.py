"""API test for /api/v1/diagnostics (read-only, redacted, auth required)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.api.app import create_app
from engine.security import AuthManager, SecretStore
from engine.store.db import Database, MigrationRunner, Repositories


class _Supervisor:
    def health(self):
        return {"api": "online"}


class _Engine:
    def __init__(self, db_path: Path):
        self._started = True
        self.db_path = db_path
        self.db = Database(db_path)
        MigrationRunner(self.db).migrate()
        self.repos = Repositories(self.db)
        self.supervisor = _Supervisor()

        class _Cfg:
            def get(self, key, default=None):
                if key == "engine.mode":
                    return "dry_run"
                if key == "telegram.api_hash":
                    return "SHOULD_NOT_LEAK"
                return default
            def all(self):
                return {"engine.mode": "dry_run", "telegram.api_hash": "SHOULD_NOT_LEAK"}
            def list_schemas(self):
                return [{"key": "engine.mode", "sensitive": False}, {"key": "telegram.api_hash", "sensitive": True}]

        self.config = _Cfg()
        self.adapter = None


def _make_client():
    try:
        from fastapi.testclient import TestClient
    except RuntimeError:
        return None, None, None, None
    store = SecretStore()
    auth = AuthManager(store)
    tmp = tempfile.TemporaryDirectory()
    eng = _Engine(Path(tmp.name) / "test.db")
    app = create_app(auth_manager=auth, secret_store=store, engine=eng)
    session = auth.create_session("owner", "dev1")
    client = TestClient(app)
    return client, session, eng, tmp


def test_diagnostics_requires_auth():
    client, session, eng, tmp = _make_client()
    if client is None:
        return
    try:
        r = client.get("/api/v1/diagnostics")
        assert r.status_code in (401, 403)
    finally:
        eng.db.close(); tmp.cleanup()


def test_diagnostics_returns_redacted_snapshot():
    client, session, eng, tmp = _make_client()
    if client is None:
        return
    try:
        eng.repos.insert_audit_log("owner", "x", "t", {"token": "LEAK_TOKEN"})
        headers = {"Authorization": f"Bearer {session.access_token}"}
        r = client.get("/api/v1/diagnostics?recent_limit=5", headers=headers)
        assert r.status_code == 200
        body = r.json()
        assert body["safety"]["order_send_enabled"] is False
        assert body["safety"]["dry_run_default"] is True
        dump = json.dumps(body)
        assert "LEAK_TOKEN" not in dump
        assert "SHOULD_NOT_LEAK" not in dump
        assert body["config"].get("telegram.api_hash") == "***REDACTED***"
    finally:
        eng.db.close(); tmp.cleanup()
