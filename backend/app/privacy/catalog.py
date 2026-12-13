"""Catalog of the resources and fields the privacy engine knows about.

A resource is a business table; its fields are that table's columns (minus the row timestamps). Each
field has a *kind*, which limits the masking strategies a policy may use for it (an EMAIL mask on a
balance is rejected rather than guessed at). Sensitivity is read from the column's PII classification
(``app.db.base.pii``), so the catalog and the schema cannot disagree.

Anything not in the catalog is unknown and therefore denied.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from sqlalchemy import Table

from app.db.base import Sensitivity
from app.models.banking import CrmNote, Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.bfsi import Account, FraudAlert
from app.models.enums import MaskingStrategy as S


class FieldKind(enum.StrEnum):
    NAME = "name"
    EMAIL = "email"
    PHONE = "phone"
    ACCOUNT = "account"  # account, card and identity-document numbers
    CODE = "code"  # references and enum codes (CUS-1001, retail, ...)
    TEXT = "text"  # short text without expected PII (subject, merchant name, ...)
    FREE_TEXT = "free_text"  # notes and descriptions: may contain unstructured PII, so never partial
    NUMBER = "number"  # ids, amounts, scores
    FLAG = "flag"
    DATETIME = "datetime"


_OPAQUE = frozenset({S.NONE, S.FULL, S.REDACT})

KIND_STRATEGIES: dict[FieldKind, frozenset[S]] = {
    FieldKind.NAME: _OPAQUE | {S.NAME},
    FieldKind.EMAIL: _OPAQUE | {S.EMAIL},
    FieldKind.PHONE: _OPAQUE | {S.PHONE},
    FieldKind.ACCOUNT: _OPAQUE | {S.ACCOUNT},
    FieldKind.CODE: _OPAQUE | {S.PARTIAL},
    FieldKind.TEXT: _OPAQUE | {S.PARTIAL, S.SANITIZE},
    FieldKind.FREE_TEXT: _OPAQUE | {S.SANITIZE},  # SANITIZE: detected identifiers replaced (Task 03)
    FieldKind.NUMBER: _OPAQUE,
    FieldKind.FLAG: _OPAQUE,
    FieldKind.DATETIME: _OPAQUE,
}


@dataclass(frozen=True)
class FieldSpec:
    kind: FieldKind
    sensitivity: Sensitivity | None  # None = not classified as personal data

    @property
    def strategies(self) -> frozenset[S]:
        return KIND_STRATEGIES[self.kind]


K = FieldKind
_FIELD_KINDS: dict[Table, dict[str, FieldKind]] = {
    Customer.__table__: {
        "id": K.NUMBER, "customer_ref": K.CODE, "full_name": K.NAME, "phone": K.PHONE, "email": K.EMAIL,
        "account_number": K.ACCOUNT, "card_number": K.ACCOUNT, "balance": K.NUMBER, "segment": K.CODE,
        "risk_level": K.CODE,
    },
    Transaction.__table__: {
        "id": K.NUMBER, "txn_ref": K.CODE, "customer_id": K.NUMBER, "txn_type": K.CODE, "channel": K.CODE,
        "amount": K.NUMBER, "currency": K.CODE, "counterparty": K.TEXT, "status": K.CODE, "is_flagged": K.FLAG,
        "occurred_at": K.DATETIME,
    },
    SupportTicket.__table__: {
        "id": K.NUMBER, "ticket_ref": K.CODE, "customer_id": K.NUMBER, "assigned_to_user_id": K.NUMBER,
        "subject": K.TEXT, "description": K.FREE_TEXT, "status": K.CODE, "priority": K.CODE,
        "resolved_at": K.DATETIME,
    },
    Loan.__table__: {
        "id": K.NUMBER, "loan_ref": K.CODE, "customer_id": K.NUMBER, "officer_user_id": K.NUMBER,
        "loan_type": K.CODE, "principal_amount": K.NUMBER, "interest_rate": K.NUMBER, "term_months": K.NUMBER,
        "annual_income": K.NUMBER, "credit_score": K.NUMBER, "status": K.CODE, "applied_at": K.DATETIME,
        "decided_at": K.DATETIME,
    },
    KycDocument.__table__: {
        "id": K.NUMBER, "document_ref": K.CODE, "customer_id": K.NUMBER, "document_type": K.CODE,
        "document_number": K.ACCOUNT, "status": K.CODE, "submitted_at": K.DATETIME, "verified_at": K.DATETIME,
        "verified_by_user_id": K.NUMBER, "rejection_reason": K.TEXT,
    },
    CrmNote.__table__: {
        "id": K.NUMBER, "customer_id": K.NUMBER, "author_user_id": K.NUMBER, "note_text": K.FREE_TEXT,
    },
    # Task 07: synthetic BFSI datasets
    Account.__table__: {
        "id": K.NUMBER, "account_ref": K.CODE, "customer_id": K.NUMBER, "account_number": K.ACCOUNT, "account_type": K.CODE,
        "balance": K.NUMBER, "branch_code": K.CODE, "status": K.CODE, "opened_at": K.DATETIME,
    },
    FraudAlert.__table__: {
        "id": K.NUMBER, "alert_ref": K.CODE, "transaction_id": K.NUMBER, "customer_id": K.NUMBER, "alert_type": K.CODE,
        "risk_score": K.NUMBER, "severity": K.CODE, "status": K.CODE, "investigation_status": K.CODE, "detected_at": K.DATETIME,
    },
}  # fmt: skip


def _build() -> dict[str, dict[str, FieldSpec]]:
    catalog: dict[str, dict[str, FieldSpec]] = {}
    for table, kinds in _FIELD_KINDS.items():
        fields = {}
        for name, kind in kinds.items():
            level = table.c[name].info.get("pii")  # KeyError here = catalog out of sync with the model
            fields[name] = FieldSpec(kind, Sensitivity(level) if level else None)
        catalog[table.name] = fields
    return catalog


CATALOG: dict[str, dict[str, FieldSpec]] = _build()


def _register_sources() -> None:
    """Task 09: the nine imported source-dataset tables, as ``src_<table>`` resources (app.privacy.source_catalog)."""
    from app.privacy.source_catalog import SOURCE_TABLES, field_of

    for table in SOURCE_TABLES.values():
        CATALOG[table.resource] = {
            field_of(col): FieldSpec(FieldKind(kind), Sensitivity(level) if level else None) for col, (kind, level) in table.columns.items()
        }


_register_sources()


def field_spec(resource: str, field: str) -> FieldSpec | None:
    return CATALOG.get(resource, {}).get(field)
