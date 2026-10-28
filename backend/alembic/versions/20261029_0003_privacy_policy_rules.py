"""privacy policy rules; data-access audit events

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-29

Task 02 (deterministic privacy engine). Additive only; no existing row is changed or removed:

1. New table ``privacy_policy_rules``, created EMPTY. No rules are seeded: with no rows the privacy
   engine denies every protected field (default deny). Policy administration is a later task.
2. ``audit_events`` gains three nullable columns (``resource``, ``operation``, ``record_id``) and the
   event type ``data_access``. Existing rows get NULL in the new columns.

Downgrade refuses if ``privacy_policy_rules`` holds rows or ``audit_events`` holds ``data_access``
events, unless ``-x allow_data_loss=true`` is given. With that flag it DELETES those audit rows (the
narrowed CHECK constraint could not be re-created otherwise) and drops the rules table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_TYPES_0002 = (
    "login_succeeded", "login_failed", "login_rate_limited", "logout", "session_expired", "session_invalid",
    "session_revoked", "access_denied", "csrf_rejected", "origin_rejected", "user_created", "password_set",
)  # fmt: skip
EVENT_TYPES_0003 = (*EVENT_TYPES_0002, "data_access")
ROLE_CODES = ("admin", "support", "analyst", "fraud", "loan")
OPERATIONS = ("read", "export")
EFFECTS = ("allow", "deny")
STRATEGIES = ("none", "full", "partial", "email", "phone", "account", "name", "redact")


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=max(map(len, values)))


def _replace_event_type_check(values: Sequence[str]) -> None:
    op.drop_constraint(op.f("ck_audit_events_event_type"), "audit_events", type_="check")
    op.create_check_constraint(op.f("ck_audit_events_event_type"), "audit_events", f"event_type IN ({_in_list(values)})")


def upgrade() -> None:
    op.create_table(
        "privacy_policy_rules",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("role_code", _enum("role_code", ROLE_CODES), nullable=False),
        sa.Column("resource", sa.String(length=64), nullable=False, comment="dataset, e.g. customers"),
        sa.Column("field_name", sa.String(length=64), nullable=False, comment="column of the resource"),
        sa.Column("operation", _enum("operation", OPERATIONS), nullable=False),
        sa.Column("effect", _enum("effect", EFFECTS), nullable=False),
        sa.Column("strategy", _enum("strategy", STRATEGIES), nullable=True, comment="required for allow, must be NULL for deny"),
        sa.Column("reveal_first", sa.SmallInteger(), nullable=True, comment="characters revealed at the start"),
        sa.Column("reveal_last", sa.SmallInteger(), nullable=True, comment="characters revealed at the end"),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True, comment="why the rule exists; never data values"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False, comment="UTC"),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
            nullable=False, comment="UTC",
        ),  # fmt: skip
        sa.CheckConstraint(f"role_code IN ({_in_list(ROLE_CODES)})", name=op.f("ck_privacy_policy_rules_role_code")),
        sa.CheckConstraint(f"operation IN ({_in_list(OPERATIONS)})", name=op.f("ck_privacy_policy_rules_operation")),
        sa.CheckConstraint(f"effect IN ({_in_list(EFFECTS)})", name=op.f("ck_privacy_policy_rules_effect")),
        sa.CheckConstraint(f"strategy IN ({_in_list(STRATEGIES)})", name=op.f("ck_privacy_policy_rules_strategy")),
        sa.CheckConstraint(
            "(effect = 'deny' AND strategy IS NULL AND reveal_first IS NULL AND reveal_last IS NULL)"
            " OR (effect = 'allow' AND strategy IS NOT NULL)",
            name=op.f("ck_privacy_policy_rules_effect_strategy_consistent"),
        ),
        sa.CheckConstraint("reveal_first IS NULL OR reveal_first BETWEEN 0 AND 4", name=op.f("ck_privacy_policy_rules_reveal_first_range")),
        sa.CheckConstraint("reveal_last IS NULL OR reveal_last BETWEEN 0 AND 4", name=op.f("ck_privacy_policy_rules_reveal_last_range")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_privacy_policy_rules")),
        sa.UniqueConstraint(
            "role_code", "resource", "field_name", "operation",
            name=op.f("uq_privacy_policy_rules_role_code_resource_field_name_operation"),
        ),  # fmt: skip
        mysql_charset="utf8mb4",
        mysql_collate="utf8mb4_0900_ai_ci",
        mysql_engine="InnoDB",
    )

    op.add_column("audit_events", sa.Column("resource", sa.String(length=64), nullable=True, comment="dataset of a data_access event"))
    op.add_column("audit_events", sa.Column("operation", sa.String(length=16), nullable=True, comment="privacy operation (read, export)"))
    op.add_column("audit_events", sa.Column("record_id", sa.String(length=64), nullable=True, comment="internal record id; never personal data"))
    _replace_event_type_check(EVENT_TYPES_0003)


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    bind = op.get_bind()
    problems = []
    if bind.execute(sa.text("SELECT 1 FROM privacy_policy_rules LIMIT 1")).first() is not None:
        problems.append("privacy_policy_rules contains rules")
    if bind.execute(sa.text("SELECT 1 FROM audit_events WHERE event_type = 'data_access' LIMIT 1")).first() is not None:
        problems.append("audit_events contains data_access events")
    if problems:
        raise RuntimeError(
            "Refusing to downgrade: " + "; ".join(problems)
            + ". Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()  # read-only; runs before any change (MySQL DDL is not transactional)
    op.execute(sa.text("DELETE FROM audit_events WHERE event_type = 'data_access'"))
    _replace_event_type_check(EVENT_TYPES_0002)
    op.drop_column("audit_events", "record_id")
    op.drop_column("audit_events", "operation")
    op.drop_column("audit_events", "resource")
    op.drop_table("privacy_policy_rules")
