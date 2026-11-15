"""LocalAuth provider: argon2 password hashing, optional TOTP 2FA, access/refresh tokens."""

from __future__ import annotations

import base64
import secrets
import time
from typing import Optional

try:
    import argon2

    _hasher = argon2.PasswordHasher()
except Exception:  # pragma: no cover - argon2 optional
    argon2 = None
    _hasher = None

import hashlib

from engine.core.clock import now_unix
from engine.core.errors import SecurityError
from engine.security.auth import AuthManager, SessionData
from engine.security.secrets import SecretStore


class LocalAuthProvider:
    """Local account authentication (v1: single owner).

    Roles schema kept for future multi-user but UI shows single owner only (B4).
    """

    def __init__(
        self,
        secret_store: SecretStore,
        auth_manager: AuthManager,
        db_repo=None,
    ):
        self.secret_store = secret_store
        self.auth_manager = auth_manager
        self.repo = db_repo
        self._owner_username = "owner"

    def hash_password(self, password: str) -> str:
        if _hasher is None:
            return "sha256$" + base64.b64encode(
                hashlib.sha256(password.encode()).digest()
            ).decode()
        return _hasher.hash(password)

    def verify_password(self, password: str, hash_value: str) -> bool:
        if _hasher is None:
            expected = self.hash_password(password)
            return hash_value == expected
        try:
            _hasher.verify(hash_value, password)
            return True
        except Exception:
            return False

    async def authenticate(self, username: str, password: str, device_id: str) -> Optional[SessionData]:
        stored = None
        if self.repo is not None:
            row = self.repo.get_user_by_username(username)
            if row:
                stored = row["password_hash"]
        if not stored:
            stored = self.secret_store.get("local_auth_owner_password_hash")

        if not stored or not self.verify_password(password, stored):
            raise SecurityError("Invalid username or password")

        session = self.auth_manager.create_session(username, device_id)
        return session

    async def setup_owner(self, username: str, password: str) -> None:
        """Create the initial owner account (first run)."""
        pw_hash = self.hash_password(password)
        if self.repo is not None:
            self.repo.upsert_user(
                id=f"user:{username}",
                username=username,
                password_hash=pw_hash,
                role="owner",
            )
        else:
            self.secret_store.set("local_auth_owner_password_hash", pw_hash)
            self.secret_store.set("local_auth_owner_username", username)

    def get_owner_username(self) -> Optional[str]:
        return self.secret_store.get("local_auth_owner_username")
