"""Dataset registry for Admin CSV uploads (Task 04, migration 0005).

* ``datasets``: one row per upload. Metadata only: target table, sizes, counts, status, a SHA-256 of
  the file, safe validation summaries (row/column/code, never cell values) and who did what when.
  ``columns`` holds the CSV headers, which are always names of the target table's columns (anything
  else is rejected before it is stored).
* ``dataset_pii_findings``: the PII scan summary per (dataset, column, category, match type): counts
  only, never matched values.
* ``dataset_staging_rows``: validated rows waiting to be imported. They hold the cell values (the same
  personal data the target table will hold), exist only while a dataset is ``validated`` or
  ``import_failed``, and are deleted on import or discard.

There is no table per upload and no DDL at upload time: an upload targets one of the existing business
tables, chosen from a fixed allowlist (``app.services.csv_import.IMPORT_SPECS``).

Duplicates: ``dedupe_key`` = SHA-256 of ``<resource>:<digest of the canonical rows>``
(``csv_import.content_digest``: independent of BOM, line endings, quoting, column and row order).
``content_sha256`` is the hash of the raw bytes, for reference. The key is set while a dataset is active
(validated, import_failed, imported) and NULL otherwise; the UNIQUE index (MySQL allows many NULLs) makes a
second active upload of the same rows for the same table impossible, even under races.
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
    SmallInteger,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.mysql import CHAR
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, TimestampMixin, str_enum
from app.models.enums import DatasetStatus, PiiScanStatus, ValidationStatus

# Tables an upload may target. Mirrors app.services.csv_import.IMPORT_SPECS (a unit test keeps them equal).
IMPORT_RESOURCES = ("customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes", "accounts", "fraud_alerts")
# Task 10 (migration 0010): any well-formed CSV, validated and PII-scanned for review only; never imported anywhere.
REVIEW_RESOURCE = "pii_review"
# Task 10 (migration 0011): a file in the layout of one of the nine imported source datasets, stored in the registry only
# (the source tables themselves are read-only). Mirrors app.privacy.source_catalog.SOURCE_TABLES (a unit test keeps them equal).
SOURCE_RESOURCES = (
    "src_branches", "src_customers", "src_kyc_records", "src_international_customers", "src_accounts", "src_cards",
    "src_transactions", "src_support_tickets", "src_loan_applications",
)  # fmt: skip
DATASET_RESOURCES = (*IMPORT_RESOURCES, REVIEW_RESOURCE, *SOURCE_RESOURCES)


class Dataset(TimestampMixin, Base):
    __tablename__ = "datasets"
    __table_args__ = (
        CheckConstraint(f"resource IN ({', '.join(repr(r) for r in DATASET_RESOURCES)})", name="resource_allowed"),
        CheckConstraint("size_bytes >= 0 AND row_count >= 0 AND column_count >= 0 AND error_count >= 0", name="counts_non_negative"),
        Index(None, "status", "created_at"),
        Index(None, "resource", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    resource: Mapped[str] = mapped_column(String(64), nullable=False, comment="target business table (allowlisted)")
    original_filename: Mapped[str | None] = mapped_column(String(120), comment="sanitised basename as uploaded")
    content_sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, index=True)
    dedupe_key: Mapped[str | None] = mapped_column(
        CHAR(64), unique=True, comment="sha256(resource:content) while active; NULL when rejected/discarded"
    )
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False, comment="data rows (header excluded)")
    column_count: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    columns: Mapped[list[str] | None] = mapped_column(JSON, comment="validated header names (target columns)")
    status: Mapped[DatasetStatus] = mapped_column(str_enum(DatasetStatus, "status"), nullable=False)
    validation_status: Mapped[ValidationStatus] = mapped_column(
        str_enum(ValidationStatus, "validation_status"), nullable=False
    )
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    errors: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON, comment="first problems: row, column, code. Never cell values"
    )
    pii_scan_status: Mapped[PiiScanStatus] = mapped_column(str_enum(PiiScanStatus, "pii_scan_status"), nullable=False)
    pii_scanned_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    created_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    import_attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=0)
    imported_rows: Mapped[int | None] = mapped_column(Integer)
    imported_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    imported_by_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    discarded_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class DatasetPiiFinding(Base):
    __tablename__ = "dataset_pii_findings"
    __table_args__ = (UniqueConstraint("dataset_id", "column_name", "category", "match_type"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    column_name: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, comment="detector category, 'name' or 'personal_data'")
    match_type: Mapped[str] = mapped_column(String(16), nullable=False, comment="schema, validated or pattern")
    sensitivity: Mapped[str | None] = mapped_column(String(10), comment="column classification, if any")
    rows_affected: Mapped[int] = mapped_column(Integer, nullable=False, comment="rows with at least one finding")
    occurrences: Mapped[int] = mapped_column(Integer, nullable=False, comment="spans found (schema: rows with a value)")
    requires_review: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false(), comment="ambiguous pattern match"
    )


class DatasetStagingRow(Base):
    __tablename__ = "dataset_staging_rows"
    __table_args__ = (UniqueConstraint("dataset_id", "row_number"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False, comment="data row number in the file (1 = first)")
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, comment="validated cell text by column; deleted on import or discard"
    )
