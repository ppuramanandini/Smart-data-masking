"""Response and query schemas for the privacy-protected business-data endpoints (Task 03).

Every item model is an explicit ALLOWLIST of the resource's catalog fields (``extra="forbid"``): a key
outside it makes the response fail instead of leaking. All fields are optional because a field the
caller may not see is OMITTED (routes serialise with ``exclude_unset``), never returned as null.
A masked value is a string, so each field also accepts ``str``. ``fields`` in the envelope says which
masking strategy produced each returned field (``none`` = the stored value).

Query models also forbid unknown parameters, so ``?unmask=true`` or ``?role=admin`` is rejected (422)
rather than silently ignored.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    AccountStatus,
    AccountType,
    CustomerSegment,
    FraudAlertStatus,
    FraudAlertType,
    FraudSeverity,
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
from app.services.protected_data import DEFAULT_LIMIT, MAX_LIMIT, MAX_OFFSET

MAX_ID = 2**63 - 1  # BIGINT
Id = int | str | None
Text = str | None
Money = Decimal | str | None
Number = int | Decimal | str | None
Stamp = datetime | str | None


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CustomerOut(_Item):
    id: Id = None
    customer_ref: Text = None
    full_name: Text = None
    phone: Text = None
    email: Text = None
    account_number: Text = None
    card_number: Text = None
    balance: Money = None
    segment: Text = None
    risk_level: Text = None


class TransactionOut(_Item):
    id: Id = None
    txn_ref: Text = None
    customer_id: Id = None
    txn_type: Text = None
    channel: Text = None
    amount: Money = None
    currency: Text = None
    counterparty: Text = None
    status: Text = None
    is_flagged: bool | str | None = None
    occurred_at: Stamp = None


class SupportTicketOut(_Item):
    id: Id = None
    ticket_ref: Text = None
    customer_id: Id = None
    assigned_to_user_id: Id = None
    subject: Text = None
    description: Text = None
    status: Text = None
    priority: Text = None
    resolved_at: Stamp = None


class LoanOut(_Item):
    id: Id = None
    loan_ref: Text = None
    customer_id: Id = None
    officer_user_id: Id = None
    loan_type: Text = None
    principal_amount: Money = None
    interest_rate: Money = None
    term_months: Number = None
    annual_income: Money = None
    credit_score: Number = None
    status: Text = None
    applied_at: Stamp = None
    decided_at: Stamp = None


class KycDocumentOut(_Item):
    id: Id = None
    document_ref: Text = None
    customer_id: Id = None
    document_type: Text = None
    document_number: Text = None
    status: Text = None
    submitted_at: Stamp = None
    verified_at: Stamp = None
    verified_by_user_id: Id = None
    rejection_reason: Text = None


class CrmNoteOut(_Item):
    id: Id = None
    customer_id: Id = None
    author_user_id: Id = None
    note_text: Text = None


T = TypeVar("T", bound=_Item)


class DataPage(BaseModel, Generic[T]):
    items: list[T]
    fields: dict[str, str] = Field(description="returned field -> masking strategy applied")
    limit: int
    offset: int
    has_more: bool


class DataItem(BaseModel, Generic[T]):
    item: T
    fields: dict[str, str] = Field(description="returned field -> masking strategy applied")


# ---------------------------------------------------------------------------------------- queries


class AccountOut(_Item):  # Task 07
    id: Id = None
    account_ref: Text = None
    customer_id: Id = None
    account_number: Text = None
    account_type: Text = None
    balance: Money = None
    branch_code: Text = None
    status: Text = None
    opened_at: Stamp = None


class FraudAlertOut(_Item):  # Task 07
    id: Id = None
    alert_ref: Text = None
    transaction_id: Id = None
    customer_id: Id = None
    alert_type: Text = None
    risk_score: Number = None
    severity: Text = None
    status: Text = None
    investigation_status: Text = None
    detected_at: Stamp = None


class NoQuery(BaseModel):
    """Detail endpoints take no query parameters at all."""

    model_config = ConfigDict(extra="forbid")


class PageQuery(NoQuery):
    limit: int = Field(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)


class CustomerQuery(PageQuery):
    segment: CustomerSegment | None = None
    risk_level: RiskLevel | None = None


class TransactionQuery(PageQuery):
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)
    status: TransactionStatus | None = None
    txn_type: TransactionType | None = None
    channel: TransactionChannel | None = None
    is_flagged: bool | None = None


class SupportTicketQuery(PageQuery):
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)
    status: TicketStatus | None = None
    priority: TicketPriority | None = None


class LoanQuery(PageQuery):
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)
    status: LoanStatus | None = None
    loan_type: LoanType | None = None


class KycDocumentQuery(PageQuery):
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)
    status: KycStatus | None = None
    document_type: KycDocumentType | None = None


class CrmNoteQuery(PageQuery):
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)


class AccountQuery(PageQuery):  # Task 07
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)
    status: AccountStatus | None = None
    account_type: AccountType | None = None


class FraudAlertQuery(PageQuery):  # Task 07
    customer_id: int | None = Field(None, ge=1, le=MAX_ID)
    severity: FraudSeverity | None = None
    status: FraudAlertStatus | None = None
    alert_type: FraudAlertType | None = None
