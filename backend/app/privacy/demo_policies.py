"""DEMONSTRATION privacy policies for local development: ``python -m app.privacy.demo_policies``.

NOT production policy. They exist so the Task 03 endpoints can be tried against synthetic data
(``python -m app.seed``). Real policies must be decided by the bank's data owners and entered through a
reviewed process (policy administration is a later task).

Properties (enforced by tests):
* READ only. There is no EXPORT rule, so every export stays denied.
* Only for (role, resource) pairs whose role holds the resource's read permission and record scope.
* Every catalog field of each such pair has an explicit rule (ALLOW with a strategy, or DENY).
* No HIGH-sensitivity field (account, card and document numbers, CRM notes) is ever unmasked; free text
  is SANITIZEd, never returned as stored.
* Every row is inserted with ``description`` starting ``DEMO policy``.

The loader refuses when ``APP_ENV=production`` and when ``privacy_policy_rules`` already holds any row
(it never edits or deletes rules). All rows are written in one transaction.

Exit codes: 0 ok · 2 configuration problem or production · 3 table not empty · 5 database error
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Engine, insert, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.db.session import build_engine
from app.models.enums import MaskingStrategy as S
from app.models.enums import PolicyEffect, PrivacyOperation, RoleCode
from app.models.privacy import PrivacyPolicyRule
from app.privacy.policy import parse_rule

DESCRIPTION = "DEMO policy (Task 03): development only, not production policy"

R = RoleCode
DENY: tuple[Any, ...] = (None,)
NONE: tuple[Any, ...] = (S.NONE,)
FULL: tuple[Any, ...] = (S.FULL,)
REDACT: tuple[Any, ...] = (S.REDACT,)
SANITIZE: tuple[Any, ...] = (S.SANITIZE,)
NAME1: tuple[Any, ...] = (S.NAME, 1, None)
EMAIL1: tuple[Any, ...] = (S.EMAIL, 1, None)
PHONE4: tuple[Any, ...] = (S.PHONE, None, 4)
LAST4: tuple[Any, ...] = (S.ACCOUNT, None, 4)
FIRST2: tuple[Any, ...] = (S.PARTIAL, 2, None)


def _all(fields: str, rule: tuple[Any, ...]) -> dict[str, tuple[Any, ...]]:
    return {f: rule for f in fields.split()}


# resource -> role -> field -> (strategy[, reveal_first, reveal_last]); (None,) = DENY
DEMO_POLICY: dict[str, dict[RoleCode, dict[str, tuple[Any, ...]]]] = {
    "customers": {
        R.ADMIN: {**_all("id customer_ref segment risk_level", NONE), "full_name": NAME1, "phone": REDACT,
                  "email": EMAIL1, "account_number": LAST4, "card_number": REDACT, "balance": FULL},
        R.SUPPORT: {**_all("id customer_ref segment", NONE), "full_name": NAME1, "phone": PHONE4, "email": EMAIL1,
                    "account_number": LAST4, "card_number": REDACT, "balance": REDACT, "risk_level": DENY},
        R.ANALYST: {**_all("id segment risk_level balance", NONE), "customer_ref": FULL, "full_name": FULL,
                    "phone": REDACT, "email": REDACT, "account_number": FULL, "card_number": REDACT},
        R.FRAUD: {**_all("id customer_ref segment risk_level balance", NONE), "full_name": NAME1, "phone": PHONE4,
                  "email": EMAIL1, "account_number": LAST4, "card_number": LAST4},
        R.LOAN: {**_all("id customer_ref segment risk_level balance", NONE), "full_name": NAME1, "phone": REDACT,
                 "email": REDACT, "account_number": LAST4, "card_number": REDACT},
    },
    "transactions": {
        R.SUPPORT: {**_all("id txn_ref customer_id txn_type channel amount currency status is_flagged occurred_at", NONE),
                    "counterparty": FIRST2},
        R.ANALYST: {**_all("id customer_id txn_type channel amount currency status is_flagged occurred_at", NONE),
                    "txn_ref": FULL, "counterparty": FULL},
        R.FRAUD: _all("id txn_ref customer_id txn_type channel amount currency counterparty status is_flagged occurred_at", NONE),
    },
    "support_tickets": {
        R.SUPPORT: {**_all("id ticket_ref customer_id assigned_to_user_id subject status priority resolved_at", NONE),
                    "description": SANITIZE},
    },
    "loans": {
        R.LOAN: _all("id loan_ref customer_id officer_user_id loan_type principal_amount interest_rate term_months "
                     "annual_income credit_score status applied_at decided_at", NONE),
        # Analytics without identity: no customer link, no officer, no reference.
        R.ANALYST: {**_all("id loan_type principal_amount interest_rate term_months annual_income credit_score "
                           "status applied_at decided_at", NONE),
                    "loan_ref": FULL, "customer_id": DENY, "officer_user_id": DENY},
    },
    "kyc_documents": {
        R.ADMIN: {**_all("id document_ref customer_id document_type status submitted_at verified_at verified_by_user_id", NONE),
                  "document_number": LAST4, "rejection_reason": SANITIZE},
        R.FRAUD: {**_all("id document_ref customer_id document_type status submitted_at verified_at", NONE),
                  "document_number": LAST4, "rejection_reason": SANITIZE, "verified_by_user_id": DENY},
        R.LOAN: {**_all("id document_ref customer_id document_type status submitted_at verified_at", NONE),
                 "document_number": REDACT, "rejection_reason": SANITIZE, "verified_by_user_id": DENY},
    },
    "crm_notes": {
        R.SUPPORT: {**_all("id customer_id author_user_id", NONE), "note_text": SANITIZE},
    },
}  # fmt: skip


def demo_rules() -> list[dict[str, Any]]:
    """The demo policy as raw rule mappings (engine format), in a stable order."""
    rules = []
    for resource, roles in DEMO_POLICY.items():
        for role, fields in roles.items():
            for name, spec in fields.items():
                strategy, first, last = (*spec, None, None)[:3]
                rules.append({
                    "role": role.value, "resource": resource, "field": name, "operation": PrivacyOperation.READ.value,
                    "effect": (PolicyEffect.DENY if strategy is None else PolicyEffect.ALLOW).value,
                    "strategy": None if strategy is None else strategy.value, "reveal_first": first, "reveal_last": last,
                })  # fmt: skip
    return rules


class DemoRefused(RuntimeError):
    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def load_demo_policies(engine: Engine, settings: Settings) -> int:
    """Insert the demo policy into an EMPTY ``privacy_policy_rules`` table. Returns the number of rows."""
    if settings.app_env == "production":
        raise DemoRefused("Refusing to load DEMO policies with APP_ENV=production.", 2)
    rules = [parse_rule(r) for r in demo_rules()]  # never write a rule the engine would reject
    t = PrivacyPolicyRule.__table__
    with engine.begin() as conn:
        if conn.execute(select(t.c.id).limit(1)).first() is not None:
            raise DemoRefused(
                "Refusing: privacy_policy_rules already contains rules. This command never edits or deletes rules.", 3
            )
        conn.execute(insert(t), [
            {
                "role_code": r.role.value, "resource": r.resource, "field_name": r.field, "operation": r.operation.value,
                "effect": r.effect.value, "strategy": r.strategy.value if r.strategy else None,
                "reveal_first": r.reveal_first, "reveal_last": r.reveal_last, "is_active": True, "description": DESCRIPTION,
            }
            for r in rules
        ])  # fmt: skip
    return len(rules)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.privacy.demo_policies", description="Load DEMO privacy policies (development only).")
    p.add_argument("--dry-run", action="store_true", help="validate and print counts without touching the database")
    args = p.parse_args(argv)
    rules = demo_rules()
    print(f"DEMO privacy policy: {len(rules)} read rules (no export rules). Development only.")
    if args.dry_run:
        for resource, roles in DEMO_POLICY.items():
            print(f"  {resource:<16} roles: {', '.join(r.value for r in roles)}")
        print("Dry run: nothing written.")
        return 0
    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"error: invalid configuration:\n{exc}", file=sys.stderr)
        return 2
    if settings.database_url is None:
        print("error: DATABASE_URL is not set (see backend/.env.example)", file=sys.stderr)
        return 2
    engine = build_engine(settings.database_url, settings, null_pool=True)
    try:
        n = load_demo_policies(engine, settings)
    except DemoRefused as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.exit_code
    except SQLAlchemyError as exc:
        print(f"error: database operation failed ({type(getattr(exc, 'orig', None) or exc).__name__}); nothing was "
              "changed. Is the schema at the current head (python -m alembic upgrade head)?", file=sys.stderr)  # fmt: skip
        return 5
    finally:
        engine.dispose()
    print(f"Loaded {n} DEMO policy rules.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
