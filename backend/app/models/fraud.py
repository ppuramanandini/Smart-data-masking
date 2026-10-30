"""Fraud Investigator workspace (Task 08, migration 0009).

Investigation tickets and their executions:

* ``fraud_cases``: one investigation ticket per fraud alert (``fraud_alert_id`` is UNIQUE). The customer and the
  transaction are NOT copied: they are read through the alert, so a case can never disagree with its alert.
  ``priority`` starts from the alert's severity and may be changed by an administrator.
* ``fraud_case_events``: the case timeline (created, assigned, status changes, executions, decisions).
* ``investigation_executions``: one run of the versioned investigation workflow for one case, executed by the
  backend worker (never the browser). ``active_case_id`` equals ``case_id`` while the run is queued or running and
  is NULL otherwise; its UNIQUE index allows at most ONE active run per case (MySQL has no partial unique index).
  ``(requested_by_user_id, idempotency_key)`` is UNIQUE so a retried request never starts a second run.
* ``investigation_events``: the persisted event stream of a run (``seq`` per run), replayed to the browser over
  Server-Sent Events. Messages are safe text built by the server: references, counts and rule names, never values.
* ``investigation_checks``: the deterministic check results of a run (rule version, result, evidence references).
* ``investigation_batches`` / ``investigation_batch_items``: a sequential batch; the worker runs one item at a time.
* ``fraud_case_resolutions``: every outcome recorded on a case (agent outcomes and investigator decisions).

Knowledge Base (RAG):

* ``knowledge_documents``: an uploaded reference document version (``doc_key`` + ``version`` UNIQUE), its
  processing status and which roles may retrieve it (``allowed_roles``).
* ``knowledge_files``: the original bytes, stored in MySQL (never on a path derived from the filename).
* ``knowledge_chunks``: extracted, PII-sanitised text passages with page / section metadata and a sparse
  feature-hashed vector (``app.fraud.knowledge.embedding``) used for retrieval.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, TimestampMixin, str_enum
from app.models.enums import (
    BatchItemStatus,
    BatchStatus,
    CheckResult,
    ExecutionOutcome,
    ExecutionStatus,
    FraudCaseStatus,
    FraudSeverity,
    KnowledgeCategory,
    KnowledgeStatus,
)

FILE_BLOB = LargeBinary().with_variant(mysql.MEDIUMBLOB(), "mysql")  # up to 16 MiB; uploads are capped far lower
VECTOR_BLOB = LargeBinary().with_variant(mysql.BLOB(), "mysql")  # packed sparse vector (<= 64 KiB)


class FraudCase(TimestampMixin, Base):
    __tablename__ = "fraud_cases"
    __table_args__ = (
        UniqueConstraint("fraud_alert_id"),
        CheckConstraint("retry_count BETWEEN 0 AND 100", name="retry_count_range"),
        Index(None, "assigned_to_user_id", "status"),
        Index(None, "status", "priority"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. FC-00042")
    fraud_alert_id: Mapped[int] = mapped_column(ForeignKey("fraud_alerts.id", ondelete="RESTRICT"), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False, comment="built from references; sanitised")
    priority: Mapped[FraudSeverity] = mapped_column(str_enum(FraudSeverity, "priority"), nullable=False)
    status: Mapped[FraudCaseStatus] = mapped_column(str_enum(FraudCaseStatus, "status"), nullable=False)
    assigned_to_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    retry_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0, comment="failed executions so far")


class FraudCaseEvent(Base):
    __tablename__ = "fraud_case_events"
    __table_args__ = (Index(None, "case_id", "id"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("fraud_cases.id", ondelete="CASCADE"), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    actor_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, comment="created / assigned / status / execution / decision ...")
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    execution_id: Mapped[int | None] = mapped_column(BigInteger, comment="related execution (no FK: history outlives runs)")
    detail: Mapped[str | None] = mapped_column(String(255), comment="sanitised, references only")


class InvestigationBatch(Base):
    __tablename__ = "investigation_batches"
    __table_args__ = (
        UniqueConstraint("requested_by_user_id", "idempotency_key"),
        CheckConstraint("total_selected >= 0 AND eligible_count >= 0 AND skipped_count >= 0", name="counts_non_negative"),
        Index(None, "requested_by_user_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    requested_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[BatchStatus] = mapped_column(str_enum(BatchStatus, "status"), nullable=False)
    total_selected: Mapped[int] = mapped_column(Integer, nullable=False)
    eligible_count: Mapped[int] = mapped_column(Integer, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, comment="excluded at validation")
    pause_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class InvestigationExecution(Base):
    __tablename__ = "investigation_executions"
    __table_args__ = (
        UniqueConstraint("active_case_id"),
        UniqueConstraint("requested_by_user_id", "idempotency_key"),
        CheckConstraint("attempt BETWEEN 1 AND 100", name="attempt_range"),
        CheckConstraint(
            "(status IN ('queued', 'running') AND active_case_id IS NOT NULL AND active_case_id = case_id)"
            " OR (status NOT IN ('queued', 'running') AND active_case_id IS NULL)",
            name="active_case_matches_status",
        ),
        Index(None, "case_id", "id"),
        Index(None, "status", "queued_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("fraud_cases.id", ondelete="RESTRICT"), nullable=False)
    active_case_id: Mapped[int | None] = mapped_column(BigInteger, comment="= case_id while queued/running (one active run per case)")
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("investigation_batches.id", ondelete="SET NULL"), index=True)
    requested_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64))
    workflow_version: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[ExecutionStatus] = mapped_column(str_enum(ExecutionStatus, "status"), nullable=False)
    outcome: Mapped[ExecutionOutcome | None] = mapped_column(str_enum(ExecutionOutcome, "outcome"))
    prior_status: Mapped[str] = mapped_column(String(20), nullable=False, comment="case status before it was queued (restored on cancel)")
    current_step: Mapped[str | None] = mapped_column(String(32))
    attempt: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    worker_id: Mapped[str | None] = mapped_column(String(64))
    queued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    started_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    error_code: Mapped[str | None] = mapped_column(String(64), comment="safe reason code")
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="evaluation, citations, evidence references (no values)")


class InvestigationEvent(Base):
    __tablename__ = "investigation_events"
    __table_args__ = (UniqueConstraint("execution_id", "seq"), Index(None, "case_id", "id"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    execution_id: Mapped[int] = mapped_column(ForeignKey("investigation_executions.id", ondelete="CASCADE"), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("fraud_cases.id", ondelete="CASCADE"), nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    step: Mapped[str | None] = mapped_column(String(32))
    message: Mapped[str] = mapped_column(String(255), nullable=False, comment="safe text: references, counts, rule names")
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON, comment="safe references (record ids, document ids, results)")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")


class InvestigationCheck(Base):
    __tablename__ = "investigation_checks"
    __table_args__ = (UniqueConstraint("execution_id", "check_key"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    execution_id: Mapped[int] = mapped_column(ForeignKey("investigation_executions.id", ondelete="CASCADE"), nullable=False)
    check_key: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(16), nullable=False)
    mandatory: Mapped[bool] = mapped_column(Boolean, nullable=False)
    result: Mapped[CheckResult] = mapped_column(str_enum(CheckResult, "result"), nullable=False)
    severity: Mapped[FraudSeverity] = mapped_column(str_enum(FraudSeverity, "severity"), nullable=False)
    explanation: Mapped[str] = mapped_column(String(500), nullable=False)
    evidence_refs: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")


class InvestigationBatchItem(Base):
    __tablename__ = "investigation_batch_items"
    __table_args__ = (UniqueConstraint("batch_id", "case_id"), UniqueConstraint("batch_id", "position"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("investigation_batches.id", ondelete="CASCADE"), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("fraud_cases.id", ondelete="CASCADE"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    status: Mapped[BatchItemStatus] = mapped_column(str_enum(BatchItemStatus, "status"), nullable=False)
    skip_reason: Mapped[str | None] = mapped_column(String(64))
    execution_id: Mapped[int | None] = mapped_column(ForeignKey("investigation_executions.id", ondelete="SET NULL"), index=True)


class FraudCaseResolution(Base):
    __tablename__ = "fraud_case_resolutions"
    __table_args__ = (Index(None, "case_id", "id"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("fraud_cases.id", ondelete="CASCADE"), nullable=False)
    execution_id: Mapped[int | None] = mapped_column(ForeignKey("investigation_executions.id", ondelete="SET NULL"), index=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, comment="agent or human")
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    summary: Mapped[str] = mapped_column(String(1000), nullable=False, comment="built by the server; sanitised")
    policy_refs: Mapped[list[Any]] = mapped_column(JSON, nullable=False)
    decided_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")


class KnowledgeDocument(TimestampMixin, Base):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        UniqueConstraint("doc_key", "version"),
        UniqueConstraint("sha256", "doc_key"),
        CheckConstraint("version >= 1 AND size_bytes > 0 AND chunk_count >= 0 AND processing_attempts >= 0", name="counts_valid"),
        CheckConstraint("status <> 'indexed' OR (chunk_count > 0 AND indexed_at IS NOT NULL)", name="indexed_has_chunks"),
        Index(None, "status", "category"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    doc_key: Mapped[str] = mapped_column(String(80), nullable=False, comment="normalised title; versions share it")
    version: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[KnowledgeCategory] = mapped_column(str_enum(KnowledgeCategory, "category"), nullable=False)
    status: Mapped[KnowledgeStatus] = mapped_column(str_enum(KnowledgeStatus, "status"), nullable=False)
    filename: Mapped[str] = mapped_column(String(120), nullable=False, comment="sanitised display name only")
    extension: Mapped[str] = mapped_column(String(8), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=False, comment="detected from content")
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    page_count: Mapped[int | None] = mapped_column(Integer)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pii_redactions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    injection_flags: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    allowed_roles: Mapped[list[Any]] = mapped_column(JSON, nullable=False, comment="roles that may retrieve this document")
    error_code: Mapped[str | None] = mapped_column(String(64))
    processing_attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    embedding_model: Mapped[str | None] = mapped_column(String(40))
    uploaded_by_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class KnowledgeFile(Base):
    __tablename__ = "knowledge_files"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    document_id: Mapped[int] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), primary_key=True)
    content: Mapped[bytes] = mapped_column(FILE_BLOB, nullable=False)


class KnowledgeChunk(Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (UniqueConstraint("document_id", "ordinal"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("knowledge_documents.id", ondelete="CASCADE"), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    page: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text, nullable=False, comment="PII-sanitised; instruction-like text neutralised")
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="instruction-like text was neutralised")
    vector: Mapped[bytes] = mapped_column(VECTOR_BLOB, nullable=False, comment="packed sparse term-frequency vector")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
