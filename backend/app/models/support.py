"""Customer Support workspace (Task 05, migration 0006).

* ``support_tasks``: work assigned to one support agent (call, email, follow-up, case) for one customer,
  optionally tied to a support ticket. Assigned by an administrator, or scheduled by the agent as a
  follow-up of their own task. ``title`` is short operational text; detected identifiers are replaced
  before it is stored (``app.privacy.detection.sanitize``).
* ``support_task_notes``: links a note (a row of the existing ``crm_notes`` table, so its text stays under
  the privacy policy for ``crm_notes.note_text``) to the task it was written for.
* ``notifications``: per-user, persisted messages built from references only (task, customer or request
  ids, table names, reason codes), never personal data. ``read_at`` NULL = unread.
* ``temporary_access_requests``: a support agent's request to see specific fields of one record for at
  most 30 minutes. Granted only after two approvals by two distinct approvers, neither of them the
  requester. The database enforces the parts it can (CHECK constraints below); the service enforces the
  rest inside a locked transaction (``app.services.access_requests``). Expiry is enforced on every read
  from ``expires_at``; ``status`` is updated to ``expired`` when the server next sees the row.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, CheckConstraint, DateTime, ForeignKey, Index, SmallInteger, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, TimestampMixin, str_enum
from app.models.enums import (
    AccessRequestStatus,
    ApprovalDecision,
    NotificationCategory,
    NotificationLink,
    SupportTaskStatus,
    SupportTaskType,
    TicketPriority,
)

MAX_GRANT_MINUTES = 30
# Datasets a temporary access request may name (the row must be in the requester's scope; see access_requests).
ACCESS_RESOURCES = ("customers", "transactions", "support_tickets", "crm_notes", "loans", "accounts", "fraud_alerts")  # loans: Task 06; last two: Task 07


class SupportTask(TimestampMixin, Base):
    __tablename__ = "support_tasks"
    __table_args__ = (
        Index(None, "assigned_to_user_id", "status", "due_at"),
        Index(None, "assigned_to_user_id", "customer_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    assigned_to_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("support_tickets.id", ondelete="SET NULL"), index=True)
    parent_task_id: Mapped[int | None] = mapped_column(
        ForeignKey("support_tasks.id", ondelete="SET NULL"), index=True, comment="the task this follow-up was scheduled from"
    )
    task_type: Mapped[SupportTaskType] = mapped_column(str_enum(SupportTaskType, "task_type"), nullable=False)
    status: Mapped[SupportTaskStatus] = mapped_column(str_enum(SupportTaskStatus, "status"), nullable=False)
    priority: Mapped[TicketPriority] = mapped_column(str_enum(TicketPriority, "priority"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, comment="sanitised: detected identifiers replaced")
    due_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)


class SupportTaskNote(Base):
    __tablename__ = "support_task_notes"
    __table_args__ = (UniqueConstraint("note_id"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("support_tasks.id", ondelete="CASCADE"), nullable=False, index=True)
    note_id: Mapped[int] = mapped_column(ForeignKey("crm_notes.id", ondelete="CASCADE"), nullable=False)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (Index(None, "user_id", "read_at"), Index(None, "user_id", "created_at"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    category: Mapped[NotificationCategory] = mapped_column(str_enum(NotificationCategory, "category"), nullable=False)
    message: Mapped[str] = mapped_column(String(255), nullable=False, comment="references and reason codes only")
    link_type: Mapped[NotificationLink] = mapped_column(str_enum(NotificationLink, "link_type"), nullable=False)
    link_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    read_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class TemporaryAccessRequest(TimestampMixin, Base):
    __tablename__ = "temporary_access_requests"
    __table_args__ = (
        CheckConstraint(f"resource IN ({', '.join(repr(r) for r in ACCESS_RESOURCES)})", name="resource_allowed"),
        CheckConstraint(f"requested_minutes BETWEEN 1 AND {MAX_GRANT_MINUTES}", name="minutes_range"),
        # Two distinct approvers, neither of them the requester. Written NULL-safe: a CHECK that evaluates to
        # UNKNOWN passes in SQL, so every comparison with a nullable column is guarded by IS NOT NULL.
        CheckConstraint("approver1_user_id IS NULL OR approver1_user_id <> requester_user_id", name="approver1_not_requester"),
        CheckConstraint("approver2_user_id IS NULL OR approver2_user_id <> requester_user_id", name="approver2_not_requester"),
        CheckConstraint("approver2_user_id IS NULL OR (approver1_user_id IS NOT NULL AND approver2_user_id <> approver1_user_id)", name="approvers_distinct"),
        # A grant needs both approvals and lasts at most 30 minutes.
        CheckConstraint(
            "granted_at IS NULL OR (approver1_decision IS NOT NULL AND approver1_decision = 'approve'"
            " AND approver2_decision IS NOT NULL AND approver2_decision = 'approve'"
            f" AND expires_at IS NOT NULL AND TIMESTAMPDIFF(SECOND, granted_at, expires_at) BETWEEN 1 AND {MAX_GRANT_MINUTES * 60})",
            name="grant_needs_two_approvals",
        ),
        CheckConstraint(
            "status NOT IN ('approved', 'expired') OR granted_at IS NOT NULL", name="approved_has_grant"
        ),
        Index(None, "requester_user_id", "status"),
        Index(None, "status", "created_at"),
        # Explicit name: the generated one would be 65 characters (MySQL allows 64).
        Index("ix_temporary_access_requests_requester_resource_record", "requester_user_id", "resource", "record_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    requester_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    resource: Mapped[str] = mapped_column(String(64), nullable=False)
    record_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fields: Mapped[list[Any]] = mapped_column(JSON, nullable=False, comment="catalog field names of the resource")
    reason: Mapped[str] = mapped_column(String(500), nullable=False, comment="sanitised: detected identifiers replaced")
    ticket_id: Mapped[int | None] = mapped_column(ForeignKey("support_tickets.id", ondelete="SET NULL"), index=True)
    # Task 08: the fraud investigation case the evidence is needed for (validated: the investigator's own case, same customer).
    fraud_case_id: Mapped[int | None] = mapped_column(ForeignKey("fraud_cases.id", ondelete="SET NULL"), index=True)
    requested_minutes: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[AccessRequestStatus] = mapped_column(str_enum(AccessRequestStatus, "status"), nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    approver1_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    approver1_decision: Mapped[ApprovalDecision | None] = mapped_column(str_enum(ApprovalDecision, "approver1_decision"))
    approver1_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    approver2_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), index=True)
    approver2_decision: Mapped[ApprovalDecision | None] = mapped_column(str_enum(ApprovalDecision, "approver2_decision"))
    approver2_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    decision_reason: Mapped[str | None] = mapped_column(String(255), comment="sanitised")
    granted_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    revoked_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
