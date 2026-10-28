"""Core synthetic-banking tables: customers, transactions, support tickets, loans, KYC documents, CRM notes.

Sensitive columns are *classified* (``Column.info['pii']`` + MySQL column comment) but stored in plain
text. There is no encryption, tokenisation or masking at the database layer yet. Use synthetic data only.

Financial records reference customers with ``ON DELETE RESTRICT``, so a customer with history cannot be
deleted by accident.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    SmallInteger,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import MYSQL_TABLE_ARGS, Base, Sensitivity, TimestampMixin, pii, str_enum
from app.models.enums import (
    CustomerSegment,
    KycDocumentType,
    KycStatus,
    LoanStatus,
    LoanType,
    RiskLevel,
    TicketPriority,
    TicketStatus,
    TransactionChannel,
    TransactionStatus,
    TransactionType,
)

MONEY = Numeric(15, 2)


def _customer_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False, index=True)


def _staff_fk(comment: str) -> Mapped[int | None]:
    return mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True, comment=comment)


class Customer(TimestampMixin, Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("balance >= 0", name="balance_non_negative"),
        Index(None, "account_number"),
        Index(None, "email"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. CUS-1001")
    full_name: Mapped[str] = mapped_column(String(150), nullable=False, **pii(Sensitivity.MEDIUM))
    phone: Mapped[str] = mapped_column(String(20), nullable=False, **pii(Sensitivity.MEDIUM))
    # Not unique: the dataset deliberately keeps a duplicate-looking test record (CUS-1007-T).
    email: Mapped[str] = mapped_column(String(255), nullable=False, **pii(Sensitivity.MEDIUM))
    account_number: Mapped[str] = mapped_column(String(20), nullable=False, **pii(Sensitivity.HIGH))
    card_number: Mapped[str | None] = mapped_column(String(19), **pii(Sensitivity.HIGH, "plain text; synthetic only"))
    balance: Mapped[Decimal] = mapped_column(MONEY, nullable=False, **pii(Sensitivity.LOW))
    segment: Mapped[CustomerSegment] = mapped_column(str_enum(CustomerSegment, "segment"), nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(str_enum(RiskLevel, "risk_level"), nullable=False)


class Transaction(Base):
    __tablename__ = "transactions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index(None, "customer_id", "occurred_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    txn_ref: Mapped[str] = mapped_column(String(24), unique=True, nullable=False)
    customer_id: Mapped[int] = _customer_fk()
    txn_type: Mapped[TransactionType] = mapped_column(str_enum(TransactionType, "txn_type"), nullable=False)
    channel: Mapped[TransactionChannel] = mapped_column(str_enum(TransactionChannel, "channel"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, server_default=text("'INR'"))
    counterparty: Mapped[str | None] = mapped_column(String(150), **pii(Sensitivity.LOW, "merchant or payee"))
    status: Mapped[TransactionStatus] = mapped_column(str_enum(TransactionStatus, "status"), nullable=False)
    is_flagged: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=text("CURRENT_TIMESTAMP"), comment="UTC"
    )


class SupportTicket(TimestampMixin, Base):
    __tablename__ = "support_tickets"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ticket_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. TKT-2207")
    customer_id: Mapped[int] = _customer_fk()
    assigned_to_user_id: Mapped[int | None] = _staff_fk("support agent")
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, **pii(Sensitivity.MEDIUM, "free text"))
    status: Mapped[TicketStatus] = mapped_column(str_enum(TicketStatus, "status"), nullable=False)
    priority: Mapped[TicketPriority] = mapped_column(str_enum(TicketPriority, "priority"), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class Loan(TimestampMixin, Base):
    __tablename__ = "loans"
    __table_args__ = (
        CheckConstraint("principal_amount > 0", name="principal_positive"),
        CheckConstraint("interest_rate >= 0 AND interest_rate <= 60", name="interest_rate_range"),
        CheckConstraint("term_months > 0 AND term_months <= 480", name="term_range"),
        CheckConstraint("credit_score IS NULL OR (credit_score BETWEEN 300 AND 900)", name="credit_score_range"),
        Index(None, "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    loan_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. LN-30001")
    customer_id: Mapped[int] = _customer_fk()
    officer_user_id: Mapped[int | None] = _staff_fk("loan officer")
    loan_type: Mapped[LoanType] = mapped_column(str_enum(LoanType, "loan_type"), nullable=False)
    principal_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    interest_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, comment="annual %")
    term_months: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    annual_income: Mapped[Decimal] = mapped_column(MONEY, nullable=False, **pii(Sensitivity.MEDIUM))
    credit_score: Mapped[int | None] = mapped_column(SmallInteger, **pii(Sensitivity.MEDIUM))
    status: Mapped[LoanStatus] = mapped_column(str_enum(LoanStatus, "status"), nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")


class KycDocument(TimestampMixin, Base):
    __tablename__ = "kyc_documents"
    __table_args__ = (Index(None, "status"), MYSQL_TABLE_ARGS)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    document_ref: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, comment="e.g. KYC-50001")
    customer_id: Mapped[int] = _customer_fk()
    document_type: Mapped[KycDocumentType] = mapped_column(
        str_enum(KycDocumentType, "document_type"), nullable=False
    )
    document_number: Mapped[str] = mapped_column(String(32), nullable=False, **pii(Sensitivity.HIGH, "plain text; synthetic only"))
    status: Mapped[KycStatus] = mapped_column(str_enum(KycStatus, "status"), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, comment="UTC")
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, comment="UTC")
    verified_by_user_id: Mapped[int | None] = _staff_fk("compliance reviewer")
    rejection_reason: Mapped[str | None] = mapped_column(String(255))


class CrmNote(TimestampMixin, Base):
    __tablename__ = "crm_notes"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    customer_id: Mapped[int] = _customer_fk()
    author_user_id: Mapped[int | None] = _staff_fk("note author")
    note_text: Mapped[str] = mapped_column(
        Text, nullable=False, **pii(Sensitivity.HIGH, "free text; may contain unstructured PII")
    )
