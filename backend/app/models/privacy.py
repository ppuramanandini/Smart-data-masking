"""Persisted privacy policy rules (Task 02, migration 0003).

One row = one decision for (role, resource, field, operation). The table is created EMPTY: with no rows
the privacy engine denies every protected field (default deny). It is written only by the Admin policy API
(``app.services.policy_admin``, Task 04) and the development-only demo loader
(``app.privacy.demo_policies``); both validate every rule with ``app.privacy.policy.parse_rule`` first.

Database-level guards (CHECK constraints) make the most dangerous malformed rows impossible: unknown
roles, operations, effects or strategies; a DENY row carrying a strategy; an ALLOW row without one;
out-of-range reveal counts. Everything else (identifier format, catalog membership, strategy/field
compatibility, unsafe combinations) is validated by ``app.privacy.policy`` every time rules are loaded,
and a rule that fails validation makes the engine deny instead of guessing.
"""

from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, SmallInteger, String, UniqueConstraint, true
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, TimestampMixin, str_enum
from app.models.enums import MaskingStrategy, PolicyEffect, PrivacyOperation, RoleCode

MAX_REVEAL = 4


class PrivacyPolicyRule(TimestampMixin, Base):
    __tablename__ = "privacy_policy_rules"
    __table_args__ = (
        # One rule per key: duplicates (and therefore ambiguous persisted rules) cannot exist.
        UniqueConstraint("role_code", "resource", "field_name", "operation"),
        CheckConstraint(
            "(effect = 'deny' AND strategy IS NULL AND reveal_first IS NULL AND reveal_last IS NULL)"
            " OR (effect = 'allow' AND strategy IS NOT NULL)",
            name="effect_strategy_consistent",
        ),
        CheckConstraint(f"reveal_first IS NULL OR reveal_first BETWEEN 0 AND {MAX_REVEAL}", name="reveal_first_range"),
        CheckConstraint(f"reveal_last IS NULL OR reveal_last BETWEEN 0 AND {MAX_REVEAL}", name="reveal_last_range"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    role_code: Mapped[RoleCode] = mapped_column(str_enum(RoleCode, "role_code"), nullable=False)
    resource: Mapped[str] = mapped_column(String(64), nullable=False, comment="dataset, e.g. customers")
    field_name: Mapped[str] = mapped_column(String(64), nullable=False, comment="column of the resource")
    operation: Mapped[PrivacyOperation] = mapped_column(str_enum(PrivacyOperation, "operation"), nullable=False)
    effect: Mapped[PolicyEffect] = mapped_column(str_enum(PolicyEffect, "effect"), nullable=False)
    strategy: Mapped[MaskingStrategy | None] = mapped_column(
        str_enum(MaskingStrategy, "strategy"), comment="required for allow, must be NULL for deny"
    )
    reveal_first: Mapped[int | None] = mapped_column(SmallInteger, comment="characters revealed at the start")
    reveal_last: Mapped[int | None] = mapped_column(SmallInteger, comment="characters revealed at the end")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    description: Mapped[str | None] = mapped_column(String(255), comment="why the rule exists; never data values")
