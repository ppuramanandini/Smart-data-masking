"""dataset registry, PII scan summaries, staging rows; admin audit event types

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-29

Task 04 (Admin backend foundation). Additive only; no existing row is changed or removed:

1. New tables ``datasets``, ``dataset_pii_findings`` and ``dataset_staging_rows``, created EMPTY.
2. ``audit_events.event_type`` gains ``dataset_uploaded``, ``dataset_imported``, ``dataset_discarded``,
   ``policy_changed`` and ``user_updated`` (the column length is unchanged: the longest value is still
   ``login_rate_limited``).

Downgrade refuses if ``datasets`` holds rows or ``audit_events`` holds any of the new event types, unless
``-x allow_data_loss=true`` is given. With that flag it DELETES those audit rows (the narrowed CHECK
constraint could not be re-created otherwise) and drops the three tables. Rows already imported into
the business tables are never touched by this migration.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_TYPES_0003 = (
    "login_succeeded", "login_failed", "login_rate_limited", "logout", "session_expired", "session_invalid",
    "session_revoked", "access_denied", "csrf_rejected", "origin_rejected", "user_created", "password_set",
    "data_access",
)  # fmt: skip
NEW_EVENT_TYPES = ("dataset_uploaded", "dataset_imported", "dataset_discarded", "policy_changed", "user_updated")
EVENT_TYPES_0005 = (*EVENT_TYPES_0003, *NEW_EVENT_TYPES)
RESOURCES = ("customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes")
DATASET_STATUSES = ("validated", "rejected", "imported", "import_failed", "discarded")
VALIDATION_STATUSES = ("passed", "failed")
SCAN_STATUSES = ("completed", "failed", "not_run")
TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=max(map(len, values)))


def _check(table: str, column: str, values: Sequence[str]) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} IN ({_in_list(values)})", name=op.f(f"ck_{table}_{column}"))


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
    op.create_table(
        "datasets",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("resource", sa.String(length=64), nullable=False, comment="target business table (allowlisted)"),
        sa.Column("original_filename", sa.String(length=120), nullable=True, comment="sanitised basename as uploaded"),
        sa.Column("content_sha256", mysql.CHAR(length=64), nullable=False),
        sa.Column(
            "dedupe_key", mysql.CHAR(length=64), nullable=True,
            comment="sha256(resource:content) while active; NULL when rejected/discarded",
        ),  # fmt: skip
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False, comment="data rows (header excluded)"),
        sa.Column("column_count", sa.SmallInteger(), nullable=False),
        sa.Column("columns", sa.JSON(), nullable=True, comment="validated header names (target columns)"),
        sa.Column("status", _enum("status", DATASET_STATUSES), nullable=False),
        sa.Column("validation_status", _enum("validation_status", VALIDATION_STATUSES), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("errors", sa.JSON(), nullable=True, comment="first problems: row, column, code. Never cell values"),
        sa.Column("pii_scan_status", _enum("pii_scan_status", SCAN_STATUSES), nullable=False),
        sa.Column("pii_scanned_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("import_attempts", sa.SmallInteger(), nullable=False),
        sa.Column("imported_rows", sa.Integer(), nullable=True),
        sa.Column("imported_at", sa.DateTime(), nullable=True, comment="UTC"),
        sa.Column("imported_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("discarded_at", sa.DateTime(), nullable=True, comment="UTC"),
        *_timestamps(),
        sa.CheckConstraint(f"resource IN ({_in_list(RESOURCES)})", name=op.f("ck_datasets_resource_allowed")),
        sa.CheckConstraint(
            "size_bytes >= 0 AND row_count >= 0 AND column_count >= 0 AND error_count >= 0",
            name=op.f("ck_datasets_counts_non_negative"),
        ),
        _check("datasets", "status", DATASET_STATUSES),
        _check("datasets", "validation_status", VALIDATION_STATUSES),
        _check("datasets", "pii_scan_status", SCAN_STATUSES),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], name=op.f("fk_datasets_created_by_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["imported_by_user_id"], ["users.id"], name=op.f("fk_datasets_imported_by_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_datasets")),
        sa.UniqueConstraint("dedupe_key", name=op.f("uq_datasets_dedupe_key")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_datasets_content_sha256"), "datasets", ["content_sha256"])
    op.create_index(op.f("ix_datasets_created_by_user_id"), "datasets", ["created_by_user_id"])
    op.create_index(op.f("ix_datasets_imported_by_user_id"), "datasets", ["imported_by_user_id"])
    op.create_index(op.f("ix_datasets_status_created_at"), "datasets", ["status", "created_at"])
    op.create_index(op.f("ix_datasets_resource_created_at"), "datasets", ["resource", "created_at"])

    op.create_table(
        "dataset_pii_findings",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("column_name", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, comment="detector category, 'name' or 'personal_data'"),
        sa.Column("match_type", sa.String(length=16), nullable=False, comment="schema, validated or pattern"),
        sa.Column("sensitivity", sa.String(length=10), nullable=True, comment="column classification, if any"),
        sa.Column("rows_affected", sa.Integer(), nullable=False, comment="rows with at least one finding"),
        sa.Column("occurrences", sa.Integer(), nullable=False, comment="spans found (schema: rows with a value)"),
        sa.Column("requires_review", sa.Boolean(), server_default=sa.false(), nullable=False, comment="ambiguous pattern match"),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_dataset_pii_findings_dataset_id_datasets"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_pii_findings")),
        sa.UniqueConstraint(
            "dataset_id", "column_name", "category", "match_type",
            name=op.f("uq_dataset_pii_findings_dataset_id_column_name_category_match_type"),
        ),  # fmt: skip
        **TABLE_ARGS,
    )

    op.create_table(
        "dataset_staging_rows",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("dataset_id", sa.BigInteger(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False, comment="data row number in the file (1 = first)"),
        sa.Column("payload", sa.JSON(), nullable=False, comment="validated cell text by column; deleted on import or discard"),
        sa.ForeignKeyConstraint(
            ["dataset_id"], ["datasets.id"], name=op.f("fk_dataset_staging_rows_dataset_id_datasets"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_staging_rows")),
        sa.UniqueConstraint("dataset_id", "row_number", name=op.f("uq_dataset_staging_rows_dataset_id_row_number")),
        **TABLE_ARGS,
    )

    _replace_event_type_check(EVENT_TYPES_0005)


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    bind = op.get_bind()
    problems = []
    if bind.execute(sa.text("SELECT 1 FROM datasets LIMIT 1")).first() is not None:
        problems.append("datasets contains uploads")
    new_events = sa.text(f"SELECT 1 FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)}) LIMIT 1")
    if bind.execute(new_events).first() is not None:
        problems.append("audit_events contains Task 04 admin events")
    if problems:
        raise RuntimeError(
            "Refusing to downgrade: " + "; ".join(problems)
            + ". Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()  # read-only; runs before any change (MySQL DDL is not transactional)
    op.execute(sa.text(f"DELETE FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)})"))
    _replace_event_type_check(EVENT_TYPES_0003)
    op.drop_table("dataset_staging_rows")
    op.drop_table("dataset_pii_findings")
    op.drop_table("datasets")
