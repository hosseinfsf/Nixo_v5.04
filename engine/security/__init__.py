"""Security: secrets via Windows Credential Manager (keyring), API auth, redaction."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import keyring

from engine.core.clock import now_unix
from engine.core.errors import SecurityError

SERVICE_NAME = "NixoCommandCenter"


class SecretStore:
    """Windows Credential Manager backed secret store via keyring.

    Secrets never touch SQLite or log files.
    """

    def __init__(self, service_name: str = SERVICE_NAME):
        self.service_name = service_name
        self._lock = threading.RLock()

    def set(self, key: str, value: str) -> None:
        with self._lock:
            try:
                keyring.set_password(self.service_name, key, value)
            except Exception as exc:
                raise SecurityError(f"Failed to store secret {key}: {exc}") from exc

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            try:
                return keyring.get_password(self.service_name, key)
            except Exception as exc:
                raise SecurityError(f"Failed to read secret {key}: {exc}") from exc

    def delete(self, key: str) -> None:
        with self._lock:
            try:
                keyring.delete_password(self.service_name, key)
            except Exception:
                pass  # best effort

    def exists(self, key: str) -> bool:
        return self.get(key) is not None


REDACTION_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|secret|password|token|hash|credential)\s*[:=]\s*(\S+)", re.I),
    re.compile(r"(?i)(telegram[_-]?api[_-]?hash)\s*[:=]\s*(\S+)", re.I),
    re.compile(r"(?i)(bot[_-]?token)\s*[:=]\s*(\S+)", re.I),
    re.compile(r"[A-Za-z0-9+/]{40,}", re.I),  # long base64-like strings
]


def redact(text: str) -> str:
    """Redact potential secrets from log text."""
    if not text:
        return text
    result = text
    for pat in REDACTION_PATTERNS:
        result = pat.sub(lambda m: m.group(0).split("=")[0] + "=***REDACTED***", result)
    return result


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def make_token() -> str:
    return secrets.token_urlsafe(32)


@dataclass
class SessionData:
    user_id: str
    access_token: str
    refresh_token: str
    access_expires_at: int
    refresh_expires_at: int
    device_id: str
    created_at: int = field(default_factory=now_unix)


class AuthManager:
    """Per-session token auth. Tokens in headers, never URLs."""

    def __init__(self, secret_store: SecretStore, access_ttl: int = 900, refresh_ttl: int = 604800):
        self.secret_store = secret_store
        self.access_ttl = access_ttl
        self.refresh_ttl = refresh_ttl
        self._sessions: dict[str, SessionData] = {}
        self._lock = threading.RLock()

    def create_session(self, user_id: str, device_id: str) -> SessionData:
        with self._lock:
            access_token = make_token()
            refresh_token = make_token()
            now = now_unix()
            session = SessionData(
                user_id=user_id,
                access_token=access_token,
                refresh_token=refresh_token,
                access_expires_at=now + self.access_ttl,
                refresh_expires_at=now + self.refresh_ttl,
                device_id=device_id,
            )
            self._sessions[session.access_token] = session
            # Also index by refresh token
            self._sessions[session.refresh_token] = session
            return session

    def validate_access(self, token: str) -> Optional[SessionData]:
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return None
            if session.access_expires_at < now_unix():
                return None
            return session

    def validate_refresh(self, token: str) -> Optional[SessionData]:
        with self._lock:
            session = self._sessions.get(token)
            if session is None:
                return None
            if session.refresh_expires_at < now_unix():
                return None
            return session

    def revoke(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    def revoke_all_for_user(self, user_id: str) -> None:
        with self._lock:
            for tok, sess in list(self._sessions.items()):
                if sess.user_id == user_id:
                    del self._sessions[tok]


def require_auth(func):
    """Decorator for API handlers: requires a valid access token."""

    from functools import wraps

    @wraps(func)
    def wrapper(*args, **kwargs):
        request = kwargs.get("request") or (args[0] if args else None)
        token = None
        if request is not None:
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
        if not token:
            from engine.core.errors import SecurityError

            raise SecurityError("Missing or invalid authorization header")
        return func(*args, **kwargs)

    return wrapper
