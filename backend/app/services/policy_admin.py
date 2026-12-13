"""Privacy policy administration (Task 04): the only code that writes ``privacy_policy_rules``.

Every write is validated with the SAME function the engine applies when it loads rules
(``app.privacy.policy.parse_rule``): five approved roles, catalog resources and fields only, the field
kind's strategies, reveal limits, deny rules without a strategy, no unmasked export of personal data.
On top of that:

* an ALLOW rule is refused for a role that cannot reach the dataset at all (no read permission or no
  record scope in ``app.services.protected_data.RESOURCES``): such a rule could never apply and would
  only suggest access that does not exist. DENY rules are always accepted;
* one rule per (role, resource, field, operation), active or not: a conflicting create is 409 with the
  existing rule's id (update or reactivate that rule instead);
* the key (role, resource, field, operation) of a rule cannot change; create a new rule instead;
* ``description`` must not contain recognisable identifiers (the deterministic detector is run on it):
  it is shown in admin screens and is meant to say why a rule exists, never to hold data.

There is no delete: a rule is deactivated, so its history stays visible. Changes take effect on the next
request without a restart, because ``SqlPolicyRepository`` reads the active rules on every evaluation.
Default deny is unchanged: a field without an active ALLOW rule is never returned. Each change and its
``policy_changed`` audit event commit in one transaction.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, func, select, update
from sqlalchemy import insert as sql_insert
from sqlalchemy.exc import IntegrityError

from app.auth.audit import AuditWriter
from app.auth.permissions import permissions_for
from app.core.clock import Clock
from app.models.enums import AuditEventType, AuditOutcome, MaskingStrategy, PolicyEffect, PrivacyOperation, RoleCode
from app.models.privacy import PrivacyPolicyRule
from app.privacy import Principal
from app.privacy.catalog import CATALOG
from app.privacy.source_catalog import BY_RESOURCE, SCOPED_ROLES
from app.privacy.detection import DEFAULT_DETECTOR
from app.privacy.errors import PolicyValidationError
from app.privacy.policy import parse_rule
from app.privacy.strategies import REVEAL_RULES
from app.services.admin_errors import Conflict, InvalidInput, NotFound
from app.services.protected_data import RESOURCES

T = PrivacyPolicyRule.__table__
RULE_COLUMNS = (
    T.c.id, T.c.role_code, T.c.resource, T.c.field_name, T.c.operation, T.c.effect, T.c.strategy,
    T.c.reveal_first, T.c.reveal_last, T.c.is_active, T.c.description, T.c.created_at, T.c.updated_at,
)  # fmt: skip
MUTABLE = ("effect", "strategy", "reveal_first", "reveal_last", "description")


class RuleNotFound(NotFound):
    detail = "Policy rule not found."


class PolicyConflict(Conflict):
    code = "policy_conflict"
    detail = "A rule for this role, dataset, field and operation already exists. Update that rule instead."


class InvalidPolicy(InvalidInput):
    code = "invalid_policy"
    detail = "The policy rule is invalid."


def role_reaches(role: str, resource: str) -> bool:
    """Whether a role can query the dataset at all (resource permission AND a record scope)."""
    spec = RESOURCES.get(resource)
    try:
        code = RoleCode(role)
    except ValueError:
        return False
    source = BY_RESOURCE.get(resource)  # Task 09: imported source datasets (existing gates, fixed record scopes)
    if source is not None:
        return source.gate in permissions_for(code) and code in SCOPED_ROLES
    return spec is not None and spec.read_permission in permissions_for(code) and code in spec.scopes


def _check_description(text: str | None) -> str | None:
    if text is None:
        return None
    text = unicodedata.normalize("NFC", text).strip()
    if not text:
        return None
    if any(unicodedata.category(ch) in ("Cc", "Cf") for ch in text):
        raise InvalidPolicy(errors=[{"loc": ["description"], "code": "control_characters"}])
    if DEFAULT_DETECTOR.detect(text):
        raise InvalidPolicy(
            "description_contains_identifier",
            detail="The description seems to contain an identifier (email, phone, account, ...). Describe the rule, not data.",
            errors=[{"loc": ["description"], "code": "contains_identifier"}],
        )
    return text


def _validate(values: Mapping[str, Any]) -> None:
    raw = {
        "role": values["role_code"], "resource": values["resource"], "field": values["field_name"],
        "operation": values["operation"], "effect": values["effect"], "strategy": values["strategy"],
        "reveal_first": values["reveal_first"], "reveal_last": values["reveal_last"],
    }  # fmt: skip
    try:
        parse_rule(raw)
    except PolicyValidationError as exc:
        raise InvalidPolicy(errors=[{"loc": [p.split(":", 1)[0]], "msg": p.split(":", 1)[-1].strip()[:200]} for p in exc.problems]) from None
    if values["effect"] == PolicyEffect.ALLOW.value and not role_reaches(values["role_code"], values["resource"]):
        raise InvalidPolicy(
            "role_has_no_dataset_access",
            detail="This role has no access to the dataset, so an allow rule could never apply.",
            errors=[{"loc": ["role"], "code": "role_has_no_dataset_access"}],
        )


def _out(row: Any) -> dict[str, Any]:
    d = dict(row._mapping)
    d["role"] = d.pop("role_code")
    d["field"] = d.pop("field_name")
    return d


class PolicyAdminService:
    def __init__(self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock) -> None:
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ reads

    def list(self, *, filters: Mapping[str, Any], limit: int, offset: int) -> tuple[list[dict[str, Any]], bool]:
        q = select(*RULE_COLUMNS)
        column = {"role": T.c.role_code, "resource": T.c.resource, "field": T.c.field_name, "operation": T.c.operation,
                  "effect": T.c.effect, "is_active": T.c.is_active}  # fmt: skip
        for key, value in filters.items():
            if value is not None:
                q = q.where(column[key] == value)
        q = q.order_by(T.c.resource, T.c.role_code, T.c.operation, T.c.field_name, T.c.id).limit(limit + 1).offset(offset)
        with self.engine.connect() as conn:
            rows = [_out(r) for r in conn.execute(q)]
        return rows[:limit], len(rows) > limit

    def get(self, rule_id: int) -> dict[str, Any]:
        with self.engine.connect() as conn:
            return self._get(conn, rule_id)

    @staticmethod
    def _get(conn: Connection, rule_id: int, *, lock: bool = False) -> dict[str, Any]:
        q = select(*RULE_COLUMNS).where(T.c.id == rule_id)
        row = conn.execute(q.with_for_update() if lock else q).first()
        if row is None:
            raise RuleNotFound()
        return _out(row)

    def counts(self) -> dict[str, Any]:
        with self.engine.connect() as conn:
            rows = conn.execute(select(T.c.role_code, T.c.is_active, func.count()).group_by(T.c.role_code, T.c.is_active)).all()
        total = sum(n for _, _, n in rows)
        active = sum(n for _, a, n in rows if a)
        by_role = {r.value: 0 for r in RoleCode} | {role: 0 for role, _, _ in rows}
        for role, is_active, n in rows:
            if is_active:
                by_role[role] += n
        return {"total": total, "active": active, "inactive": total - active, "active_by_role": by_role}

    @staticmethod
    def catalog() -> dict[str, Any]:
        """What a rule may say: roles, operations, effects, strategies with reveal limits, datasets and fields."""
        return {
            "roles": [r.value for r in RoleCode],
            "operations": [o.value for o in PrivacyOperation],
            "effects": [e.value for e in PolicyEffect],
            "strategies": [
                {"strategy": s.value, "max_reveal_first": REVEAL_RULES[s].max_first, "max_reveal_last": REVEAL_RULES[s].max_last,
                 "min_reveal_total": REVEAL_RULES[s].min_total, "max_reveal_total": REVEAL_RULES[s].max_total}
                for s in MaskingStrategy
            ],  # fmt: skip
            "resources": [
                {
                    "resource": resource,
                    "roles_with_access": [r.value for r in RoleCode if role_reaches(r.value, resource)],
                    "fields": [
                        {"field": name, "kind": spec.kind.value,
                         "sensitivity": spec.sensitivity.value if spec.sensitivity else None,
                         "strategies": sorted(s.value for s in spec.strategies)}
                        for name, spec in fields.items()
                    ],  # fmt: skip
                }
                for resource, fields in CATALOG.items()
            ],
        }

    # ------------------------------------------------------------------ writes

    def create(self, actor: Principal, data: Mapping[str, Any], request: Request | None = None) -> dict[str, Any]:
        values = {
            "role_code": data["role"], "resource": data["resource"], "field_name": data["field"],
            "operation": data["operation"], "effect": data["effect"], "strategy": data.get("strategy"),
            "reveal_first": data.get("reveal_first"), "reveal_last": data.get("reveal_last"),
            "is_active": bool(data.get("is_active", True)), "description": _check_description(data.get("description")),
        }  # fmt: skip
        _validate(values)
        key = (T.c.role_code == values["role_code"]) & (T.c.resource == values["resource"]) & (
            T.c.field_name == values["field_name"]) & (T.c.operation == values["operation"])  # fmt: skip
        now = self._clock.now()
        try:
            with self.engine.begin() as conn:
                existing = conn.execute(select(T.c.id).where(key)).scalar()
                if existing is not None:
                    raise PolicyConflict(ref_id=existing)
                rule_id = conn.execute(sql_insert(T).values(**values, created_at=now, updated_at=now)).inserted_primary_key[0]
                self._audit_change(conn, actor, "created", values, rule_id, request)
                return self._get(conn, rule_id)
        except IntegrityError:
            with self.engine.connect() as conn:  # a concurrent create of the same key won
                existing = conn.execute(select(T.c.id).where(key)).scalar()
            raise PolicyConflict(ref_id=existing) from None

    def update(self, actor: Principal, rule_id: int, changes: Mapping[str, Any], request: Request | None = None) -> dict[str, Any]:
        unknown = set(changes) - set(MUTABLE)
        if unknown:  # the request schema already forbids this; kept as a second line of defence
            raise InvalidPolicy(errors=[{"loc": [k], "code": "immutable"} for k in sorted(unknown)])
        with self.engine.begin() as conn:
            current = self._get(conn, rule_id, lock=True)
            values = {
                "role_code": current["role"], "resource": current["resource"], "field_name": current["field"],
                "operation": current["operation"], "effect": current["effect"], "strategy": current["strategy"],
                "reveal_first": current["reveal_first"], "reveal_last": current["reveal_last"],
            }  # fmt: skip
            patch = {k: v for k, v in changes.items() if k != "description"}
            values |= patch
            if "description" in changes:
                patch["description"] = _check_description(changes["description"])
            _validate(values)
            if not patch:
                return current
            conn.execute(update(T).where(T.c.id == rule_id).values(**patch, updated_at=self._clock.now()))
            self._audit_change(conn, actor, "updated", values, rule_id, request)
            return self._get(conn, rule_id)

    def set_active(self, actor: Principal, rule_id: int, active: bool, request: Request | None = None) -> dict[str, Any]:
        """Idempotent: setting the current state again changes nothing and writes no audit event."""
        with self.engine.begin() as conn:
            current = self._get(conn, rule_id, lock=True)
            if current["is_active"] == active:
                return current
            values = {
                "role_code": current["role"], "resource": current["resource"], "field_name": current["field"],
                "operation": current["operation"], "effect": current["effect"], "strategy": current["strategy"],
                "reveal_first": current["reveal_first"], "reveal_last": current["reveal_last"],
            }  # fmt: skip
            if active:
                _validate(values)  # never reactivate a rule the engine would reject
            conn.execute(update(T).where(T.c.id == rule_id).values(is_active=active, updated_at=self._clock.now()))
            self._audit_change(conn, actor, "activated" if active else "deactivated", values, rule_id, request)
            return self._get(conn, rule_id)

    def _audit_change(
        self, conn: Connection, actor: Principal, reason: str, values: Mapping[str, Any], rule_id: int, request: Request | None
    ) -> None:
        self._audit.record_in(
            conn, AuditEventType.POLICY_CHANGED, AuditOutcome.SUCCESS, request=request, actor_user_id=actor.user_id,
            actor_role=actor.role, resource=values["resource"], operation=values["operation"], record_id=str(rule_id),
            reason=f"{reason}:{values['role_code']}:{values['field_name']}",
        )  # fmt: skip
