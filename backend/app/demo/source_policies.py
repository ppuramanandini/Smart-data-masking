"""Administrator read rules for the nine imported source datasets (Task 09), derived from the column classification.

Only the ``admin`` role gets rules here; Support, Analyst and Fraud get NOTHING (their access to these datasets needs an
explicit administrator decision in Policy Studio). Personal data stays masked for the administrator too:

* not personal data (no sensitivity) -> shown (``none``)
* names -> first letter of each word; phones -> last 4 digits; emails -> first letter + domain; account / card / PAN /
  Aadhaar / SSN numbers -> last 4 characters
* high-sensitivity free-form values (addresses, dates of birth) -> fully masked; free text -> sanitised (identifiers
  replaced); other low / medium values (customer ids, amounts, scores) -> shown

``plan`` shows what would be created; ``apply`` creates only missing rule keys through ``PolicyAdminService`` (validated
and audited like Policy Studio) and never changes or deletes an existing rule.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, select

from app.models.privacy import PrivacyPolicyRule
from app.privacy import Principal
from app.privacy.source_catalog import SOURCE_TABLES, field_of
from app.services.policy_admin import PolicyAdminService


def _strategy(kind: str, level: str | None) -> tuple[str, int | None, int | None]:
    if level is None:
        return ("none", None, None)
    if kind == "name":
        return ("name", 1, None)
    if kind == "phone":
        return ("phone", None, 4)
    if kind == "email":
        return ("email", 1, None)
    if kind == "account":
        return ("account", None, 4)
    if kind == "free_text":
        return ("sanitize", None, None)
    if level == "high":
        return ("full", None, None)
    if kind == "text" and level == "medium":
        return ("sanitize", None, None)
    return ("none", None, None)


def matrix() -> list[dict[str, Any]]:
    rules = []
    for table in SOURCE_TABLES.values():
        for col, (kind, level) in table.columns.items():
            strategy, first, last = _strategy(kind, level)
            rules.append({"role": "admin", "resource": table.resource, "field": field_of(col), "operation": "read", "effect": "allow",
                          "strategy": strategy, "reveal_first": first, "reveal_last": last,
                          "description": "Task 09: administrator read rule for an imported source dataset"})  # fmt: skip
    return rules


def plan(engine: Engine) -> dict[str, Any]:
    t = PrivacyPolicyRule.__table__.c
    with engine.connect() as conn:
        existing = {(r.role_code, r.resource, r.field_name, r.operation) for r in conn.execute(
            select(t.role_code, t.resource, t.field_name, t.operation).where(t.resource.like("src\\_%")))}  # fmt: skip
    rules = matrix()
    create = [r for r in rules if (r["role"], r["resource"], r["field"], r["operation"]) not in existing]
    return {"total": len(rules), "create": create, "present": len(rules) - len(create)}


def apply(engine: Engine, policies: PolicyAdminService, *, actor_id: int) -> int:
    actor = Principal(actor_id, "admin")
    created = 0
    for r in plan(engine)["create"]:
        policies.create(actor, r)
        created += 1
    return created
