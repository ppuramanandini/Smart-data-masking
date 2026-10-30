"""Blind checks: privacy-preserving TRUE/FALSE verification (Task 05).

An agent can confirm something about a customer (e.g. "the card on file ends with the digits the caller
just read out") without ever receiving the stored value. Only rules from ``RULES`` exist: each has a fixed
id, version, input format and evaluation function written in code. The client chooses a rule and supplies
at most one short, format-checked input; it can never send an expression or SQL.

Per run:
1. the rule exists and is active, and the role has the dataset permission it needs;
2. the customer is one the agent works on (``customer_in_scope``), otherwise 404 (indistinguishable from missing);
3. rate limits (they stop guessing a value one candidate at a time): per agent per 10 minutes, and per agent,
   customer and rule per hour. Exceeding them is audited as denied and answered with 429;
4. the stored value is read and compared on the server; only the Boolean leaves this module;
5. one ``blind_check`` audit event (rule, version, result; never the input or the stored value), whose id is
   returned as the activity reference, and a notification.

If the data a rule needs is missing (e.g. no card on file) the result is ``null`` with status ``not_evaluable``,
not FALSE: the check could not be performed.
"""

from __future__ import annotations

import hmac
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, func, select

from app.auth.audit import AuditWriter
from app.auth.permissions import Permission, permissions_for
from app.core.clock import Clock
from app.models.banking import Customer, KycDocument
from app.models.enums import AuditEventType, AuditOutcome, KycStatus, NotificationCategory, NotificationLink
from app.models.security import AuditEvent
from app.privacy import Principal
from app.services.notifications import NotificationService
from app.services.support import customer_in_scope
from app.services.workspace_errors import Forbidden, InvalidInput, NotFound, RateLimited

A = AuditEvent.__table__.c
C = Customer.__table__.c
K = KycDocument.__table__.c
MAX_PER_10_MIN = 10
MAX_PER_RULE_RECORD_HOUR = 3
_DIGITS4 = re.compile(r"^\d{4}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}$")


class NotEvaluable(Exception):
    """The data the rule needs is not there (e.g. no card on file)."""


def _digits(value: str | None) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())  # constant time


def _card_last4(conn: Connection, customer_id: int, value: str | None) -> bool:
    stored = _digits(conn.execute(select(C.card_number).where(C.id == customer_id)).scalar())
    if len(stored) < 4:
        raise NotEvaluable("no_card_on_file")
    return _same(stored[-4:], value or "")


def _phone_last4(conn: Connection, customer_id: int, value: str | None) -> bool:
    stored = _digits(conn.execute(select(C.phone).where(C.id == customer_id)).scalar())
    if len(stored) < 4:
        raise NotEvaluable("no_phone_on_file")
    return _same(stored[-4:], value or "")


def _email_match(conn: Connection, customer_id: int, value: str | None) -> bool:
    stored = (conn.execute(select(C.email).where(C.id == customer_id)).scalar() or "").strip().lower()
    if not stored:
        raise NotEvaluable("no_email_on_file")
    return _same(stored, (value or "").strip().lower())


def _card_on_file(conn: Connection, customer_id: int, _value: str | None) -> bool:
    return len(_digits(conn.execute(select(C.card_number).where(C.id == customer_id)).scalar())) >= 4


def _kyc_verified(conn: Connection, customer_id: int, _value: str | None) -> bool:
    n = conn.execute(
        select(func.count()).where(K.customer_id == customer_id, K.status == KycStatus.VERIFIED.value)
    ).scalar_one()
    return n > 0


@dataclass(frozen=True)
class Rule:
    id: str
    version: int
    name: str
    description: str
    resource: str
    permission: Permission
    input: str | None  # None | "digits4" | "email"
    input_label: str | None
    evaluate: Callable[[Connection, int, str | None], bool]
    active: bool = True
    # Roles that may run the rule. Rules taking an input stated by the customer are for support conversations only:
    # for an analyst they would be an oracle for guessing stored values.
    roles: frozenset[str] = frozenset({"support"})

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "version": self.version, "name": self.name, "description": self.description,
                "resource": self.resource, "input": self.input, "input_label": self.input_label}  # fmt: skip


RULES: dict[str, Rule] = {
    r.id: r
    for r in (
        Rule("card_last4_match", 1, "Card ending matches", "TRUE if the card on file ends with the 4 digits the customer states.",
             "customers", Permission.CUSTOMERS_READ, "digits4", "Last 4 digits stated by the customer", _card_last4),
        Rule("phone_last4_match", 1, "Phone ending matches", "TRUE if the registered phone number ends with the 4 digits the customer states.",
             "customers", Permission.CUSTOMERS_READ, "digits4", "Last 4 digits stated by the customer", _phone_last4),
        Rule("email_match", 1, "Email address matches", "TRUE if the email address the customer states is the registered one (case-insensitive).",
             "customers", Permission.CUSTOMERS_READ, "email", "Email address stated by the customer", _email_match),
        Rule("card_on_file", 1, "Card on file", "TRUE if a card number is registered for the customer.",
             "customers", Permission.CUSTOMERS_READ, None, None, _card_on_file, roles=frozenset({"support", "analyst"})),
        Rule("kyc_verified", 1, "KYC verified", "TRUE if at least one of the customer's KYC documents has status 'verified'.",
             "customers", Permission.CUSTOMERS_READ, None, None, _kyc_verified),
    )  # fmt: skip
}


class BlindCheckService:
    def __init__(self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, notifications: NotificationService) -> None:
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._notifications = notifications

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    def rules(self, principal: Principal) -> list[dict[str, Any]]:
        perms = permissions_for(principal.role)
        return [r.public() for r in RULES.values() if r.active and r.permission in perms and principal.role in r.roles]

    def run(self, principal: Principal, rule_id: str, customer_id: int, value: str | None, request: Request | None) -> dict[str, Any]:
        rule = RULES.get(rule_id)
        if rule is None or not rule.active or rule.permission not in permissions_for(principal.role) or principal.role not in rule.roles:
            raise Forbidden("rule_not_permitted", detail="That verification rule is not available to you.")
        if rule.input == "digits4" and not (value and _DIGITS4.fullmatch(value)):
            raise InvalidInput("invalid_input", errors=[{"loc": ["value"], "code": "format", "message": "exactly 4 digits"}])
        if rule.input == "email" and not (value and _EMAIL.fullmatch(value.strip())):
            raise InvalidInput("invalid_input", errors=[{"loc": ["value"], "code": "format", "message": "an email address"}])
        if rule.input is None and value not in (None, ""):
            raise InvalidInput("invalid_input", errors=[{"loc": ["value"], "code": "unexpected", "message": "this rule takes no input"}])
        now = self._clock.now()
        audit_base = {"request": request, "actor_user_id": principal.user_id, "actor_role": principal.role,
                      "resource": rule.resource, "operation": "verify", "record_id": str(customer_id)}  # fmt: skip
        with self.engine.begin() as conn:
            if principal.role == "support":
                if not customer_in_scope(conn, principal.user_id, customer_id):
                    raise NotFound("record_not_in_scope", detail="Customer not found among the customers assigned to you.")
            elif conn.execute(select(C.id).where(C.id == customer_id)).first() is None:  # analyst: dataset scope (all rows)
                raise NotFound("record_not_in_scope", detail="Customer not found in your data scope.")
            mine = (A.actor_user_id == principal.user_id, A.event_type == AuditEventType.BLIND_CHECK.value)
            recent = conn.execute(select(func.count()).where(*mine, A.occurred_at >= now - timedelta(minutes=10))).scalar_one()
            same = conn.execute(
                select(func.count()).where(*mine, A.record_id == str(customer_id), A.reason.like(f"{rule.id}:%"),
                                           A.occurred_at >= now - timedelta(hours=1))  # fmt: skip
            ).scalar_one()
        if recent >= MAX_PER_10_MIN or same >= MAX_PER_RULE_RECORD_HOUR:
            self._audit.record(AuditEventType.BLIND_CHECK, AuditOutcome.DENIED, reason=f"{rule.id}:v{rule.version}:rate_limited", **audit_base)
            raise RateLimited("blind_check_rate_limited", detail="Too many verification checks. Wait before trying again.")
        with self.engine.begin() as conn:
            try:
                result: bool | None = bool(rule.evaluate(conn, customer_id, value))
                status, reason_code = "completed", "true" if result else "false"
            except NotEvaluable as exc:
                result, status, reason_code = None, "not_evaluable", str(exc)
            event_id = self._audit.record_in(
                conn, AuditEventType.BLIND_CHECK, AuditOutcome.SUCCESS if status == "completed" else AuditOutcome.FAILURE,
                reason=f"{rule.id}:v{rule.version}:{reason_code}", **audit_base,
            )  # fmt: skip
            outcome = "TRUE" if result else "FALSE" if result is False else "not evaluable"
            self._notifications.notify(
                conn, principal.user_id, NotificationCategory.BLIND_CHECK,
                f"Blind check '{rule.name}' (v{rule.version}) on customer #{customer_id}: {outcome}.",
                NotificationLink.CUSTOMER, customer_id,
            )  # fmt: skip
        return {"rule_id": rule.id, "rule_name": rule.name, "rule_version": rule.version, "customer_id": customer_id,
                "result": result, "status": status, "reason_code": reason_code, "executed_at": now, "audit_event_id": event_id}  # fmt: skip
