"""fraud investigation cases, executions, events, checks, batches, resolutions; knowledge base documents and chunks

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-31

Task 08 (Fraud Investigator workspace). Additive only; no existing row is changed or removed:

1. New tables, created EMPTY: ``fraud_cases``, ``fraud_case_events``, ``investigation_batches``,
   ``investigation_executions``, ``investigation_events``, ``investigation_checks``, ``investigation_batch_items``,
   ``fraud_case_resolutions``, ``knowledge_documents``, ``knowledge_files``, ``knowledge_chunks``.
2. ``temporary_access_requests`` gains a nullable ``fraud_case_id`` (FK, ON DELETE SET NULL).
3. CHECK constraints widened (column lengths unchanged):
   * ``audit_events.event_type`` gains ``case_updated``, ``investigation_run``, ``batch_run``, ``knowledge_document``,
     ``knowledge_search``;
   * ``notifications.category`` gains ``fraud_case``, ``investigation``, ``batch``, ``knowledge``;
     ``notifications.link_type`` gains ``fraud_case``, ``execution``, ``batch``, ``document``.

Downgrade refuses if a new table holds rows, a request names a fraud case, or any row uses a new value, unless
``-x allow_data_loss=true`` is given. With that flag it DELETES those audit events and notifications (the narrowed
CHECK constraints could not be re-created otherwise), drops the column and the new tables.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENT_TYPES_0008 = (
    "login_succeeded", "login_failed", "login_rate_limited", "logout", "session_expired", "session_invalid",
    "session_revoked", "access_denied", "csrf_rejected", "origin_rejected", "user_created", "password_set",
    "data_access", "dataset_uploaded", "dataset_imported", "dataset_discarded", "policy_changed", "user_updated",
    "task_assigned", "task_updated", "note_added", "followup_scheduled", "blind_check", "access_requested",
    "access_decided", "access_revoked", "access_expired", "ai_request", "query_run", "query_saved", "data_export",
    "visualization",
)  # fmt: skip
NEW_EVENT_TYPES = ("case_updated", "investigation_run", "batch_run", "knowledge_document", "knowledge_search")
CATEGORIES_0008 = (
    "assignment", "case_update", "access_request", "access_decision", "access_expired", "blind_check", "denied",
    "query_result", "export", "inference_risk", "saved_query", "source_down",
)  # fmt: skip
NEW_CATEGORIES = ("fraud_case", "investigation", "batch", "knowledge")
LINKS_0008 = ("none", "task", "customer", "access_request", "query_run", "saved_query")
NEW_LINKS = ("fraud_case", "execution", "batch", "document")
NEW_TABLES = (  # drop order (children first)
    "knowledge_chunks", "knowledge_files", "knowledge_documents", "fraud_case_resolutions", "investigation_batch_items",
    "investigation_checks", "investigation_events", "investigation_executions", "investigation_batches",
    "fraud_case_events", "fraud_cases",
)  # fmt: skip
SEVERITY = ("low", "medium", "high", "critical")
CASE_STATUS = ("open", "queued", "running", "awaiting_evidence", "human_review", "escalated", "agent_resolved", "failed", "closed")
EXEC_STATUS = ("queued", "running", "completed", "failed", "cancelled")
EXEC_OUTCOME = ("agent_resolved", "human_review", "awaiting_evidence", "escalated", "failed")
BATCH_STATUS = ("running", "paused", "completed", "cancelled")
ITEM_STATUS = ("pending", "running", "done", "skipped", "cancelled")
CHECK_RESULT = ("pass", "flag", "not_applicable", "evidence_unavailable")
KB_CATEGORY = ("fraud_policy", "investigation_sop", "card_transaction_policy", "escalation_guideline", "risk_procedure", "other")
KB_STATUS = ("uploaded", "validating", "processing", "indexed", "failed", "archived")
TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=max(map(len, values)))


def _check(table: str, column: str, values: Sequence[str]) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} IN ({_in_list(values)})", name=op.f(f"ck_{table}_{column}"))


def _fk(table: str, column: str, target: str, ondelete: str | None = None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=op.f(f"fk_{table}_{column}_{target.split('.')[0]}"), ondelete=ondelete)


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(), nullable=nullable, comment="UTC")


def _stamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False, comment="UTC"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"), nullable=False, comment="UTC"),
    ]


def _index(table: str, *columns: str) -> None:
    op.create_index(op.f(f"ix_{table}_{'_'.join(columns)}"), table, list(columns))


def _replace_check(table: str, name: str, expression: str) -> None:
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, expression)


def _set_values(event_types: Sequence[str], categories: Sequence[str], links: Sequence[str]) -> None:
    _replace_check("audit_events", "ck_audit_events_event_type", f"event_type IN ({_in_list(event_types)})")
    _replace_check("notifications", "ck_notifications_category", f"category IN ({_in_list(categories)})")
    _replace_check("notifications", "ck_notifications_link_type", f"link_type IN ({_in_list(links)})")


def upgrade() -> None:
    t = "fraud_cases"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("case_ref", sa.String(length=20), nullable=False, comment="e.g. FC-00042"),
        sa.Column("fraud_alert_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False, comment="built from references; sanitised"),
        sa.Column("priority", _enum("priority", SEVERITY), nullable=False),
        sa.Column("status", _enum("status", CASE_STATUS), nullable=False),
        sa.Column("assigned_to_user_id", sa.BigInteger(), nullable=True),
        sa.Column("created_by_user_id", sa.BigInteger(), nullable=True),
        sa.Column("retry_count", sa.SmallInteger(), nullable=False, comment="failed executions so far"),
        *_stamps(),
        _check(t, "priority", SEVERITY),
        _check(t, "status", CASE_STATUS),
        sa.CheckConstraint("retry_count BETWEEN 0 AND 100", name=op.f("ck_fraud_cases_retry_count_range")),
        _fk(t, "assigned_to_user_id", "users.id", "RESTRICT"),
        _fk(t, "created_by_user_id", "users.id", "SET NULL"),
        _fk(t, "fraud_alert_id", "fraud_alerts.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fraud_cases")),
        sa.UniqueConstraint("case_ref", name=op.f("uq_fraud_cases_case_ref")),
        sa.UniqueConstraint("fraud_alert_id", name=op.f("uq_fraud_cases_fraud_alert_id")),
        **TABLE_ARGS,
    )
    _index(t, "assigned_to_user_id", "status")
    _index(t, "created_by_user_id")
    _index(t, "status", "priority")

    t = "fraud_case_events"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        _ts("occurred_at", nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=False, comment="created / assigned / status / execution / decision ..."),
        sa.Column("from_status", sa.String(length=20), nullable=True),
        sa.Column("to_status", sa.String(length=20), nullable=True),
        sa.Column("execution_id", sa.BigInteger(), nullable=True, comment="related execution (no FK: history outlives runs)"),
        sa.Column("detail", sa.String(length=255), nullable=True, comment="sanitised, references only"),
        _fk(t, "actor_user_id", "users.id", "SET NULL"),
        _fk(t, "case_id", "fraud_cases.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fraud_case_events")),
        **TABLE_ARGS,
    )
    _index(t, "actor_user_id")
    _index(t, "case_id", "id")

    t = "investigation_batches"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("requested_by_user_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("status", _enum("status", BATCH_STATUS), nullable=False),
        sa.Column("total_selected", sa.Integer(), nullable=False),
        sa.Column("eligible_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False, comment="excluded at validation"),
        sa.Column("pause_requested", sa.Boolean(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        _ts("created_at", nullable=False),
        _ts("updated_at", nullable=False),
        _ts("finished_at"),
        _check(t, "status", BATCH_STATUS),
        sa.CheckConstraint("total_selected >= 0 AND eligible_count >= 0 AND skipped_count >= 0", name=op.f("ck_investigation_batches_counts_non_negative")),
        _fk(t, "requested_by_user_id", "users.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_batches")),
        sa.UniqueConstraint("requested_by_user_id", "idempotency_key", name=op.f("uq_investigation_batches_requested_by_user_id_idempotency_key")),
        **TABLE_ARGS,
    )
    _index(t, "requested_by_user_id", "status")

    t = "investigation_executions"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        sa.Column("active_case_id", sa.BigInteger(), nullable=True, comment="= case_id while queued/running (one active run per case)"),
        sa.Column("batch_id", sa.BigInteger(), nullable=True),
        sa.Column("requested_by_user_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=True),
        sa.Column("workflow_version", sa.String(length=40), nullable=False),
        sa.Column("status", _enum("status", EXEC_STATUS), nullable=False),
        sa.Column("outcome", _enum("outcome", EXEC_OUTCOME), nullable=True),
        sa.Column("prior_status", sa.String(length=20), nullable=False, comment="case status before it was queued (restored on cancel)"),
        sa.Column("current_step", sa.String(length=32), nullable=True),
        sa.Column("attempt", sa.SmallInteger(), nullable=False),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("worker_id", sa.String(length=64), nullable=True),
        _ts("queued_at", nullable=False),
        _ts("started_at"),
        _ts("heartbeat_at"),
        _ts("deadline_at"),
        _ts("finished_at"),
        sa.Column("error_code", sa.String(length=64), nullable=True, comment="safe reason code"),
        sa.Column("result", sa.JSON(), nullable=True, comment="evaluation, citations, evidence references (no values)"),
        sa.CheckConstraint(
            "(status IN ('queued', 'running') AND active_case_id IS NOT NULL AND active_case_id = case_id)"
            " OR (status NOT IN ('queued', 'running') AND active_case_id IS NULL)",
            name=op.f("ck_investigation_executions_active_case_matches_status"),
        ),
        _check(t, "outcome", EXEC_OUTCOME),
        _check(t, "status", EXEC_STATUS),
        sa.CheckConstraint("attempt BETWEEN 1 AND 100", name=op.f("ck_investigation_executions_attempt_range")),
        _fk(t, "batch_id", "investigation_batches.id", "SET NULL"),
        _fk(t, "case_id", "fraud_cases.id", "RESTRICT"),
        _fk(t, "requested_by_user_id", "users.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_executions")),
        sa.UniqueConstraint("active_case_id", name=op.f("uq_investigation_executions_active_case_id")),
        sa.UniqueConstraint("requested_by_user_id", "idempotency_key", name=op.f("uq_investigation_executions_requested_by_user_id_idempotency_key")),
        **TABLE_ARGS,
    )
    _index(t, "batch_id")
    _index(t, "case_id", "id")
    _index(t, "requested_by_user_id")
    _index(t, "status", "queued_at")

    t = "investigation_events"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("execution_id", sa.BigInteger(), nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("step", sa.String(length=32), nullable=True),
        sa.Column("message", sa.String(length=255), nullable=False, comment="safe text: references, counts, rule names"),
        sa.Column("data", sa.JSON(), nullable=True, comment="safe references (record ids, document ids, results)"),
        _ts("created_at", nullable=False),
        _fk(t, "case_id", "fraud_cases.id", "CASCADE"),
        _fk(t, "execution_id", "investigation_executions.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_events")),
        sa.UniqueConstraint("execution_id", "seq", name=op.f("uq_investigation_events_execution_id_seq")),
        **TABLE_ARGS,
    )
    _index(t, "case_id", "id")

    t = "investigation_checks"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("execution_id", sa.BigInteger(), nullable=False),
        sa.Column("check_key", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("rule_version", sa.String(length=16), nullable=False),
        sa.Column("mandatory", sa.Boolean(), nullable=False),
        sa.Column("result", _enum("result", CHECK_RESULT), nullable=False),
        sa.Column("severity", _enum("severity", SEVERITY), nullable=False),
        sa.Column("explanation", sa.String(length=500), nullable=False),
        sa.Column("evidence_refs", sa.JSON(), nullable=False),
        _ts("created_at", nullable=False),
        _check(t, "result", CHECK_RESULT),
        _check(t, "severity", SEVERITY),
        _fk(t, "execution_id", "investigation_executions.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_checks")),
        sa.UniqueConstraint("execution_id", "check_key", name=op.f("uq_investigation_checks_execution_id_check_key")),
        **TABLE_ARGS,
    )

    t = "investigation_batch_items"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("status", _enum("status", ITEM_STATUS), nullable=False),
        sa.Column("skip_reason", sa.String(length=64), nullable=True),
        sa.Column("execution_id", sa.BigInteger(), nullable=True),
        _check(t, "status", ITEM_STATUS),
        _fk(t, "batch_id", "investigation_batches.id", "CASCADE"),
        _fk(t, "case_id", "fraud_cases.id", "CASCADE"),
        _fk(t, "execution_id", "investigation_executions.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_investigation_batch_items")),
        sa.UniqueConstraint("batch_id", "case_id", name=op.f("uq_investigation_batch_items_batch_id_case_id")),
        sa.UniqueConstraint("batch_id", "position", name=op.f("uq_investigation_batch_items_batch_id_position")),
        **TABLE_ARGS,
    )
    _index(t, "case_id")
    _index(t, "execution_id")

    t = "fraud_case_resolutions"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("case_id", sa.BigInteger(), nullable=False),
        sa.Column("execution_id", sa.BigInteger(), nullable=True),
        sa.Column("kind", sa.String(length=10), nullable=False, comment="agent or human"),
        sa.Column("outcome", sa.String(length=20), nullable=False),
        sa.Column("summary", sa.String(length=1000), nullable=False, comment="built by the server; sanitised"),
        sa.Column("policy_refs", sa.JSON(), nullable=False),
        sa.Column("decided_by_user_id", sa.BigInteger(), nullable=True),
        _ts("created_at", nullable=False),
        _fk(t, "case_id", "fraud_cases.id", "CASCADE"),
        _fk(t, "decided_by_user_id", "users.id", "SET NULL"),
        _fk(t, "execution_id", "investigation_executions.id", "SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fraud_case_resolutions")),
        **TABLE_ARGS,
    )
    _index(t, "case_id", "id")
    _index(t, "decided_by_user_id")
    _index(t, "execution_id")

    t = "knowledge_documents"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("doc_key", sa.String(length=80), nullable=False, comment="normalised title; versions share it"),
        sa.Column("version", sa.SmallInteger(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", _enum("category", KB_CATEGORY), nullable=False),
        sa.Column("status", _enum("status", KB_STATUS), nullable=False),
        sa.Column("filename", sa.String(length=120), nullable=False, comment="sanitised display name only"),
        sa.Column("extension", sa.String(length=8), nullable=False),
        sa.Column("mime_type", sa.String(length=100), nullable=False, comment="detected from content"),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("pii_redactions", sa.Integer(), nullable=False),
        sa.Column("injection_flags", sa.Integer(), nullable=False),
        sa.Column("allowed_roles", sa.JSON(), nullable=False, comment="roles that may retrieve this document"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("processing_attempts", sa.SmallInteger(), nullable=False),
        sa.Column("embedding_model", sa.String(length=40), nullable=True),
        sa.Column("uploaded_by_user_id", sa.BigInteger(), nullable=False),
        _ts("indexed_at"),
        _ts("archived_at"),
        *_stamps(),
        _check(t, "category", KB_CATEGORY),
        _check(t, "status", KB_STATUS),
        sa.CheckConstraint("status <> 'indexed' OR (chunk_count > 0 AND indexed_at IS NOT NULL)", name=op.f("ck_knowledge_documents_indexed_has_chunks")),
        sa.CheckConstraint("version >= 1 AND size_bytes > 0 AND chunk_count >= 0 AND processing_attempts >= 0", name=op.f("ck_knowledge_documents_counts_valid")),
        _fk(t, "uploaded_by_user_id", "users.id", "RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_documents")),
        sa.UniqueConstraint("doc_key", "version", name=op.f("uq_knowledge_documents_doc_key_version")),
        sa.UniqueConstraint("sha256", "doc_key", name=op.f("uq_knowledge_documents_sha256_doc_key")),
        **TABLE_ARGS,
    )
    _index(t, "status", "category")
    _index(t, "uploaded_by_user_id")

    t = "knowledge_files"
    op.create_table(
        t,
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql"), nullable=False),
        _fk(t, "document_id", "knowledge_documents.id", "CASCADE"),
        sa.PrimaryKeyConstraint("document_id", name=op.f("pk_knowledge_files")),
        **TABLE_ARGS,
    )

    t = "knowledge_chunks"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("document_id", sa.BigInteger(), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("section", sa.String(length=200), nullable=True),
        sa.Column("text", sa.Text(), nullable=False, comment="PII-sanitised; instruction-like text neutralised"),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("flagged", sa.Boolean(), nullable=False, comment="instruction-like text was neutralised"),
        sa.Column("vector", sa.LargeBinary().with_variant(mysql.BLOB(), "mysql"), nullable=False, comment="packed sparse term-frequency vector"),
        _ts("created_at", nullable=False),
        _fk(t, "document_id", "knowledge_documents.id", "CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_knowledge_chunks")),
        sa.UniqueConstraint("document_id", "ordinal", name=op.f("uq_knowledge_chunks_document_id_ordinal")),
        **TABLE_ARGS,
    )

    op.add_column("temporary_access_requests", sa.Column("fraud_case_id", sa.BigInteger(), nullable=True))
    op.create_index(op.f("ix_temporary_access_requests_fraud_case_id"), "temporary_access_requests", ["fraud_case_id"])
    op.create_foreign_key(
        op.f("fk_temporary_access_requests_fraud_case_id_fraud_cases"), "temporary_access_requests", "fraud_cases",
        ["fraud_case_id"], ["id"], ondelete="SET NULL",
    )  # fmt: skip

    _set_values((*EVENT_TYPES_0008, *NEW_EVENT_TYPES), (*CATEGORIES_0008, *NEW_CATEGORIES), (*LINKS_0008, *NEW_LINKS))


def _new_value_rows() -> dict[str, sa.TextClause]:
    return {
        "audit_events contains Task 08 events": sa.text(f"SELECT 1 FROM audit_events WHERE event_type IN ({_in_list(NEW_EVENT_TYPES)}) LIMIT 1"),
        "notifications contains Task 08 notifications": sa.text(
            f"SELECT 1 FROM notifications WHERE category IN ({_in_list(NEW_CATEGORIES)}) OR link_type IN ({_in_list(NEW_LINKS)}) LIMIT 1"
        ),
        "temporary_access_requests names fraud cases": sa.text("SELECT 1 FROM temporary_access_requests WHERE fraud_case_id IS NOT NULL LIMIT 1"),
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
    _set_values(EVENT_TYPES_0008, CATEGORIES_0008, LINKS_0008)
    op.drop_constraint(op.f("fk_temporary_access_requests_fraud_case_id_fraud_cases"), "temporary_access_requests", type_="foreignkey")
    op.drop_index(op.f("ix_temporary_access_requests_fraud_case_id"), table_name="temporary_access_requests")
    op.drop_column("temporary_access_requests", "fraud_case_id")
    for table in NEW_TABLES:
        op.drop_table(table)
