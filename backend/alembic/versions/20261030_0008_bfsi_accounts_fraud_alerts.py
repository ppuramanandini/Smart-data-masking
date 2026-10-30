"""bank accounts and fraud alerts (synthetic BFSI datasets); temporary access may name them

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-30

Task 07 (integrated BFSI demo). Additive only; no existing row is changed or removed:

1. New tables ``accounts`` and ``fraud_alerts``, created EMPTY (synthetic data is loaded only by the explicit,
   operator-run ``python -m app.demo seed --yes``; nothing is seeded by this migration).
2. ``temporary_access_requests.resource`` and ``datasets.resource`` CHECKs gain ``accounts`` and ``fraud_alerts``
   (both can be requested for temporary access and imported through the Admin CSV upload).

Downgrade refuses if either table holds rows, or an access request or dataset upload names one of them, unless
``-x allow_data_loss=true`` is given. With that flag it DELETES those access requests and uploads and drops the tables.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RESOURCES_0007 = ("customers", "transactions", "support_tickets", "crm_notes", "loans")
DATASET_RESOURCES_0007 = ("customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes")
NEW_RESOURCES = ("accounts", "fraud_alerts")
NEW_TABLES = ("fraud_alerts", "accounts")
ACCOUNT_TYPES = ("savings", "current", "salary", "fixed_deposit")
ACCOUNT_STATUSES = ("active", "dormant", "frozen", "closed")
ALERT_TYPES = ("high_value", "velocity", "geo_anomaly", "new_device", "merchant_risk", "card_testing")
SEVERITIES = ("low", "medium", "high", "critical")
ALERT_STATUSES = ("open", "investigating", "escalated", "closed")
INVESTIGATION = ("not_started", "in_progress", "confirmed_fraud", "false_positive")
TABLE_ARGS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_0900_ai_ci", "mysql_engine": "InnoDB"}


def _in_list(codes: Sequence[str]) -> str:
    return ", ".join(f"'{c}'" for c in codes)


def _enum(name: str, values: Sequence[str]) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=False, length=max(map(len, values)))


def _check(table: str, column: str, values: Sequence[str]) -> sa.CheckConstraint:
    return sa.CheckConstraint(f"{column} IN ({_in_list(values)})", name=op.f(f"ck_{table}_{column}"))


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.current_timestamp(), nullable=False, comment="UTC"),
        sa.Column(
            "updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"),
            nullable=False, comment="UTC",
        ),  # fmt: skip
    ]


def _set_resources(values: Sequence[str], dataset_values: Sequence[str]) -> None:
    for table, vals in (("temporary_access_requests", values), ("datasets", dataset_values)):
        name = op.f(f"ck_{table}_resource_allowed")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"resource IN ({_in_list(vals)})")


def upgrade() -> None:
    t = "accounts"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("account_ref", sa.String(length=20), nullable=False, comment="e.g. ACC-D00001"),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("account_number", sa.String(length=20), nullable=False, comment="PII:high"),
        sa.Column("account_type", _enum("account_type", ACCOUNT_TYPES), nullable=False),
        sa.Column("balance", sa.Numeric(precision=15, scale=2), nullable=False, comment="PII:low"),
        sa.Column("branch_code", sa.String(length=12), nullable=False),
        sa.Column("status", _enum("status", ACCOUNT_STATUSES), nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=False, comment="UTC"),
        *_timestamps(),
        sa.CheckConstraint("balance >= 0", name=op.f("ck_accounts_balance_non_negative")),
        _check(t, "account_type", ACCOUNT_TYPES),
        _check(t, "status", ACCOUNT_STATUSES),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], name=op.f("fk_accounts_customer_id_customers"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.UniqueConstraint("account_ref", name=op.f("uq_accounts_account_ref")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_accounts_customer_id"), t, ["customer_id"])
    op.create_index(op.f("ix_accounts_status"), t, ["status"])

    t = "fraud_alerts"
    op.create_table(
        t,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("alert_ref", sa.String(length=20), nullable=False, comment="e.g. FRA-D00001"),
        sa.Column("transaction_id", sa.BigInteger(), nullable=True),
        sa.Column("customer_id", sa.BigInteger(), nullable=False),
        sa.Column("alert_type", _enum("alert_type", ALERT_TYPES), nullable=False),
        sa.Column("risk_score", sa.SmallInteger(), nullable=False),
        sa.Column("severity", _enum("severity", SEVERITIES), nullable=False),
        sa.Column("status", _enum("status", ALERT_STATUSES), nullable=False),
        sa.Column("investigation_status", _enum("investigation_status", INVESTIGATION), nullable=False),
        sa.Column("detected_at", sa.DateTime(), nullable=False, comment="UTC"),
        *_timestamps(),
        sa.CheckConstraint("risk_score BETWEEN 0 AND 100", name=op.f("ck_fraud_alerts_risk_score_range")),
        _check(t, "alert_type", ALERT_TYPES),
        _check(t, "severity", SEVERITIES),
        _check(t, "status", ALERT_STATUSES),
        _check(t, "investigation_status", INVESTIGATION),
        sa.ForeignKeyConstraint(["transaction_id"], ["transactions.id"], name=op.f("fk_fraud_alerts_transaction_id_transactions"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], name=op.f("fk_fraud_alerts_customer_id_customers"), ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fraud_alerts")),
        sa.UniqueConstraint("alert_ref", name=op.f("uq_fraud_alerts_alert_ref")),
        **TABLE_ARGS,
    )
    op.create_index(op.f("ix_fraud_alerts_customer_id"), t, ["customer_id"])
    op.create_index(op.f("ix_fraud_alerts_transaction_id"), t, ["transaction_id"])
    op.create_index(op.f("ix_fraud_alerts_severity_status"), t, ["severity", "status"])

    _set_resources((*RESOURCES_0007, *NEW_RESOURCES), (*DATASET_RESOURCES_0007, *NEW_RESOURCES))


def _refuse_if_data_present() -> None:
    if context.is_offline_mode():
        return
    if context.get_x_argument(as_dictionary=True).get("allow_data_loss") == "true":
        return
    bind = op.get_bind()
    problems = [f"{t} contains rows" for t in NEW_TABLES if bind.execute(sa.text(f"SELECT 1 FROM {t} LIMIT 1")).first()]
    q = sa.text(f"SELECT 1 FROM temporary_access_requests WHERE resource IN ({_in_list(NEW_RESOURCES)}) LIMIT 1")
    if bind.execute(q).first() is not None:
        problems.append("temporary_access_requests names accounts or fraud_alerts")
    if bind.execute(sa.text(f"SELECT 1 FROM datasets WHERE resource IN ({_in_list(NEW_RESOURCES)}) LIMIT 1")).first() is not None:
        problems.append("datasets has uploads for accounts or fraud_alerts")
    if problems:
        raise RuntimeError(
            "Refusing to downgrade: " + "; ".join(problems)
            + ". Back up first, then re-run with: alembic -x allow_data_loss=true downgrade <rev>"
        )


def downgrade() -> None:
    _refuse_if_data_present()  # read-only; runs before any change (MySQL DDL is not transactional)
    op.execute(sa.text(f"DELETE FROM temporary_access_requests WHERE resource IN ({_in_list(NEW_RESOURCES)})"))
    op.execute(sa.text(f"DELETE FROM datasets WHERE resource IN ({_in_list(NEW_RESOURCES)})"))
    _set_resources(RESOURCES_0007, DATASET_RESOURCES_0007)
    for table in NEW_TABLES:
        op.drop_table(table)
