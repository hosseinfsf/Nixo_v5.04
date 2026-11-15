"""Auth and security unit tests."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.security import AuthManager, SecretStore  # noqa: E402


def test_session_create_and_validate():
    store = SecretStore()
    auth = AuthManager(store)
    session = auth.create_session("owner", "device1")
    assert session.user_id == "owner"
    assert session.access_token
    assert session.refresh_token

    found = auth.validate_access(session.access_token)
    assert found is not None
    assert found.user_id == "owner"


def test_expired_access_token():
    store = SecretStore()
    auth = AuthManager(store, access_ttl=-1)  # immediately expired
    session = auth.create_session("owner", "device1")
    assert auth.validate_access(session.access_token) is None
    # refresh should still work
    found = auth.validate_refresh(session.refresh_token)
    assert found is not None


def test_revoke():
    store = SecretStore()
    auth = AuthManager(store)
    session = auth.create_session("owner", "device1")
    auth.revoke(session.access_token)
    assert auth.validate_access(session.access_token) is None


def test_redaction():
    from engine.security import redact
    assert "REDACTED" in redact("api_key=secret123")
    assert "REDACTED" in redact("telegram_api_hash=abc123")
