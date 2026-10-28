"""Login, session lifecycle and failed-login rate limiting.

Sessions
--------
* Opaque 256-bit random token in an HttpOnly cookie; only its SHA-256 is stored (``auth_sessions``).
* Two expiries: idle (``SESSION_IDLE_TIMEOUT_MINUTES``, extended on use) and absolute
  (``SESSION_ABSOLUTE_TIMEOUT_HOURS``, never extended). Expired sessions are marked revoked when seen.
* Logging in always issues a NEW session (and revokes a session presented with the login request), so a
  pre-set cookie cannot be fixated.

Rate limiting
-------------
Failed logins are counted in ``login_attempts`` per account key (SHA-256 of the normalised email) and
per client IP within ``LOGIN_FAILURE_WINDOW_MINUTES``. At the limit, further attempts get HTTP 429
WITHOUT checking the password, whether or not the account exists. A successful login resets the
per-account count.

Errors
------
Every authentication failure (unknown email, wrong password, no password set, inactive account) returns
the same 401 body, and runs one Argon2 verification so the response time does not reveal which case
applied. The specific reason is recorded only in the admin-only audit log.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request
from sqlalchemy import Engine, delete, func, insert, select, update

from app.auth.audit import AuditWriter
from app.auth.passwords import Passwords
from app.auth.permissions import ROLE_LABELS, Permission, permissions_for
from app.auth.tokens import account_key, hash_token, new_token, normalize_email
from app.core.clock import Clock
from app.core.config import Settings
from app.core.errors import ApiError
from app.models.enums import AuditEventType, AuditOutcome, RoleCode, SessionRevokeReason
from app.models.identity import Role, User
from app.models.security import AuthSession, LoginAttempt

GENERIC_LOGIN_ERROR = "Invalid email or password."
RATE_LIMIT_ERROR = "Too many failed sign-in attempts. Please wait and try again."
TOUCH_INTERVAL = timedelta(seconds=60)
ATTEMPT_RETENTION = timedelta(hours=24)


@dataclass(frozen=True)
class SessionContext:
    session_id: int
    user_id: int
    email: str
    full_name: str
    role: str
    permissions: frozenset[Permission]
    csrf_token: str
    idle_expires_at: datetime
    absolute_expires_at: datetime

    @property
    def role_label(self) -> str:
        try:
            return ROLE_LABELS[RoleCode(self.role)]
        except ValueError:
            return self.role


@dataclass(frozen=True)
class IssuedSession:
    token: str  # raw value for the cookie; never stored or logged
    context: SessionContext


class AuthService:
    def __init__(self, settings: Settings, engine_provider, clock: Clock, audit: AuditWriter) -> None:  # noqa: ANN001
        self.settings = settings
        self._engine_provider = engine_provider
        self.clock = clock
        self.audit = audit
        self.passwords = Passwords(settings)

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ login

    def login(self, email: str, password: str, request: Request) -> IssuedSession:
        now = self.clock.now()
        key = account_key(email)
        ip = request.client.host if request.client else None
        window_start = now - timedelta(minutes=self.settings.login_failure_window_minutes)

        with self.engine.begin() as conn:
            conn.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at < now - ATTEMPT_RETENTION))
            user = conn.execute(
                select(User.id, User.email, User.full_name, User.password_hash, User.is_active, Role.code)
                .join(Role, Role.id == User.role_id)
                .where(User.email == normalize_email(email))
            ).first()

            retry_after = self._rate_limited_for(conn, key, ip, window_start, now)
        if retry_after is not None:
            self.audit.record(
                AuditEventType.LOGIN_RATE_LIMITED, AuditOutcome.DENIED, request=request,
                actor_user_id=user.id if user else None, actor_role=user.code if user else None,
                reason="too_many_failures",
            )  # fmt: skip
            raise ApiError(429, "rate_limited", RATE_LIMIT_ERROR, headers={"Retry-After": str(retry_after)})

        reason: str | None = None
        if user is None:
            self.passwords.burn_equivalent_time(password)
            reason = "unknown_account"
        elif user.password_hash is None:
            self.passwords.burn_equivalent_time(password)
            reason = "no_password_set"
        elif not self.passwords.verify(user.password_hash, password):
            reason = "wrong_password"
        elif not user.is_active:
            reason = "inactive_account"
        elif not permissions_for(user.code):
            reason = "role_not_approved"

        if reason is not None:
            with self.engine.begin() as conn:
                conn.execute(insert(LoginAttempt).values(attempted_at=now, account_key=key, client_ip=ip, succeeded=False))
            self.audit.record(
                AuditEventType.LOGIN_FAILED, AuditOutcome.FAILURE, request=request,
                actor_user_id=user.id if user else None, actor_role=user.code if user else None, reason=reason,
            )  # fmt: skip
            raise ApiError(401, "invalid_credentials", GENERIC_LOGIN_ERROR)

        assert user is not None and user.password_hash is not None
        with self.engine.begin() as conn:
            values: dict = {"last_login_at": now}
            if self.passwords.needs_rehash(user.password_hash):
                values["password_hash"] = self.passwords.hash(password)
            conn.execute(update(User).where(User.id == user.id).values(**values))
            conn.execute(insert(LoginAttempt).values(attempted_at=now, account_key=key, client_ip=ip, succeeded=True))
            issued = self._create_session(conn, user.id, user.email, user.full_name, user.code, now)
        self.audit.record(
            AuditEventType.LOGIN_SUCCEEDED, AuditOutcome.SUCCESS, request=request,
            actor_user_id=user.id, actor_role=user.code,
        )  # fmt: skip
        return issued

    def _rate_limited_for(self, conn, key: str, ip: str | None, window_start: datetime, now: datetime) -> int | None:  # noqa: ANN001
        """Return seconds until the oldest counted failure leaves the window, or None if allowed."""
        # A success resets the per-account count. Anchored on the row id (not the timestamp), so failures
        # in the same second as the success are ordered correctly.
        last_success_id = conn.execute(
            select(func.max(LoginAttempt.id)).where(LoginAttempt.account_key == key, LoginAttempt.succeeded.is_(True))
        ).scalar() or 0
        window = timedelta(minutes=self.settings.login_failure_window_minutes)

        checks = [
            ((LoginAttempt.account_key == key) & (LoginAttempt.id > last_success_id), self.settings.login_max_failures_per_account)
        ]
        if ip:
            checks.append((LoginAttempt.client_ip == ip, self.settings.login_max_failures_per_ip))
        for condition, limit in checks:
            n, oldest = conn.execute(
                select(func.count(), func.min(LoginAttempt.attempted_at)).where(
                    condition, LoginAttempt.succeeded.is_(False), LoginAttempt.attempted_at >= window_start
                )
            ).one()
            if n >= limit:
                return max(1, int((oldest + window - now).total_seconds()))
        return None

    # ------------------------------------------------------------------ sessions

    def _create_session(self, conn, user_id: int, email: str, full_name: str, role: str, now: datetime) -> IssuedSession:  # noqa: ANN001
        token, csrf = new_token(), new_token()
        absolute = now + timedelta(hours=self.settings.session_absolute_timeout_hours)
        idle = min(now + timedelta(minutes=self.settings.session_idle_timeout_minutes), absolute)
        session_id = conn.execute(
            insert(AuthSession).values(
                token_hash=hash_token(token), csrf_token=csrf, user_id=user_id, created_at=now,
                last_seen_at=now, idle_expires_at=idle, absolute_expires_at=absolute,
            )  # fmt: skip
        ).inserted_primary_key[0]
        ctx = SessionContext(
            session_id=session_id, user_id=user_id, email=email, full_name=full_name, role=role,
            permissions=permissions_for(role), csrf_token=csrf, idle_expires_at=idle, absolute_expires_at=absolute,
        )  # fmt: skip
        return IssuedSession(token=token, context=ctx)

    def resolve(self, token: str, request: Request) -> SessionContext:
        """Validate a session cookie. Raises ApiError(401) with code session_expired or session_invalid."""
        now = self.clock.now()
        with self.engine.begin() as conn:
            s = conn.execute(
                select(
                    AuthSession.id, AuthSession.user_id, AuthSession.csrf_token, AuthSession.last_seen_at,
                    AuthSession.idle_expires_at, AuthSession.absolute_expires_at, AuthSession.revoked_at,
                    AuthSession.revoked_reason, User.email, User.full_name, User.is_active, Role.code,
                )  # fmt: skip
                .join(User, User.id == AuthSession.user_id)
                .join(Role, Role.id == User.role_id)
                .where(AuthSession.token_hash == hash_token(token))
            ).first()
            row = s
            if s is None:
                fail = ("session_invalid", "unknown_token", None, None)
            else:
                if s.revoked_at is not None:
                    fail = ("session_invalid", f"revoked_{s.revoked_reason}", s.user_id, row.code)
                elif now >= s.idle_expires_at or now >= s.absolute_expires_at:
                    which = "absolute_timeout" if now >= s.absolute_expires_at else "idle_timeout"
                    self._revoke(conn, s.id, SessionRevokeReason.EXPIRED, now)
                    fail = ("session_expired", which, s.user_id, row.code)
                elif not row.is_active:
                    self._revoke(conn, s.id, SessionRevokeReason.USER_INACTIVE, now)
                    fail = ("session_invalid", "user_inactive", s.user_id, row.code)
                elif not permissions_for(row.code):
                    fail = ("session_invalid", "role_not_approved", s.user_id, row.code)
                else:
                    fail = None
                    idle = s.idle_expires_at
                    if now - s.last_seen_at >= TOUCH_INTERVAL:
                        idle = min(now + timedelta(minutes=self.settings.session_idle_timeout_minutes), s.absolute_expires_at)
                        conn.execute(update(AuthSession).where(AuthSession.id == s.id).values(last_seen_at=now, idle_expires_at=idle))
                    ctx = SessionContext(
                        session_id=s.id, user_id=s.user_id, email=row.email, full_name=row.full_name, role=row.code,
                        permissions=permissions_for(row.code), csrf_token=s.csrf_token, idle_expires_at=idle,
                        absolute_expires_at=s.absolute_expires_at,
                    )  # fmt: skip
        if fail is None:
            return ctx
        code, reason, uid, role = fail
        event = AuditEventType.SESSION_EXPIRED if code == "session_expired" else AuditEventType.SESSION_INVALID
        self.audit.record(event, AuditOutcome.DENIED, request=request, actor_user_id=uid, actor_role=role, reason=reason)
        message = (
            "Your session has expired. Please sign in again."
            if code == "session_expired"
            else "Your session is no longer valid. Please sign in again."
        )
        raise ApiError(401, code, message, clear_session_cookie=True)

    @staticmethod
    def _revoke(conn, session_id: int, reason: SessionRevokeReason, now: datetime) -> int:  # noqa: ANN001
        return conn.execute(
            update(AuthSession)
            .where(AuthSession.id == session_id, AuthSession.revoked_at.is_(None))
            .values(revoked_at=now, revoked_reason=reason.value)
        ).rowcount

    def revoke_session(self, session_id: int, reason: SessionRevokeReason) -> None:
        with self.engine.begin() as conn:
            self._revoke(conn, session_id, reason, self.clock.now())

    def revoke_presented_token(self, token: str, reason: SessionRevokeReason) -> int | None:
        """Revoke the session behind a raw token (if active). Returns its user id."""
        with self.engine.begin() as conn:
            s = conn.execute(select(AuthSession.id, AuthSession.user_id).where(AuthSession.token_hash == hash_token(token))).first()
            if s is None:
                return None
            self._revoke(conn, s.id, reason, self.clock.now())
            return s.user_id

    def revoke_all_for_user(self, user_id: int, reason: SessionRevokeReason) -> int:
        with self.engine.begin() as conn:
            return conn.execute(
                update(AuthSession)
                .where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
                .values(revoked_at=self.clock.now(), revoked_reason=reason.value)
            ).rowcount
