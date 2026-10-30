"""Data Analyst workspace (Task 06, migration 0007).

* ``analyst_saved_queries``: an analyst's own named queries (canonical SQL text, as rendered by the parser).
  Private to the owner. Saving stores no authorisation decision: every run re-validates against the current
  permissions and policy.
* ``analyst_query_runs``: one row per executed or rejected query (history, KPIs, reopening). For a successful run
  ``sql_text`` is the canonical validated SQL (its literals can only compare columns the analyst sees unmasked);
  for a rejected or failed run the text is sanitised (detected identifiers replaced) before it is stored. No result
  values are stored.
* ``analyst_exports``: one row per export attempt (format, outcome, row count). The file itself is never stored.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, str_enum
from app.models.enums import ExportFormat, ExportStatus, QueryMode, QueryRunStatus


class AnalystSavedQuery(Base):
    __tablename__ = "analyst_saved_queries"
    __table_args__ = (UniqueConstraint("owner_user_id", "name"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), comment="sanitised")
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    sql_text: Mapped[str] = mapped_column(Text, nullable=False, comment="canonical SQL rendered by the parser")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class AnalystQueryRun(Base):
    __tablename__ = "analyst_query_runs"
    __table_args__ = (
        CheckConstraint("row_count >= 0 AND duration_ms >= 0 AND suppressed_groups >= 0", name="counts_non_negative"),
        Index(None, "user_id", "created_at"),
        Index(None, "user_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    saved_query_id: Mapped[int | None] = mapped_column(ForeignKey("analyst_saved_queries.id", ondelete="SET NULL"), index=True)
    mode: Mapped[QueryMode] = mapped_column(str_enum(QueryMode, "mode"), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    tables: Mapped[list[Any]] = mapped_column(JSON, nullable=False, comment="tables referenced (allowlisted names)")
    sql_text: Mapped[str] = mapped_column(Text, nullable=False, comment="canonical SQL (success) or sanitised text (rejected)")
    status: Mapped[QueryRunStatus] = mapped_column(str_enum(QueryRunStatus, "status"), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64), comment="reason code; never values")
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    suppressed_groups: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")


class AnalystExport(Base):
    __tablename__ = "analyst_exports"
    __table_args__ = (CheckConstraint("row_count >= 0", name="row_count_non_negative"), Index(None, "user_id", "created_at"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("analyst_query_runs.id", ondelete="SET NULL"), index=True)
    format: Mapped[ExportFormat] = mapped_column(str_enum(ExportFormat, "format"), nullable=False)
    status: Mapped[ExportStatus] = mapped_column(str_enum(ExportStatus, "status"), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64))
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
