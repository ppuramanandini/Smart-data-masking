"""privacy policy strategy 'sanitize'

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-29

Task 03 (privacy protection services). Additive only; no existing row is changed or removed:
``privacy_policy_rules.strategy`` widens from VARCHAR(7) to VARCHAR(8) and its CHECK constraint gains
``sanitize`` (free text with detected identifiers replaced by placeholders).

Downgrade refuses if any rule uses ``sanitize``, unless ``-x allow_data_loss=true`` is given. With that
flag it DELETES those rules (the narrowed CHECK constraint could not be re-created otherwise).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STRATEGIES_0003 = ("none", "full", "partial", "email", "phone", "account", "name", "redact")
STRATEGIES_0004 = (*STRATEGIES_0003, "sanitize")
COMMENT = "required for allow, must be NULL for deny"


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _replace_strategy(values: Sequence[str], old_length: int) -> None:
    length = max(map(len, values))
    op.drop_constraint(op.f("ck_privacy_policy_rules_strategy"), "privacy_policy_rules", type_="check")
    op.alter_column(
        "privacy_policy_rules", "strategy", type_=sa.String(length=length), existing_type=sa.String(length=old_length),
        existing_nullable=True, existing_comment=COMMENT, comment=COMMENT,
    )  # fmt: skip
    op.create_check_constraint(
        op.f("ck_privacy_policy_rules_strategy"), "privacy_policy_rules", f"strategy IN ({_in_list(values)})"
    )


def upgrade() -> None:
    _replace_strategy(STRATEGIES_0004, old_length=7)


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    if op.get_bind().execute(sa.text("SELECT 1 FROM privacy_policy_rules WHERE strategy = 'sanitize' LIMIT 1")).first():
        raise RuntimeError(
            "Refusing to downgrade: privacy_policy_rules contains rules with strategy 'sanitize'. "
            "Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()  # read-only; runs before any change (MySQL DDL is not transactional)
    op.execute(sa.text("DELETE FROM privacy_policy_rules WHERE strategy = 'sanitize'"))
    _replace_strategy(STRATEGIES_0003, old_length=8)
