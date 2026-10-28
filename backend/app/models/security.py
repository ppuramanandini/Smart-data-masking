"""Authentication sessions, login-attempt records (rate limiting) and the security audit log (Task 01C).

Design notes
------------
* ``auth_sessions`` stores only a SHA-256 *hash* of each opaque session token. A copy of this table
  therefore cannot be replayed as live cookies. The CSRF token is stored as-is: it is useless without
  the HttpOnly session cookie.
* ``login_attempts`` exists only for failed-login rate limiting. It stores a SHA-256 of the normalised
  email (never the raw value typed into the form) and the client IP. Rows older than 24 h are purged
  during login.
* ``audit_events`` is append-only **in application code**: the app only ever INSERTs, and the ORM
  refuses UPDATE/DELETE of ``AuditEvent`` objects (see ``_forbid_audit_mutation``). It is NOT
  tamper-proof at the database level. Any MySQL account with UPDATE/DELETE on the table (including
  ``nishjay_app``, which has ALL PRIVILEGES) can alter rows. See PROJECT_STATUS.md for optional hardening.
  No passwords, session tokens, CSRF tokens, cookie values or request bodies are ever written to it.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, String, event
from sqlalchemy.dialects.mysql import CHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, str_enum
from app.models.enums import AuditEventType, AuditOutcome, SessionRevokeReason


class AuthSession(Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (Index(None, "user_id", "revoked_at"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(
        CHAR(64), unique=True, nullable=False, comment="SHA-256 of the session token; the token itself is never stored"
    )
    csrf_token: Mapped[str] = mapped_column(String(64), nullable=False, comment="per-session CSRF token")
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    idle_expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    absolute_expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    revoked_reason: Mapped[SessionRevokeReason | None] = mapped_column(
        str_enum(SessionRevokeReason, "revoked_reason")
    )


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    __table_args__ = (
        Index(None, "account_key", "attempted_at"),
        Index(None, "client_ip", "attempted_at"),
        Index(None, "attempted_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    attempted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    account_key: Mapped[str] = mapped_column(CHAR(64), nullable=False, comment="SHA-256 of normalised email")
    client_ip: Mapped[str | None] = mapped_column(String(45), comment="personal data; purged after 24 h")
    succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index(None, "occurred_at"), Index(None, "event_type", "occurred_at"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    event_type: Mapped[AuditEventType] = mapped_column(str_enum(AuditEventType, "event_type"), nullable=False)
    outcome: Mapped[AuditOutcome] = mapped_column(str_enum(AuditOutcome, "outcome"), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True, comment="NULL when the actor is unknown"
    )
    actor_role: Mapped[str | None] = mapped_column(String(20), comment="role at the time of the event")
    target_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    reason: Mapped[str | None] = mapped_column(String(64), comment="machine-readable reason code")
    permission: Mapped[str | None] = mapped_column(String(64), comment="permission required, for denials")
    request_id: Mapped[str | None] = mapped_column(String(64), index=True, comment="X-Request-ID correlation id")
    http_method: Mapped[str | None] = mapped_column(String(10))
    path: Mapped[str | None] = mapped_column(String(255), comment="URL path only; never the query string")
    # Task 02 (migration 0003): data-access decisions of the privacy engine. Identifiers only, never values.
    resource: Mapped[str | None] = mapped_column(String(64), comment="dataset of a data_access event")
    operation: Mapped[str | None] = mapped_column(String(16), comment="privacy operation (read, export)")
    record_id: Mapped[str | None] = mapped_column(String(64), comment="internal record id; never personal data")


@event.listens_for(AuditEvent, "before_update")
@event.listens_for(AuditEvent, "before_delete")
def _forbid_audit_mutation(*_: object) -> None:
    raise PermissionError("audit_events is append-only in this application: UPDATE/DELETE are not allowed")
