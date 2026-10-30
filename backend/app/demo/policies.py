"""The BFSI demonstration policy matrix (Task 07), in the privacy engine's own rule format.

How the requested permissions map onto the existing engine (no second policy engine):

* **read / query**: an ALLOW rule for operation ``read``; the value is masked with the rule's strategy. No rule =
  denied (default deny), e.g. phone and email for the analyst, balance for support.
* **filter / sort / aggregate / group / join**: permitted only when the read strategy is ``none`` (the engine and the
  analyst planner refuse computation on masked fields, because the result would reveal hidden values).
* **export**: a separate ALLOW rule for operation ``export`` (read never implies export); the engine refuses unmasked
  export of a personal-data field, so balances, names and contact details are never exportable here.
* **temporary access**: any catalog field of a dataset the role may read (two approvers, 30 minutes; Task 05).

``plan`` reports, per rule key (role, dataset, field, operation), whether a rule already exists (kept unchanged, even
if it differs) or would be created. ``apply`` creates only the missing ones through ``PolicyAdminService`` (validated
like Policy Studio, audited as ``policy_changed`` under the named administrator). Nothing is updated or deleted.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, select

from app.models.privacy import PrivacyPolicyRule
from app.privacy import Principal
from app.services.policy_admin import PolicyAdminService

N = ("none", None, None)
FULL = ("full", None, None)
SAN = ("sanitize", None, None)
LAST4_ACCOUNT = ("account", None, 4)
LAST4_PHONE = ("phone", None, 4)
EMAIL1 = ("email", 1, None)
NAME1 = ("name", 1, None)
CODE_PARTIAL = ("partial", 2, 2)

READ: dict[str, dict[str, dict[str, tuple[str, int | None, int | None]]]] = {
    "admin": {
        "customers": {"id": N, "customer_ref": N, "full_name": N, "phone": LAST4_PHONE, "email": EMAIL1, "account_number": LAST4_ACCOUNT,
                      "card_number": LAST4_ACCOUNT, "balance": N, "segment": N, "risk_level": N},
        "accounts": {"id": N, "account_ref": N, "customer_id": N, "account_number": LAST4_ACCOUNT, "account_type": N, "balance": N,
                     "branch_code": N, "status": N, "opened_at": N},
        "transactions": {f: N for f in ("id", "txn_ref", "customer_id", "txn_type", "channel", "amount", "currency", "counterparty",
                                         "status", "is_flagged", "occurred_at")},
        "loans": {f: N for f in ("id", "loan_ref", "customer_id", "officer_user_id", "loan_type", "principal_amount", "interest_rate",
                                 "term_months", "annual_income", "credit_score", "status", "applied_at", "decided_at")},
        "fraud_alerts": {f: N for f in ("id", "alert_ref", "transaction_id", "customer_id", "alert_type", "risk_score", "severity",
                                        "status", "investigation_status", "detected_at")},
        "support_tickets": {"id": N, "ticket_ref": N, "customer_id": N, "assigned_to_user_id": N, "subject": N, "description": SAN,
                            "status": N, "priority": N, "resolved_at": N},
        "crm_notes": {"id": N, "customer_id": N, "author_user_id": N, "note_text": SAN},
        "kyc_documents": {"id": N, "document_ref": N, "customer_id": N, "document_type": N, "document_number": LAST4_ACCOUNT,
                          "status": N, "submitted_at": N, "verified_at": N, "verified_by_user_id": N, "rejection_reason": SAN},
    },
    "support": {  # assigned customers only (record scope); no balance, no KYC
        "customers": {"id": N, "customer_ref": CODE_PARTIAL, "full_name": N, "phone": LAST4_PHONE, "email": EMAIL1,
                      "account_number": LAST4_ACCOUNT, "card_number": LAST4_ACCOUNT, "segment": N},
        "accounts": {"id": N, "account_ref": N, "customer_id": N, "account_number": LAST4_ACCOUNT, "account_type": N, "status": N,
                     "branch_code": N},
        "transactions": {f: N for f in ("id", "txn_ref", "customer_id", "txn_type", "channel", "amount", "currency", "counterparty",
                                         "status", "occurred_at")},
        "support_tickets": {"id": N, "ticket_ref": N, "customer_id": N, "assigned_to_user_id": N, "subject": N, "description": SAN,
                            "status": N, "priority": N, "resolved_at": N},
        "crm_notes": {"id": N, "customer_id": N, "author_user_id": N, "note_text": SAN},
    },
    "analyst": {  # masked or aggregate analysis; no contact details, no KYC
        "customers": {"id": N, "customer_ref": CODE_PARTIAL, "full_name": FULL, "account_number": FULL, "card_number": FULL,
                      "balance": N, "segment": N, "risk_level": N},
        "accounts": {"id": N, "account_ref": CODE_PARTIAL, "customer_id": N, "account_number": FULL, "account_type": N, "balance": N,
                     "branch_code": N, "status": N, "opened_at": N},
        "transactions": {"id": N, "txn_ref": N, "customer_id": N, "txn_type": N, "channel": N, "amount": N, "currency": N,
                         "counterparty": FULL, "status": N, "is_flagged": N, "occurred_at": N},
        "loans": {"id": N, "loan_ref": N, "customer_id": N, "loan_type": N, "principal_amount": N, "interest_rate": N,
                  "term_months": N, "annual_income": FULL, "credit_score": N, "status": N, "applied_at": N, "decided_at": N},
        "fraud_alerts": {f: N for f in ("id", "alert_ref", "transaction_id", "customer_id", "alert_type", "risk_score", "severity",
                                        "status", "investigation_status", "detected_at")},
    },
    # Task 08: the fraud investigator. Transactions and alerts are visible unmasked (the deterministic checks compute on
    # them); identity and contact data stay masked; no income or credit score; free text sanitised; no export rules.
    "fraud": {
        "customers": {"id": N, "customer_ref": N, "full_name": NAME1, "phone": LAST4_PHONE, "email": EMAIL1, "account_number": LAST4_ACCOUNT,
                      "card_number": LAST4_ACCOUNT, "balance": N, "segment": N, "risk_level": N},
        "accounts": {"id": N, "account_ref": N, "customer_id": N, "account_number": LAST4_ACCOUNT, "account_type": N, "balance": N,
                     "branch_code": N, "status": N, "opened_at": N},
        "transactions": {f: N for f in ("id", "txn_ref", "customer_id", "txn_type", "channel", "amount", "currency", "counterparty",
                                         "status", "is_flagged", "occurred_at")},
        "fraud_alerts": {f: N for f in ("id", "alert_ref", "transaction_id", "customer_id", "alert_type", "risk_score", "severity",
                                        "status", "investigation_status", "detected_at")},
        "loans": {"id": N, "loan_ref": N, "customer_id": N, "loan_type": N, "principal_amount": N, "status": N, "applied_at": N},
        "support_tickets": {"id": N, "ticket_ref": N, "customer_id": N, "subject": N, "description": SAN, "status": N, "priority": N,
                            "resolved_at": N},
        "kyc_documents": {"id": N, "document_ref": N, "customer_id": N, "document_type": N, "document_number": LAST4_ACCOUNT,
                          "status": N, "submitted_at": N, "verified_at": N},
    },
}  # fmt: skip

# Analyst exports: non-personal fields only (the engine forbids unmasked export of personal data). Fields that are
# readable but have no export rule (e.g. transactions.counterparty, customer_id) make an export fail: the demo of a
# denied export.
EXPORT: dict[str, dict[str, dict[str, tuple[str, int | None, int | None]]]] = {
    "analyst": {
        "transactions": {f: N for f in ("id", "txn_ref", "txn_type", "channel", "amount", "currency", "status", "occurred_at")},
        "accounts": {f: N for f in ("account_type", "branch_code", "status")},
        "loans": {f: N for f in ("loan_type", "principal_amount", "interest_rate", "term_months", "status")},
        "fraud_alerts": {f: N for f in ("alert_type", "risk_score", "severity", "status", "investigation_status")},
        "customers": {f: N for f in ("segment", "risk_level")},
    },
}  # fmt: skip


def matrix() -> list[dict[str, Any]]:
    rules = []
    for operation, spec in (("read", READ), ("export", EXPORT)):
        for role, datasets in spec.items():
            for resource, fields in datasets.items():
                for field, (strategy, first, last) in fields.items():
                    rules.append({"role": role, "resource": resource, "field": field, "operation": operation, "effect": "allow",
                                  "strategy": strategy, "reveal_first": first, "reveal_last": last,
                                  "description": "Task 07 BFSI demo policy (synthetic data)"})  # fmt: skip
    return rules


def _existing(engine: Engine) -> dict[tuple[str, str, str, str], dict[str, Any]]:
    t = PrivacyPolicyRule.__table__.c
    with engine.connect() as conn:
        rows = conn.execute(select(t.role_code, t.resource, t.field_name, t.operation, t.strategy, t.reveal_first, t.reveal_last,
                                   t.effect, t.is_active)).all()  # fmt: skip
    return {(r.role_code, r.resource, r.field_name, r.operation): dict(r._mapping) for r in rows}


def plan(engine: Engine) -> dict[str, Any]:
    existing = _existing(engine)
    create, same, differs = [], 0, []
    for r in matrix():
        cur = existing.get((r["role"], r["resource"], r["field"], r["operation"]))
        if cur is None:
            create.append(r)
        elif (cur["effect"], cur["strategy"], cur["reveal_first"], cur["reveal_last"], bool(cur["is_active"])) == (
            r["effect"], r["strategy"], r["reveal_first"], r["reveal_last"], True
        ):
            same += 1
        else:
            differs.append(r)
    return {"total": len(matrix()), "create": create, "already_same": same, "kept_different": differs}


def apply(engine: Engine, policies: PolicyAdminService, *, actor_id: int, confirm: bool) -> int:
    if not confirm:
        return 0
    actor = Principal(actor_id, "admin")
    created = 0
    for r in plan(engine)["create"]:
        policies.create(actor, r)
        created += 1
    return created
