"""datasets may target 'pii_review': any well-formed CSV, validated and PII-scanned for review only (never imported)

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-31

Task 10 (Admin dataset upload). Additive only; no existing row is changed or removed: the CHECK constraint
``ck_datasets_resource_allowed`` is widened with ``pii_review``. Such datasets keep every uploaded column in the staging
area, get the PII scan and a masked preview, and can only be discarded: no application table is ever written.

Downgrade refuses while a ``pii_review`` dataset exists, unless ``-x allow_data_loss=true`` is given; with that flag it
DELETES those datasets (their staged rows and PII findings follow by ON DELETE CASCADE) and narrows the CHECK again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATASET_RESOURCES_0009 = ("customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes", "accounts", "fraud_alerts")
REVIEW = "pii_review"


def _set(values: Sequence[str]) -> None:
    name = op.f("ck_datasets_resource_allowed")
    op.drop_constraint(name, "datasets", type_="check")
    op.create_check_constraint(name, "datasets", "resource IN (" + ", ".join(f"'{v}'" for v in values) + ")")


def upgrade() -> None:
    _set((*DATASET_RESOURCES_0009, REVIEW))


def downgrade() -> None:
    if not context.is_offline_mode():
        bind = op.get_bind()
        present = bind.execute(sa.text("SELECT 1 FROM datasets WHERE resource = :r LIMIT 1"), {"r": REVIEW}).first() is not None
        if present and context.get_x_argument(as_dictionary=True).get("allow_data_loss") != "true":
            raise RuntimeError(
                "Refusing to downgrade: datasets contains pii_review datasets. Back up first, then re-run with: "
                "alembic -x allow_data_loss=true downgrade <rev>"
            )
        if present:
            bind.execute(sa.text("DELETE FROM datasets WHERE resource = :r"), {"r": REVIEW})
    _set(DATASET_RESOURCES_0009)
