"""API tests for AI Center endpoints (suggest-only, auth required, no trading)."""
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


class _Cfg:
    def get(self, key, default=None):
        vals = {"engine.mode": "dry_run", "ai.enabled": False, "ai.mode": "suggest_only"}
        return vals.get(key, default)
    def all(self):
        return {"engine.mode": "dry_run", "ai.enabled": False, "ai.mode": "suggest_only"}
    def list_schemas(self):
        return []


class _Engine:
    def __init__(self, db_path: Path):
        self._started = True
        self.db_path = db_path
        self.db = Database(db_path)
        MigrationRunner(self.db).migrate()
        self.repos = Repositories(self.db)
        self.supervisor = _Supervisor()
        self.config = _Cfg()
        self.adapter = None
        self.secret_store = SecretStore()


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


def test_ai_endpoints_require_auth():
    client, session, eng, tmp = _make_client()
    if client is None:
        return
    try:
        assert client.get("/api/v1/ai/status").status_code in (401, 403)
        assert client.post("/api/v1/ai/suggest", json={"task": "x"}).status_code in (401, 403)
        assert client.get("/api/v1/ai/calls").status_code in (401, 403)
    finally:
        eng.db.close(); tmp.cleanup()


def test_ai_status_and_suggest_are_suggest_only_no_trading():
    client, session, eng, tmp = _make_client()
    if client is None:
        return
    try:
        h = {"Authorization": f"Bearer {session.access_token}"}
        r = client.get("/api/v1/ai/status", headers=h)
        assert r.status_code == 200
        st = r.json()
        assert st["mode"] == "suggest_only" and st["suggest_only"] is True
        assert st["network_calls"] is False and st["order_send"] is False and st["trading_actions"] is False

        r2 = client.post("/api/v1/ai/suggest", headers=h, json={"task": "review risk", "context": {"a": 1}})
        assert r2.status_code == 200
        s = r2.json()
        assert s["mode"] == "suggest_only" and s["executed"] is False and s["side_effects"] is False
        assert s["order_send"] is False and s["network_calls"] is False
        assert "hints" in s

        r3 = client.get("/api/v1/ai/calls?limit=10", headers=h)
        assert r3.status_code == 200
        body = r3.json()
        assert body["count"] >= 1
        dump = json.dumps(body)
        assert "order_send" not in dump or "true" not in dump.lower()
    finally:
        eng.db.close(); tmp.cleanup()
