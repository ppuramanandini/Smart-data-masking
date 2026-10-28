"""auth sessions, login attempts, security audit events; narrow roles to the five approved roles

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-29

Drafted with ``alembic revision --autogenerate`` and then rewritten by hand:

1. New tables ``auth_sessions``, ``login_attempts``, ``audit_events``. Each enum column gets exactly one
   CHECK named ``ck_<table>_<column>`` (MySQL CHECK names are unique per database).
2. Roles: the approved set is admin, support, analyst, fraud, loan. The prototype roles
   ``compliance`` and ``dba`` are retired:
     * if any user holding a retired role HAS A PASSWORD, the upgrade STOPS (nothing is changed);
     * users holding a retired role with NO password (placeholder accounts that could never sign in,
       e.g. from the synthetic seed) are deleted. Business rows that referenced them keep their data;
       their staff reference becomes NULL through the existing ``ON DELETE SET NULL`` foreign keys;
     * the two role rows are deleted and ``ck_roles_code`` is narrowed to the five codes;
     * any missing approved role row is inserted (roles are reference data, provisioned here).
3. ``users.password_hash`` comment updated (no data change).

Downgrade drops the three new tables (refusing if they hold rows unless ``-x allow_data_loss=true``),
widens ``ck_roles_code`` again and re-inserts the two retired role rows. Deleted placeholder users are
not recreated.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APPROVED_ROLES = [
    ("admin", "Administrator", "Privacy controls, policies, scanner, audit and approvals."),
    ("support", "Customer Support Agent", "CRM, tickets, masked profiles, free-text PII masking."),
    ("analyst", "Data Analyst", "Natural-language queries on masked data, inference firewall."),
    ("fraud", "Fraud Investigator", "Cases, suspicious transactions, timelines, linked customers."),
    ("loan", "Loan / Credit Officer", "Applications, repayment history, masked identifiers."),
]
RETIRED_ROLES = [
    ("compliance", "Compliance Officer", "Retired in migration 0002 (restored by downgrade)."),
    ("dba", "Database Administrator", "Retired in migration 0002 (restored by downgrade)."),
]
NEW_TABLES = ("auth_sessions", "audit_events", "login_attempts")


def _in_list(codes: list[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _ensure_roles(rows: list[tuple[str, str, str]]) -> None:
    """Insert any missing role rows; existing rows are left untouched (works in offline --sql mode too)."""
    for code, name, description in rows:
        op.execute(
            sa.text(
                "INSERT INTO roles (code, name, description) VALUES (:code, :name, :description) "
                "ON DUPLICATE KEY UPDATE code = code"
            ).bindparams(code=code, name=name, description=description)
        )


def _check_retired_roles_safe() -> None:
    """Read-only pre-flight. Runs before ANY change because MySQL DDL is not transactional."""
    bind = op.get_bind()
    retired = _in_list([c for c, _, _ in RETIRED_ROLES])
    with_password = bind.execute(
        sa.text(
            "SELECT COUNT(*) FROM users u JOIN roles r ON r.id = u.role_id "
            f"WHERE r.code IN ({retired}) AND u.password_hash IS NOT NULL"
        )
    ).scalar_one()
    if with_password:
        raise RuntimeError(
            f"Refusing to retire the 'compliance'/'dba' roles: {with_password} user(s) holding them have a "
            "password set. Move those users to an approved role (admin, support, analyst, fraud, loan) "
            "or remove them deliberately, then re-run the migration. Nothing was changed."
        )


def _retire_roles() -> None:
    bind = op.get_bind()
    retired = _in_list([c for c, _, _ in RETIRED_ROLES])
    placeholders = bind.execute(
        sa.text(f"SELECT COUNT(*) FROM users u JOIN roles r ON r.id = u.role_id WHERE r.code IN ({retired})")
    ).scalar_one()
    if placeholders:
        context.config.print_stdout(
            f"  migration 0002: removing {placeholders} password-less placeholder user(s) with retired roles"
        )
        bind.execute(
            sa.text(f"DELETE u FROM users u JOIN roles r ON r.id = u.role_id WHERE r.code IN ({retired})")
        )
    bind.execute(sa.text(f"DELETE FROM roles WHERE code IN ({retired})"))


def upgrade() -> None:
    # MySQL commits implicitly before every DDL statement, so a failure part-way through cannot be rolled
    # back. All refusal checks therefore run first, read-only, before anything is modified.
    if not context.is_offline_mode():
        _check_retired_roles_safe()
        _retire_roles()
    else:
        op.execute(sa.text(f"DELETE FROM roles WHERE code IN ({_in_list([c for c, _, _ in RETIRED_ROLES])})"))
    op.drop_constraint(op.f("ck_roles_code"), "roles", type_="check")
    op.create_check_constraint(op.f("ck_roles_code"), "roles", f"code IN ({_in_list([c for c, _, _ in APPROVED_ROLES])})")
    _ensure_roles(APPROVED_ROLES)

    op.alter_column(
        "users",
        "password_hash",
        existing_type=mysql.VARCHAR(length=255),
        comment="Argon2id hash. NULL = cannot sign in. Never plaintext.",
        existing_comment="NULL = cannot log in. Authentication is not implemented yet.",
        existing_nullable=True,
    )

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("token_hash", mysql.CHAR(length=64), nullable=False, comment="SHA-256 of the session token; the token itself is never stored"),
        sa.Column("csrf_token", sa.String(length=64), nullable=False, comment="per-session CSRF token"),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("idle_expires_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("absolute_expires_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("revoked_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column(
            "revoked_reason",
            sa.Enum("logout", "expired", "rotated", "admin_revoked", "password_changed", "user_inactive",
                    name="revoked_reason", native_enum=False, create_constraint=False, length=16),
            nullable=True,
        ),  # fmt: skip
        sa.CheckConstraint(
            "revoked_reason IN ('logout', 'expired', 'rotated', 'admin_revoked', 'password_changed', 'user_inactive')",
            name=op.f("ck_auth_sessions_revoked_reason"),
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_auth_sessions_user_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_auth_sessions_token_hash")),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_auth_sessions_user_id_revoked_at"), "auth_sessions", ["user_id", "revoked_at"], unique=False)

    op.create_table(
        "login_attempts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("attempted_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("account_key", mysql.CHAR(length=64), nullable=False, comment="SHA-256 of normalised email"),
        sa.Column("client_ip", sa.String(length=45), nullable=True, comment="personal data; purged after 24 h"),
        sa.Column("succeeded", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_login_attempts")),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_login_attempts_account_key_attempted_at"), "login_attempts", ["account_key", "attempted_at"], unique=False)
    op.create_index(op.f("ix_login_attempts_attempted_at"), "login_attempts", ["attempted_at"], unique=False)
    op.create_index(op.f("ix_login_attempts_client_ip_attempted_at"), "login_attempts", ["client_ip", "attempted_at"], unique=False)

    event_types = (
        "login_succeeded", "login_failed", "login_rate_limited", "logout", "session_expired", "session_invalid",
        "session_revoked", "access_denied", "csrf_rejected", "origin_rejected", "user_created", "password_set",
    )  # fmt: skip
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("event_type", sa.Enum(*event_types, name="event_type", native_enum=False, create_constraint=False, length=18), nullable=False),
        sa.Column("outcome", sa.Enum("success", "failure", "denied", name="outcome", native_enum=False, create_constraint=False, length=7), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True, comment="NULL when the actor is unknown"),
        sa.Column("actor_role", sa.String(length=20), nullable=True, comment="role at the time of the event"),
        sa.Column("target_user_id", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.String(length=64), nullable=True, comment="machine-readable reason code"),
        sa.Column("permission", sa.String(length=64), nullable=True, comment="permission required, for denials"),
        sa.Column("request_id", sa.String(length=64), nullable=True, comment="X-Request-ID correlation id"),
        sa.Column("http_method", sa.String(length=10), nullable=True),
        sa.Column("path", sa.String(length=255), nullable=True, comment="URL path only; never the query string"),
        sa.CheckConstraint(f"event_type IN ({_in_list(list(event_types))})", name=op.f("ck_audit_events_event_type")),
        sa.CheckConstraint("outcome IN ('success', 'failure', 'denied')", name=op.f("ck_audit_events_outcome")),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], name=op.f("fk_audit_events_actor_user_id_users"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.id"], name=op.f("fk_audit_events_target_user_id_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )
    op.create_index(op.f("ix_audit_events_actor_user_id"), "audit_events", ["actor_user_id"], unique=False)
    op.create_index(op.f("ix_audit_events_event_type_occurred_at"), "audit_events", ["event_type", "occurred_at"], unique=False)
    op.create_index(op.f("ix_audit_events_occurred_at"), "audit_events", ["occurred_at"], unique=False)
    op.create_index(op.f("ix_audit_events_request_id"), "audit_events", ["request_id"], unique=False)
    op.create_index(op.f("ix_audit_events_target_user_id"), "audit_events", ["target_user_id"], unique=False)


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    bind = op.get_bind()
    non_empty = [t for t in NEW_TABLES if bind.execute(sa.text(f"SELECT 1 FROM `{t}` LIMIT 1")).first() is not None]
    if non_empty:
        raise RuntimeError(
            "Refusing to downgrade: these tables contain data: " + ", ".join(non_empty)
            + ". Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()
    # Dropping a table drops its indexes (MySQL rejects dropping FK-backing indexes on their own, error 1553).
    op.drop_table("auth_sessions")
    op.drop_table("audit_events")
    op.drop_table("login_attempts")
    op.alter_column(
        "users",
        "password_hash",
        existing_type=mysql.VARCHAR(length=255),
        comment="NULL = cannot log in. Authentication is not implemented yet.",
        existing_comment="Argon2id hash. NULL = cannot sign in. Never plaintext.",
        existing_nullable=True,
    )
    op.drop_constraint(op.f("ck_roles_code"), "roles", type_="check")
    all_codes = [c for c, _, _ in APPROVED_ROLES + RETIRED_ROLES]
    op.create_check_constraint(op.f("ck_roles_code"), "roles", f"code IN ({_in_list(all_codes)})")
    _ensure_roles(RETIRED_ROLES)
