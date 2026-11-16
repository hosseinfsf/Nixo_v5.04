"""Tests for Phase 5 read-only API endpoints (no order_send, auth required)."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.api.app import create_app  # noqa: E402
from engine.security import AuthManager, SecretStore  # noqa: E402
from engine.store.db import Database, MigrationRunner, Repositories  # noqa: E402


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
                return default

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


def _auth(session):
    return {"Authorization": f"Bearer {session.access_token}"}


def test_readonly_endpoints_require_auth():
    client, session, eng, tmp = _make_client()
    if client is None:
        return
    try:
        for path in [
            "/api/v1/sources",
            "/api/v1/signals",
            "/api/v1/signal-decisions",
            "/api/v1/roulette-states",
            "/api/v1/orders",
            "/api/v1/order-sets",
            "/api/v1/positions",
            "/api/v1/audit-log",
        ]:
            r = client.get(path)
            assert r.status_code in (401, 403), path
    finally:
        eng.db.close()
        tmp.cleanup()


def test_readonly_endpoints_return_data():
    client, session, eng, tmp = _make_client()
    if client is None:
        return
    try:
        # seed minimal data
        eng.repos.upsert_source({"id": "src1", "name": "Source 1", "enabled": True})
        eng.repos.upsert_signal({
            "id": "sig1", "source_id": "src1", "symbol": "XAUUSD", "side": "BUY",
            "status": "received", "raw_text": "BUY XAUUSD",
        })
        eng.repos.upsert_signal_decision({
            "id": "dec1", "signal_id": "sig1", "source_id": "src1",
            "decision": "accept", "reason": "ok", "signal_json": {"symbol": "XAUUSD"},
        })
        eng.repos.upsert_roulette_state({
            "source_id": "src1", "model": "volume", "step": 2, "max_step": 5, "activated": True,
        })
        eng.repos.upsert_order({
            "id": "ord1", "signal_id": "sig1", "symbol": "XAUUSD", "type": "BUY",
            "volume": 0.01, "status": "pending", "dry_run": True, "magic": 20260000,
        })
        eng.repos.upsert_order_set({
            "id": "set1", "signal_id": "sig1", "source_id": "src1", "source_alias": "s1",
            "symbol": "XAUUSD", "side": "BUY", "total_volume": 0.01, "magic": 20260000, "status": "pending",
        })
        eng.repos.upsert_sub_order({
            "id": "sub1", "order_set_id": "set1", "signal_id": "sig1", "sub_index": 1,
            "side": "BUY", "type": "MARKET", "volume": 0.01, "magic": 20260000, "status": "pending",
        })
        eng.repos.upsert_position({
            "id": "pos1", "ticket": 12345, "symbol": "XAUUSD", "type": "BUY",
            "volume": 0.01, "status": "open",
        })
        eng.repos.insert_audit_log("owner", "test_action", "src1", {"k": "v"})

        r = client.get("/api/v1/sources", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/signals", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/signal-decisions", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/roulette-states", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/roulette", headers=_auth(session))
        assert r.status_code == 200
        body = r.json()
        assert body.get("order_send") is False
        assert body.get("states", {}).get("count", 0) >= 1

        r = client.get("/api/v1/limits", headers=_auth(session))
        assert r.status_code == 200
        assert r.json().get("order_send") is False

        r = client.get("/api/v1/orders", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/order-sets", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/order-sets/set1/sub-orders", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/positions", headers=_auth(session))
        assert r.status_code == 200
        assert r.json()["count"] >= 1

        r = client.get("/api/v1/audit-log", headers=_auth(session))
        assert r.status_code == 200
        body = r.json()
        assert body["count"] >= 1
        assert isinstance(body["items"][0].get("details_json"), dict)
    finally:
        eng.db.close()
        tmp.cleanup()


def test_readonly_endpoints_503_without_engine():
    try:
        from fastapi.testclient import TestClient
    except RuntimeError:
        return
    store = SecretStore()
    auth = AuthManager(store)
    app = create_app(auth_manager=auth, secret_store=store, engine=None)
    session = auth.create_session("owner", "dev1")
    client = TestClient(app)
    r = client.get("/api/v1/sources", headers=_auth(session))
    assert r.status_code == 503
    r = client.get("/api/v1/orders", headers=_auth(session))
    assert r.status_code == 503
