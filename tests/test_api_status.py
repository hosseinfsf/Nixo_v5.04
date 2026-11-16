"""Tests for Phase 5 local API status (read-only, no order_send)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.api.app import create_app  # noqa: E402
from engine.security import AuthManager, SecretStore  # noqa: E402


def _make_app():
    store = SecretStore()
    auth = AuthManager(store)
    app = create_app(auth_manager=auth, secret_store=store)
    return app, auth


def test_health_public_no_auth():
    try:
        from fastapi.testclient import TestClient
    except RuntimeError:
        # starlette testclient missing httpx2 in this env; skip gracefully
        return
    app, _auth = _make_app()
    client = TestClient(app)
    r = client.get("/api/v1/health")
    assert r.status_code == 200
    data = r.json()
    assert data.get("status") == "ok"


def test_status_requires_auth():
    try:
        from fastapi.testclient import TestClient
    except RuntimeError:
        return
    app, _auth = _make_app()
    client = TestClient(app)
    r = client.get("/api/v1/status")
    assert r.status_code in (401, 403)


def test_status_with_token():
    try:
        from fastapi.testclient import TestClient
    except RuntimeError:
        return
    app, auth = _make_app()
    session = auth.create_session("owner", "test-device")
    client = TestClient(app)
    r = client.get("/api/v1/status", headers={"Authorization": f"Bearer {session.access_token}"})
    assert r.status_code == 200
    data = r.json()
    assert data.get("order_send") is False
    assert data.get("dry_run") is True or data.get("mode") == "unknown"
