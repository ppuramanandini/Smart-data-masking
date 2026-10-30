"""support tasks, task notes, notifications, temporary access requests; support audit event types

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-30

Task 05 (Customer Support workspace). Additive only; no existing row is changed or removed:

1. New tables ``support_tasks``, ``support_task_notes``, ``notifications`` and
   ``temporary_access_requests``, created EMPTY. Notes themselves are rows of the existing ``crm_notes``
   table (unchanged); ``support_task_notes`` only links them to a task.
2. ``audit_events.event_type`` gains ten Task 05 event types (the column length is unchanged: the longest
   value is still 18 characters).

``temporary_access_requests`` carries CHECK constraints for the dual-approval rules MySQL can express:
approvers distinct from each other and from the requester, a grant only with two approvals, at most 30
minutes. (MySQL forbids CHECKs on columns with ON DELETE actions, so the user FKs there have none.)

Downgrade refuses if any new table holds rows or ``audit_events`` holds any of the new event types, unless
``-x allow_data_loss=true`` is given. With that flag it DELETES those audit rows (the narrowed CHECK
constraint could not be re-created otherwise) and drops the four tables. ``crm_notes`` is never touched.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_TYPES_0005 = (
    "login_succeeded", "login_failed", "login_rate_limited", "logout", "session_expired", "session_invalid",
    "session_revoked", "access_denied", "csrf_rejected", "origin_rejected", "user_created", "password_set",
    "data_access", "dataset_uploaded", "dataset_imported", "dataset_discarded", "policy_changed", "user_updated",
)  # fmt: skip
NEW_EVENT_TYPES = (
    "task_assigned", "task_updated", "note_added", "followup_scheduled", "blind_check", "access_requested",
    "access_decided", "access_revoked", "access_expired", "ai_request",
)  # fmt: skip
EVENT_TYPES_0006 = (*EVENT_TYPES_0005, *NEW_EVENT_TYPES)
NEW_TABLES = ("temporary_access_requests", "notifications", "support_task_notes", "support_tasks")

TASK_TYPES = ("call", "email", "follow_up", "case")
TASK_STATUSES = ("new", "pending", "in_progress", "completed")
PRIORITIES = ("low", "medium", "high", "urgent")
CATEGORIES = ("assignment", "case_update", "access_request", "access_decision", "access_expired", "blind_check", "denied")
LINK_TYPES = ("none", "task", "customer", "access_request")
REQUEST_STATUSES = ("pending", "approved", "rejected", "expired", "revoked")
DECISIONS = ("approve", "reject")
ACCESS_RESOURCES = ("customers", "transactions", "support_tickets", "crm_notes")
TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=max(map(len, values)))


def _check(table: str, column: str, values: Sequence[str]) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} IN ({_in_list(values)})", name=op.f(f"ck_{table}_{column}"))


def _fk(table: str, column: str, target: str, ondelete: str | None = None) -> sa.ForeignKeyConstraint:
    ref = target.split(".")[0]
    return sa.ForeignKeyConstraint([column], [target], name=op.f(f"fk_{table}_{column}_{ref}"), ondelete=ondelete)


def _replace_event_type_check(values: Sequence[str]) -> None:
    op.drop_constraint(op.f("ck_audit_events_event_type"), "audit_events", type_="check")
    op.create_check_constraint(op.f("ck_audit_events_event_type"), "audit_events", f"event_type IN ({_in_list(values)})")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False, comment="UTC"),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
            nullable=False, comment="UTC",
        ),  # fmt: skip
    ]


def upgrade() -> None:
    t = "support_tasks"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("assigned_to_user_id", sa.BigInteger(), nullable=False),
        sa.Column("ticket_id", sa.BigInteger(), nullable=True),
        sa.Column("parent_task_id", sa.BigInteger(), nullable=True, comment="the task this follow-up was scheduled from"),
        sa.Column("task_type", _enum("task_type", TASK_TYPES), nullable=False),
        sa.Column("status", _enum("status", TASK_STATUSES), nullable=False),
        sa.Column("priority", _enum("priority", PRIORITIES), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False, comment="sanitised: detected identifiers replaced"),
        sa.Column("due_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("completed_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        *_timestamps(),
        _check(t, "task_type", TASK_TYPES),
        _check(t, "status", TASK_STATUSES),
        _check(t, "priority", PRIORITIES),
        _fk(t, "customer_id", "customers.id", "RESTRICT"),
        _fk(t, "assigned_to_user_id", "users.id", "RESTRICT"),
        _fk(t, "ticket_id", "support_tickets.id", "SET NULL"),
        _fk(t, "parent_task_id", "support_tasks.id", "SET NULL"),
        _fk(t, "created_by_user_id", "users.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_tasks")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_support_tasks_customer_id"), t, ["customer_id"])
    op.create_index(op.f("ix_support_tasks_ticket_id"), t, ["ticket_id"])
    op.create_index(op.f("ix_support_tasks_parent_task_id"), t, ["parent_task_id"])
    op.create_index(op.f("ix_support_tasks_created_by_user_id"), t, ["created_by_user_id"])
    op.create_index(op.f("ix_support_tasks_assigned_to_user_id_status_due_at"), t, ["assigned_to_user_id", "status", "due_at"])
    op.create_index(op.f("ix_support_tasks_assigned_to_user_id_customer_id"), t, ["assigned_to_user_id", "customer_id"])

    t = "support_task_notes"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("task_id", sa.BigInteger(), nullable=False),
        sa.Column("note_id", sa.BigInteger(), nullable=False),
        _fk(t, "task_id", "support_tasks.id", "CASCADE"),
        _fk(t, "note_id", "crm_notes.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_support_task_notes")),
        sa.UniqueConstraint("note_id", name=op.f("uq_support_task_notes_note_id")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_support_task_notes_task_id"), t, ["task_id"])

    t = "notifications"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("category", _enum("category", CATEGORIES), nullable=False),
        sa.Column("message", sa.String(length=255), nullable=False, comment="references and reason codes only"),
        sa.Column("link_type", _enum("link_type", LINK_TYPES), nullable=False),
        sa.Column("link_id", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("read_at", sa.DateTime(), nullable=True, comment="UTC"),
        _check(t, "category", CATEGORIES),
        _check(t, "link_type", LINK_TYPES),
        _fk(t, "user_id", "users.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_notifications_user_id_read_at"), t, ["user_id", "read_at"])
    op.create_index(op.f("ix_notifications_user_id_created_at"), t, ["user_id", "created_at"])

    t = "temporary_access_requests"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("requester_user_id", sa.BigInteger(), nullable=False),
        sa.Column("resource", sa.String(length=64), nullable=False),
        sa.Column("record_id", sa.BigInteger(), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False, comment="catalog field names of the resource"),
        sa.Column("reason", sa.String(length=500), nullable=False, comment="sanitised: detected identifiers replaced"),
        sa.Column("ticket_id", sa.BigInteger(), nullable=True),
        sa.Column("requested_minutes", sa.SmallInteger(), nullable=False),
        sa.Column("status", _enum("status", REQUEST_STATUSES), nullable=False),
        sa.Column("requested_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("approver1_user_id", sa.BigInteger(), nullable=True),
        sa.Column("approver1_decision", _enum("approver1_decision", DECISIONS), nullable=True),
        sa.Column("approver1_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("approver2_user_id", sa.BigInteger(), nullable=True),
        sa.Column("approver2_decision", _enum("approver2_decision", DECISIONS), nullable=True),
        sa.Column("approver2_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("decision_reason", sa.String(length=255), nullable=True, comment="sanitised"),
        sa.Column("granted_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("expires_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("revoked_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("revoked_by_user_id", sa.BigInteger(), nullable=True),
        *_timestamps(),
        sa.CheckConstraint(f"resource IN ({_in_list(ACCESS_RESOURCES)})", name=op.f("ck_temporary_access_requests_resource_allowed")),
        sa.CheckConstraint("requested_minutes BETWEEN 1 AND 30", name=op.f("ck_temporary_access_requests_minutes_range")),
        sa.CheckConstraint(
            "approver1_user_id IS NULL OR approver1_user_id <> requester_user_id",
            name=op.f("ck_temporary_access_requests_approver1_not_requester"),
        ),
        sa.CheckConstraint(
            "approver2_user_id IS NULL OR approver2_user_id <> requester_user_id",
            name=op.f("ck_temporary_access_requests_approver2_not_requester"),
        ),
        sa.CheckConstraint(
            "approver2_user_id IS NULL OR (approver1_user_id IS NOT NULL AND approver2_user_id <> approver1_user_id)",
            name=op.f("ck_temporary_access_requests_approvers_distinct"),
        ),
        sa.CheckConstraint(
            "granted_at IS NULL OR (approver1_decision IS NOT NULL AND approver1_decision = 'approve'"
            " AND approver2_decision IS NOT NULL AND approver2_decision = 'approve'"
            " AND expires_at IS NOT NULL AND TIMESTAMPDIFF(SECOND, granted_at, expires_at) BETWEEN 1 AND 1800)",
            name=op.f("ck_temporary_access_requests_grant_needs_two_approvals"),
        ),
        sa.CheckConstraint(
            "status NOT IN ('approved', 'expired') OR granted_at IS NOT NULL",
            name=op.f("ck_temporary_access_requests_approved_has_grant"),
        ),
        _check(t, "status", REQUEST_STATUSES),
        _check(t, "approver1_decision", DECISIONS),
        _check(t, "approver2_decision", DECISIONS),
        _fk(t, "requester_user_id", "users.id"),
        _fk(t, "approver1_user_id", "users.id"),
        _fk(t, "approver2_user_id", "users.id"),
        _fk(t, "ticket_id", "support_tickets.id", "SET NULL"),
        _fk(t, "revoked_by_user_id", "users.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_temporary_access_requests")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_temporary_access_requests_approver1_user_id"), t, ["approver1_user_id"])
    op.create_index(op.f("ix_temporary_access_requests_approver2_user_id"), t, ["approver2_user_id"])
    op.create_index(op.f("ix_temporary_access_requests_ticket_id"), t, ["ticket_id"])
    op.create_index(op.f("ix_temporary_access_requests_revoked_by_user_id"), t, ["revoked_by_user_id"])
    op.create_index(op.f("ix_temporary_access_requests_requester_user_id_status"), t, ["requester_user_id", "status"])
    op.create_index(op.f("ix_temporary_access_requests_status_created_at"), t, ["status", "created_at"])
    op.create_index(
        op.f("ix_temporary_access_requests_requester_resource_record"), t,
        ["requester_user_id", "resource", "record_id"],
    )  # fmt: skip

    _replace_event_type_check(EVENT_TYPES_0006)


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    bind = op.get_bind()
    problems = [f"{t} contains rows" for t in NEW_TABLES if bind.execute(sa.text(f"SELECT 1 FROM {t} LIMIT 1")).first()]
    new_events = sa.text(f"SELECT 1 FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)}) LIMIT 1")
    if bind.execute(new_events).first() is not None:
        problems.append("audit_events contains Task 05 support events")
    if problems:
        raise RuntimeError(
            "Refusing to downgrade: " + "; ".join(problems)
            + ". Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()  # read-only; runs before any change (MySQL DDL is not transactional)
    op.execute(sa.text(f"DELETE FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)})"))
    _replace_event_type_check(EVENT_TYPES_0005)
    for table in NEW_TABLES:
        op.drop_table(table)
