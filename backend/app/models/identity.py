"""Roles and staff users.

Authentication is NOT implemented. ``users.password_hash`` exists for a later task and is NULL for
every seeded user, which means no seeded user can log in.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import MYSQL_TABLE_ARGS, Base, Sensitivity, TimestampMixin, pii, str_enum
from app.models.enums import RoleCode


class Role(Base):
    __tablename__ = "roles"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[RoleCode] = mapped_column(str_enum(RoleCode, "code"), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))

    users: Mapped[list[User]] = relationship(back_populates="role")


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, **pii(Sensitivity.MEDIUM))
    full_name: Mapped[str] = mapped_column(String(150), nullable=False, **pii(Sensitivity.MEDIUM))
    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    password_hash: Mapped[str | None] = mapped_column(
        String(255), comment="NULL = cannot log in. Authentication is not implemented yet."
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")

    role: Mapped[Role] = relationship(back_populates="users")
