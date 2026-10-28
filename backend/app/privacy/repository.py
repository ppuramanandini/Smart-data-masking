"""Where policy rules come from.

Repositories return RAW rule mappings. The engine validates every one of them on every evaluation, so
a malformed persisted row makes the decision fail closed instead of being silently skipped or trusted.

* ``SqlPolicyRepository``: the durable source, table ``privacy_policy_rules`` (MySQL). Read-only here.
* ``StaticPolicyRepository``: in-memory rules for tests and tooling. NOT durable and not used by the
  application.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Protocol

from sqlalchemy import Engine, select

from app.models.enums import PrivacyOperation, RoleCode
from app.models.privacy import PrivacyPolicyRule

RawRule = Mapping[str, Any]


class PolicyRepository(Protocol):
    def load(self, role: RoleCode, resource: str, operation: PrivacyOperation) -> Sequence[RawRule]:
        """Active rules for one role, resource and operation. May raise; the engine then denies."""
        ...


class StaticPolicyRepository:
    def __init__(self, rules: Iterable[RawRule]) -> None:
        self._rules = [dict(r) for r in rules]

    def load(self, role: RoleCode, resource: str, operation: PrivacyOperation) -> Sequence[RawRule]:
        return [
            r for r in self._rules
            if r.get("role") == role.value and r.get("resource") == resource and r.get("operation") == operation.value
        ]  # fmt: skip


class SqlPolicyRepository:
    def __init__(self, engine_provider: Callable[[], Engine]) -> None:
        self._engine_provider = engine_provider

    def load(self, role: RoleCode, resource: str, operation: PrivacyOperation) -> Sequence[RawRule]:
        t = PrivacyPolicyRule.__table__.c
        query = (
            select(
                t.id, t.role_code.label("role"), t.resource, t.field_name.label("field"), t.operation,
                t.effect, t.strategy, t.reveal_first, t.reveal_last,
            )  # fmt: skip
            .where(
                t.role_code == role.value,
                t.resource == resource,
                t.operation == operation.value,
                t.is_active.is_(True),
            )
            .order_by(t.id)
        )
        with self._engine_provider().connect() as conn:
            return [dict(row._mapping) for row in conn.execute(query)]
