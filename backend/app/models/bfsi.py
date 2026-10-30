"""Additional synthetic BFSI datasets (Task 07, migration 0008): bank accounts and fraud alerts.

Same conventions as ``app.models.banking``: sensitive columns are classified with ``pii(...)`` (which drives the
privacy catalog), stored in plain text, and only ever returned through the privacy engine. Synthetic data only.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, Sensitivity, TimestampMixin, pii, str_enum
from app.models.banking import MONEY
from app.models.enums import AccountStatus, AccountType, FraudAlertStatus, FraudAlertType, FraudSeverity, InvestigationStatus


class Account(TimestampMixin, Base):
    __tablename__ = "accounts"
    __table_args__ = (CheckConstraint("balance >= 0", name="balance_non_negative"), Index(None, "status"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    account_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. ACC-D00001")
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    account_number: Mapped[str] = mapped_column(String(20), nullable=False, **pii(Sensitivity.HIGH))
    account_type: Mapped[AccountType] = mapped_column(str_enum(AccountType, "account_type"), nullable=False)
    balance: Mapped[Decimal] = mapped_column(MONEY, nullable=False, **pii(Sensitivity.LOW))
    branch_code: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[AccountStatus] = mapped_column(str_enum(AccountStatus, "status"), nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")


class FraudAlert(TimestampMixin, Base):
    __tablename__ = "fraud_alerts"
    __table_args__ = (
        CheckConstraint("risk_score BETWEEN 0 AND 100", name="risk_score_range"),
        Index(None, "severity", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    alert_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. FRA-D00001")
    transaction_id: Mapped[int | None] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"), index=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)
    alert_type: Mapped[FraudAlertType] = mapped_column(str_enum(FraudAlertType, "alert_type"), nullable=False)
    risk_score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    severity: Mapped[FraudSeverity] = mapped_column(str_enum(FraudSeverity, "severity"), nullable=False)
    status: Mapped[FraudAlertStatus] = mapped_column(str_enum(FraudAlertStatus, "status"), nullable=False)
    investigation_status: Mapped[InvestigationStatus] = mapped_column(str_enum(InvestigationStatus, "investigation_status"), nullable=False)
    detected_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
