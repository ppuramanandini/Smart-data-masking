"""Privacy policy rules: validated representation and conflict resolution.

A rule says, for one (role, resource, field, operation): ALLOW with a masking strategy (and reveal
counts where the strategy takes them), or DENY. There are no wildcards: every field needs its own rule,
and a field without one is denied.

Validation (``parse_rule``) rejects
  * unknown roles (only the five approved roles), operations, effects and strategies;
  * malformed identifiers (``[a-z][a-z0-9_]*``, at most 64 characters) and resources/fields that are
    not in the catalog;
  * DENY rules that carry a strategy or reveal counts, ALLOW rules without a strategy;
  * a strategy the field's kind does not support (e.g. EMAIL on a balance);
  * reveal counts outside the strategy's limits (see ``strategies.REVEAL_RULES``);
  * unsafe combinations: unmasked (NONE) EXPORT of any field classified as personal data.

Precedence when several rules match the same field (``resolve``). Not possible for persisted rules,
which are unique per key, but defined so the result is always deterministic and conservative:
  1. any DENY wins;
  2. identical ALLOW rules collapse into one;
  3. differing ALLOW rules resolve to REDACT if any of them redacts, otherwise to FULL.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, StrictInt, StringConstraints, ValidationError, model_validator

from app.models.enums import MaskingStrategy, PolicyEffect, PrivacyOperation, RoleCode
from app.privacy.catalog import field_spec
from app.privacy.errors import PolicyValidationError
from app.privacy.strategies import reveal_problem

IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
IDENTIFIER = re.compile(IDENTIFIER_PATTERN)
Identifier = Annotated[str, StringConstraints(pattern=IDENTIFIER_PATTERN, max_length=64)]


class PolicyRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    id: StrictInt | None = None
    role: RoleCode
    resource: Identifier
    field: Identifier
    operation: PrivacyOperation
    effect: PolicyEffect
    strategy: MaskingStrategy | None = None
    reveal_first: StrictInt | None = None
    reveal_last: StrictInt | None = None

    @model_validator(mode="after")
    def _check(self) -> PolicyRule:
        spec = field_spec(self.resource, self.field)
        if spec is None:
            raise ValueError("resource/field is not in the privacy catalog")
        if self.effect is PolicyEffect.DENY:
            if self.strategy is not None or self.reveal_first is not None or self.reveal_last is not None:
                raise ValueError("a deny rule must not have a strategy or reveal counts")
            return self
        if self.strategy is None:
            raise ValueError("an allow rule needs a masking strategy")
        if self.strategy not in spec.strategies:
            raise ValueError(f"strategy {self.strategy.value} is not supported for {spec.kind.value} fields")
        if problem := reveal_problem(self.strategy, self.reveal_first, self.reveal_last):
            raise ValueError(problem)
        if self.operation is PrivacyOperation.EXPORT and self.strategy is MaskingStrategy.NONE and spec.sensitivity:
            raise ValueError("unmasked export of a personal-data field is not allowed")
        return self


def parse_rule(data: Mapping[str, Any] | PolicyRule) -> PolicyRule:
    """Validate one rule. The error lists locations and messages only, never the submitted values."""
    if isinstance(data, PolicyRule):
        return data
    try:
        return PolicyRule.model_validate(dict(data))
    except ValidationError as exc:
        problems = [f"{'.'.join(map(str, e['loc'])) or 'rule'}: {e['msg']}" for e in exc.errors(include_input=False)]
        raise PolicyValidationError(problems) from None
    except (TypeError, ValueError):
        raise PolicyValidationError(["rule: not a mapping"]) from None


@dataclass(frozen=True)
class Resolution:
    effect: PolicyEffect
    strategy: MaskingStrategy | None
    reveal_first: int | None
    reveal_last: int | None
    conflict: bool


def resolve(rules: list[PolicyRule]) -> Resolution:
    """Combine the rules for ONE field (see the module docstring for the precedence)."""
    if not rules:
        raise ValueError("resolve() needs at least one rule")
    if any(r.effect is PolicyEffect.DENY for r in rules):
        return Resolution(PolicyEffect.DENY, None, None, None, conflict=len(rules) > 1)
    variants = {(r.strategy, r.reveal_first, r.reveal_last) for r in rules}
    if len(variants) == 1:
        strategy, first, last = variants.pop()
        return Resolution(PolicyEffect.ALLOW, strategy, first, last, conflict=False)
    restrictive = MaskingStrategy.REDACT if any(s is MaskingStrategy.REDACT for s, _, _ in variants) else MaskingStrategy.FULL
    return Resolution(PolicyEffect.ALLOW, restrictive, None, None, conflict=True)
