"""Argon2id password hashing (argon2-cffi) and the password policy."""

from __future__ import annotations

import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import Settings

MAX_PASSWORD_LENGTH = 256  # bounds hashing work per request


class WeakPasswordError(ValueError):
    """Raised with a user-facing explanation. Never contains the password."""


class Passwords:
    def __init__(self, settings: Settings) -> None:
        self._ph = PasswordHasher(
            time_cost=settings.argon2_time_cost,
            memory_cost=settings.argon2_memory_kib,
            parallelism=settings.argon2_parallelism,
            hash_len=32,
            salt_len=16,
            type=Type.ID,  # Argon2id
        )
        self._min_length = settings.password_min_length
        self._dummy_hash: str | None = None

    def hash(self, password: str) -> str:
        return self._ph.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._ph.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, password_hash: str) -> bool:
        return self._ph.check_needs_rehash(password_hash)

    def burn_equivalent_time(self, password: str) -> None:
        """Run one full verification against a throwaway hash so that unknown accounts and accounts
        without a password take about as long to reject as a wrong password (no timing oracle)."""
        if self._dummy_hash is None:
            self._dummy_hash = self._ph.hash(secrets.token_urlsafe(24))
        self.verify(self._dummy_hash, password)

    def check_policy(self, password: str, *, email: str | None = None) -> None:
        if len(password) < self._min_length:
            raise WeakPasswordError(f"Password must be at least {self._min_length} characters long.")
        if len(password) > MAX_PASSWORD_LENGTH:
            raise WeakPasswordError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long.")
        if not password.strip():
            raise WeakPasswordError("Password cannot be only whitespace.")
        if email and password.strip().lower() == email.strip().lower():
            raise WeakPasswordError("Password cannot be the same as the email address.")
        if len(set(password)) < 4:
            raise WeakPasswordError("Password is too repetitive.")
