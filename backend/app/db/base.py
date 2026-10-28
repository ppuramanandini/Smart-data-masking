"""Declarative base, constraint naming convention and shared column helpers (MySQL 8 / InnoDB)."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Enum, MetaData, func, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint names keep Alembic migrations stable. All results stay < 64 chars (MySQL limit).
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

MYSQL_TABLE_ARGS: dict[str, Any] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_0900_ai_ci",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Sensitivity(enum.StrEnum):
    """Column-level data classification, stored in ``Column.info['pii']`` and the MySQL column comment.

    Classification only. It does NOT mask, encrypt or restrict anything by itself.
    """

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


def pii(level: Sensitivity, note: str = "") -> dict[str, Any]:
    """Keyword arguments for ``mapped_column`` that tag a column as personal data."""
    comment = f"PII:{level.value}" + (f" - {note}" if note else "")
    return {"info": {"pii": level.value}, "comment": comment}


def str_enum(enum_cls: type[enum.Enum], name: str, *, length: int | None = None) -> Enum:
    """Portable enum: VARCHAR + CHECK constraint (enforced by MySQL >= 8.0.16), storing the enum *values*.

    Adding a value later is a simple constraint change rather than an ALTER of a native ENUM.
    ``length`` pins the VARCHAR size (e.g. to keep an existing column unchanged when values are removed).
    """
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=length or max(len(m.value) for m in enum_cls),  # type: ignore[attr-defined]
        values_callable=lambda e: [m.value for m in e],
        validate_strings=True,
    )


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp(), comment="UTC"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
        comment="UTC",
    )
