"""analyst saved queries, query runs, exports; analyst notification and audit types; loans for temporary access

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-30

Task 06 (Data Analyst workspace). Additive only; no existing row is changed or removed:

1. New tables ``analyst_saved_queries``, ``analyst_query_runs`` and ``analyst_exports``, created EMPTY.
2. CHECK constraints widened (column lengths unchanged):
   * ``audit_events.event_type`` gains ``query_run``, ``query_saved``, ``data_export``, ``visualization``;
   * ``notifications.category`` gains ``query_result``, ``export``, ``inference_risk``, ``saved_query``, ``source_down``;
     ``notifications.link_type`` gains ``query_run``, ``saved_query``;
   * ``temporary_access_requests.resource`` gains ``loans`` (analysts may request loan fields).

Downgrade refuses if a new table holds rows or any row uses a new value, unless ``-x allow_data_loss=true`` is
given. With that flag it DELETES those audit events, notifications and loan access requests (the narrowed CHECK
constraints could not be re-created otherwise) and drops the three tables.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_TYPES_0006 = (
    "login_succeeded", "login_failed", "login_rate_limited", "logout", "session_expired", "session_invalid",
    "session_revoked", "access_denied", "csrf_rejected", "origin_rejected", "user_created", "password_set",
    "data_access", "dataset_uploaded", "dataset_imported", "dataset_discarded", "policy_changed", "user_updated",
    "task_assigned", "task_updated", "note_added", "followup_scheduled", "blind_check", "access_requested",
    "access_decided", "access_revoked", "access_expired", "ai_request",
)  # fmt: skip
NEW_EVENT_TYPES = ("query_run", "query_saved", "data_export", "visualization")
CATEGORIES_0006 = ("assignment", "case_update", "access_request", "access_decision", "access_expired", "blind_check", "denied")
NEW_CATEGORIES = ("query_result", "export", "inference_risk", "saved_query", "source_down")
LINKS_0006 = ("none", "task", "customer", "access_request")
NEW_LINKS = ("query_run", "saved_query")
ACCESS_RESOURCES_0006 = ("customers", "transactions", "support_tickets", "crm_notes")
NEW_TABLES = ("analyst_exports", "analyst_query_runs", "analyst_saved_queries")
MODES = ("sql", "natural_language", "saved")
RUN_STATUSES = ("succeeded", "denied", "failed")
FORMATS = ("csv", "xlsx")
EXPORT_STATUSES = ("completed", "denied", "failed")
TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=max(map(len, values)))


def _check(table: str, column: str, values: Sequence[str]) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} IN ({_in_list(values)})", name=op.f(f"ck_{table}_{column}"))


def _fk(table: str, column: str, target: str, ondelete: str | None = None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=op.f(f"fk_{table}_{column}_{target.split('.')[0]}"), ondelete=ondelete)


def _replace_check(table: str, name: str, expression: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, expression)


def _set_values(event_types: Sequence[str], categories: Sequence[str], links: Sequence[str], resources: Sequence[str]) -> None:
    _replace_check("audit_events", "ck_audit_events_event_type", f"event_type IN ({_in_list(event_types)})")
    _replace_check("notifications", "ck_notifications_category", f"category IN ({_in_list(categories)})")
    _replace_check("notifications", "ck_notifications_link_type", f"link_type IN ({_in_list(links)})")
    _replace_check("temporary_access_requests", "ck_temporary_access_requests_resource_allowed", f"resource IN ({_in_list(resources)})")


def upgrade() -> None:
    t = "analyst_saved_queries"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("owner_user_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True, comment="sanitised"),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("sql_text", sa.Text(), nullable=False, comment="canonical SQL rendered by the parser"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.Column("last_run_at", sa.DateTime(), nullable=True, comment="UTC"),
        _fk(t, "owner_user_id", "users.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyst_saved_queries")),
        sa.UniqueConstraint("owner_user_id", "name", name=op.f("uq_analyst_saved_queries_owner_user_id_name")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_analyst_saved_queries_owner_user_id"), t, ["owner_user_id"])

    t = "analyst_query_runs"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("saved_query_id", sa.BigInteger(), nullable=True),
        sa.Column("mode", _enum("mode", MODES), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("tables", sa.JSON(), nullable=False, comment="tables referenced (allowlisted names)"),
        sa.Column("sql_text", sa.Text(), nullable=False, comment="canonical SQL (success) or sanitised text (rejected)"),
        sa.Column("status", _enum("status", RUN_STATUSES), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True, comment="reason code; never values"),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("suppressed_groups", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.CheckConstraint("row_count >= 0 AND duration_ms >= 0 AND suppressed_groups >= 0", name=op.f("ck_analyst_query_runs_counts_non_negative")),
        _check(t, "mode", MODES),
        _check(t, "status", RUN_STATUSES),
        _fk(t, "user_id", "users.id", "CASCADE"),
        _fk(t, "saved_query_id", "analyst_saved_queries.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyst_query_runs")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_analyst_query_runs_saved_query_id"), t, ["saved_query_id"])
    op.create_index(op.f("ix_analyst_query_runs_user_id_created_at"), t, ["user_id", "created_at"])
    op.create_index(op.f("ix_analyst_query_runs_user_id_status"), t, ["user_id", "status"])

    t = "analyst_exports"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        sa.Column("format", _enum("format", FORMATS), nullable=False),
        sa.Column("status", _enum("status", EXPORT_STATUSES), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="UTC"),
        sa.CheckConstraint("row_count >= 0", name=op.f("ck_analyst_exports_row_count_non_negative")),
        _check(t, "format", FORMATS),
        _check(t, "status", EXPORT_STATUSES),
        _fk(t, "user_id", "users.id", "CASCADE"),
        _fk(t, "run_id", "analyst_query_runs.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_analyst_exports")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_analyst_exports_run_id"), t, ["run_id"])
    op.create_index(op.f("ix_analyst_exports_user_id_created_at"), t, ["user_id", "created_at"])

    _set_values((*EVENT_TYPES_0006, *NEW_EVENT_TYPES), (*CATEGORIES_0006, *NEW_CATEGORIES), (*LINKS_0006, *NEW_LINKS),
                (*ACCESS_RESOURCES_0006, "loans"))  # fmt: skip


def _new_value_rows() -> dict[str, sa.TextClause]:
    return {
        "audit_events contains Task 06 analyst events": sa.text(f"SELECT 1 FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)}) LIMIT 1"),
        "notifications contains Task 06 analyst notifications": sa.text(
            f"SELECT 1 FROM notifications WHERE category IN ({_in_list(NEW_CATEGORIES)}) OR link_type IN ({_in_list(NEW_LINKS)}) LIMIT 1"
        ),
        "temporary_access_requests contains loan requests": sa.text("SELECT 1 FROM temporary_access_requests WHERE resource = 'loans' LIMIT 1"),
    }


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    bind = op.get_bind()
    problems = [f"{t} contains rows" for t in NEW_TABLES if bind.execute(sa.text(f"SELECT 1 FROM {t} LIMIT 1")).first()]
    problems += [label for label, q in _new_value_rows().items() if bind.execute(q).first() is not None]
    if problems:
        raise RuntimeError(
            "Refusing to downgrade: " + "; ".join(problems)
            + ". Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()  # read-only; runs before any change (MySQL DDL is not transactional)
    op.execute(sa.text(f"DELETE FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)})"))
    op.execute(sa.text(f"DELETE FROM notifications WHERE category IN ({_in_list(NEW_CATEGORIES)}) OR link_type IN ({_in_list(NEW_LINKS)})"))
    op.execute(sa.text("DELETE FROM temporary_access_requests WHERE resource = 'loans'"))
    _set_values(EVENT_TYPES_0006, CATEGORIES_0006, LINKS_0006, ACCESS_RESOURCES_0006)
    for table in NEW_TABLES:
        op.drop_table(table)
