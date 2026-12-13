"""datasets may target the nine imported source datasets (src_<table>): stored in the registry only, never imported

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-31

Task 10 (Admin dataset upload). Additive only; no existing row is changed or removed: the CHECK constraint
``ck_datasets_resource_allowed`` is widened with the nine ``src_*`` resources of ``app.privacy.source_catalog``. Such
datasets are validated against that dataset's columns, PII-scanned and staged with a masked preview; the import endpoint
refuses them (the imported source tables are read-only in NISHJAY), so they can only be discarded.

Downgrade refuses while a ``src_*`` dataset exists, unless ``-x allow_data_loss=true`` is given; with that flag it
DELETES those datasets (their staged rows and PII findings follow by ON DELETE CASCADE) and narrows the CHECK again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DATASET_RESOURCES_0010 = (
    "customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes", "accounts", "fraud_alerts",
    "pii_review",
)  # fmt: skip
SOURCES = (
    "src_branches", "src_customers", "src_kyc_records", "src_international_customers", "src_accounts", "src_cards",
    "src_transactions", "src_support_tickets", "src_loan_applications",
)  # fmt: skip


def _set(values: Sequence[str]) -> None:
    name = op.f("ck_datasets_resource_allowed")
    op.drop_constraint(name, "datasets", type_="check")
    op.create_check_constraint(name, "datasets", "resource IN (" + ", ".join(f"'{v}'" for v in values) + ")")


def upgrade() -> None:
    _set((*DATASET_RESOURCES_0010, *SOURCES))


def downgrade() -> None:
    if not context.is_offline_mode():
        bind = op.get_bind()
        present = bind.execute(sa.text("SELECT 1 FROM datasets WHERE resource LIKE 'src!_%' ESCAPE '!' LIMIT 1")).first() is not None
        if present and context.get_x_argument(as_dictionary=True).get("allow_data_loss") != "true":
            raise RuntimeError(
                "Refusing to downgrade: datasets contains imported-source-dataset uploads (src_*). Back up first, then "
                "re-run with: alembic -x allow_data_loss=true downgrade <rev>"
            )
        if present:
            bind.execute(sa.text("DELETE FROM datasets WHERE resource LIKE 'src!_%' ESCAPE '!'"))
    _set(DATASET_RESOURCES_0010)
