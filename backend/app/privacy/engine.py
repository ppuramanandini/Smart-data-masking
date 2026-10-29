"""The deterministic privacy engine: decides, per field, whether a caller may receive it and how masked.

Inputs and trust
----------------
* ``Principal``: who is asking. Built ONLY from the server-side session (``Principal.from_session``);
  its role is the role stored in the database for the session's user.
* ``AccessRequest``: what is being asked for (resource, operation, fields, optional per-field views).
  It is the only part a client may influence, and it cannot carry a role, user id, permission or rule
  (``extra="forbid"``). A requested view may only make a field MORE restricted (FULL or REDACT); asking
  for anything else, in particular NONE (unmasked), denies that field.
* Policy rules come from a ``PolicyRepository`` (MySQL in the application). No LLM, agent, prompt or
  frontend output is an input to a decision.

Default deny
------------
Every path that is not an explicit, valid ALLOW rule ends in a denial: unknown or retired role, invalid
operation, unknown resource or field, no rules for the role/resource/operation, no rule for a field, a
malformed or unsafe rule anywhere in the matching set (the whole request is denied), the repository
failing, or any unexpected error during evaluation. Denied fields are left out of the output entirely.

Separation of concerns
----------------------
``evaluate`` only decides (no data, no side effects). ``protect`` / ``protect_many`` take a decision,
apply masking to the ALLOWED fields only, and write one ``data_access`` audit event. If masking a value
fails, that field becomes ``REDACTED``; it never falls back to the stored value. If the audit write
fails, the exception propagates and no data is returned.

``protect_query`` (Task 03) is the same pipeline for data that has not been fetched yet: the decision is
made first, the caller's ``fetch`` callback receives only the ALLOWED field names (so denied columns are
never even selected), and the decision never leaves the engine before masking. It also refuses query
filters on fields the caller may not see unmasked: filtering on a value reveals it.

Audit events carry ids, role, resource, operation, outcome, a reason code and the request id, never
field values.
"""

from __future__ import annotations

import enum
import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from fastapi import Request
from pydantic import BaseModel, ConfigDict, Field

from app.auth.permissions import permissions_for
from app.models.enums import AuditEventType, AuditOutcome, MaskingStrategy, PolicyEffect, PrivacyOperation, RoleCode
from app.privacy.catalog import CATALOG
from app.privacy.errors import PolicyValidationError, PrivacyError
from app.privacy.policy import IDENTIFIER, PolicyRule, parse_rule, resolve
from app.privacy.repository import PolicyRepository
from app.privacy.strategies import REDACTED, apply_strategy

log = logging.getLogger("nishjay.privacy")

MAX_FIELDS = 64
RESTRICTIVE_VIEWS = frozenset({MaskingStrategy.FULL, MaskingStrategy.REDACT})


class Reason(enum.StrEnum):
    """Safe, machine-readable reason codes (stored in ``audit_events.reason``)."""

    ALLOWED = "allowed"
    PARTIALLY_DENIED = "partially_denied"
    ALL_FIELDS_DENIED = "all_fields_denied"
    CONFLICT_RESOLVED = "conflict_resolved"
    UNKNOWN_ROLE = "unknown_role"
    INVALID_OPERATION = "invalid_operation"
    UNKNOWN_RESOURCE = "unknown_resource"
    UNKNOWN_FIELD = "unknown_field"
    INVALID_REQUEST = "invalid_request"
    NO_POLICY = "no_policy"
    NO_FIELD_RULE = "no_field_rule"
    DENIED_BY_POLICY = "denied_by_policy"
    INVALID_POLICY = "invalid_policy"
    UNMASK_NOT_PERMITTED = "unmask_not_permitted"
    VIEW_NOT_PERMITTED = "view_not_permitted"
    POLICY_UNAVAILABLE = "policy_unavailable"
    EVALUATION_ERROR = "evaluation_error"
    MASKING_FAILED = "masking_failed"
    FILTER_NOT_PERMITTED = "filter_not_permitted"  # Task 03: filter on a field not visible unmasked
    DATA_UNAVAILABLE = "data_unavailable"  # Task 03: the data store failed while fetching
    NOT_FOUND = "not_found"  # Task 03: no such record, or outside the caller's record scope


FAILURE_REASONS = frozenset(
    {Reason.INVALID_POLICY, Reason.POLICY_UNAVAILABLE, Reason.EVALUATION_ERROR, Reason.DATA_UNAVAILABLE}
)

Fetch = Callable[[tuple[str, ...]], Iterable[Mapping[str, Any]]]


class DataUnavailableError(PrivacyError):
    """``protect_query``'s fetch failed. Already audited; carries no detail from the original error."""


@dataclass(frozen=True)
class Principal:
    user_id: int
    role: str

    @classmethod
    def from_session(cls, ctx: Any) -> Principal:
        """From an authenticated ``SessionContext``: the role is the database role of the session's user."""
        return cls(user_id=ctx.user_id, role=ctx.role)


class AccessRequest(BaseModel):
    """What the caller asks for. Contains no identity or authorisation data, by construction."""

    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    resource: str = Field(max_length=64)
    operation: str = Field(max_length=16)
    fields: tuple[str, ...] | None = Field(default=None, max_length=MAX_FIELDS)  # None = every catalog field
    views: dict[str, str] = Field(default_factory=dict, max_length=MAX_FIELDS)  # field -> requested strategy


@dataclass(frozen=True)
class FieldDecision:
    field: str
    allowed: bool
    reason: Reason
    strategy: MaskingStrategy | None = None
    reveal_first: int | None = None
    reveal_last: int | None = None


@dataclass(frozen=True)
class AccessDecision:
    role: str
    resource: str
    operation: str
    allowed: bool  # True when at least one requested field may be returned
    reason: Reason
    fields: tuple[FieldDecision, ...] = ()

    def field(self, name: str) -> FieldDecision | None:
        return next((f for f in self.fields if f.field == name), None)

    @property
    def allowed_fields(self) -> tuple[str, ...]:
        return tuple(f.field for f in self.fields if f.allowed)


@dataclass(frozen=True)
class ProtectedResult:
    decision: AccessDecision
    records: list[dict[str, Any]] = field(default_factory=list)
    reason: Reason = Reason.ALLOWED  # final reason as audited (e.g. masking_failed)


class AuditSink(Protocol):
    def record(self, event_type: AuditEventType, outcome: AuditOutcome, **kwargs: Any) -> None: ...


def _deny_all(role: str, request: Any, reason: Reason, fields: Sequence[str] = ()) -> AccessDecision:
    return AccessDecision(
        role=role, resource=str(getattr(request, "resource", ""))[:64],
        operation=str(getattr(request, "operation", ""))[:16], allowed=False, reason=reason,
        fields=tuple(FieldDecision(f, False, reason) for f in fields),
    )  # fmt: skip


class PrivacyEngine:
    def __init__(self, repository: PolicyRepository, audit: AuditSink) -> None:
        self._repository = repository
        self._audit = audit

    # ------------------------------------------------------------------ decision

    def evaluate(self, principal: Principal, request: AccessRequest) -> AccessDecision:
        """Pure decision. Never raises: any failure is a denial with a reason code."""
        try:
            return self._evaluate(principal, request)
        except Exception as exc:  # noqa: BLE001 - fail closed on anything unexpected
            log.warning("privacy evaluation error (%s)", type(exc).__name__)
            return _deny_all(str(principal.role), request, Reason.EVALUATION_ERROR)

    def _evaluate(self, principal: Principal, request: AccessRequest) -> AccessDecision:
        role_value = str(principal.role)
        if not isinstance(request, AccessRequest):
            return _deny_all(role_value, request, Reason.INVALID_REQUEST)
        try:
            role = RoleCode(principal.role)
        except ValueError:
            return _deny_all(role_value, request, Reason.UNKNOWN_ROLE)
        if not permissions_for(role):
            return _deny_all(role_value, request, Reason.UNKNOWN_ROLE)
        try:
            operation = PrivacyOperation(request.operation)
        except ValueError:
            return _deny_all(role_value, request, Reason.INVALID_OPERATION)
        if not IDENTIFIER.match(request.resource) or request.resource not in CATALOG:
            return _deny_all(role_value, request, Reason.UNKNOWN_RESOURCE)
        catalog = CATALOG[request.resource]

        requested = list(dict.fromkeys(request.fields if request.fields is not None else catalog))
        if not requested or any(v not in requested for v in request.views):
            return _deny_all(role_value, request, Reason.INVALID_REQUEST, requested)

        try:
            raw = list(self._repository.load(role, request.resource, operation))
        except Exception as exc:  # noqa: BLE001 - repository down or broken: deny everything
            log.warning("privacy policy repository error (%s)", type(exc).__name__)
            return _deny_all(role_value, request, Reason.POLICY_UNAVAILABLE, requested)
        if not raw:
            return _deny_all(role_value, request, Reason.NO_POLICY, requested)

        try:
            rules = [parse_rule(r) for r in raw]
        except PolicyValidationError as exc:
            log.warning("invalid privacy policy for %s/%s/%s: %s", role.value, request.resource, operation.value, exc)
            return _deny_all(role_value, request, Reason.INVALID_POLICY, requested)
        if any(r.role is not role or r.resource != request.resource or r.operation is not operation for r in rules):
            # The repository returned rules for something else: never apply them.
            return _deny_all(role_value, request, Reason.INVALID_POLICY, requested)

        by_field: dict[str, list[PolicyRule]] = {}
        for r in rules:
            by_field.setdefault(r.field, []).append(r)

        decisions = tuple(self._decide_field(f, catalog, by_field, request.views.get(f)) for f in requested)
        allowed = [d for d in decisions if d.allowed]
        if not allowed:
            reason = Reason.ALL_FIELDS_DENIED
        elif len(allowed) < len(decisions):
            reason = Reason.PARTIALLY_DENIED
        else:
            reason = Reason.ALLOWED
        return AccessDecision(role_value, request.resource, operation.value, bool(allowed), reason, decisions)

    @staticmethod
    def _decide_field(name: str, catalog: Mapping, by_field: Mapping[str, list[PolicyRule]], view: str | None) -> FieldDecision:
        if name not in catalog:
            return FieldDecision(name, False, Reason.UNKNOWN_FIELD)
        if name not in by_field:
            return FieldDecision(name, False, Reason.NO_FIELD_RULE)
        res = resolve(by_field[name])
        if res.effect is PolicyEffect.DENY:
            return FieldDecision(name, False, Reason.DENIED_BY_POLICY)
        reason = Reason.CONFLICT_RESOLVED if res.conflict else Reason.ALLOWED
        decision = FieldDecision(name, True, reason, res.strategy, res.reveal_first, res.reveal_last)
        if view is None:
            return decision
        try:
            wanted = MaskingStrategy(view)
        except ValueError:
            return FieldDecision(name, False, Reason.INVALID_REQUEST)
        if wanted is res.strategy:
            return decision
        if wanted in RESTRICTIVE_VIEWS:
            return FieldDecision(name, True, reason, wanted)
        if wanted is MaskingStrategy.NONE:
            return FieldDecision(name, False, Reason.UNMASK_NOT_PERMITTED)
        return FieldDecision(name, False, Reason.VIEW_NOT_PERMITTED)

    # ------------------------------------------------------------------ data

    def protect(
        self,
        principal: Principal,
        request: AccessRequest,
        record: Mapping[str, Any],
        *,
        record_id: str | int | None = None,
        http_request: Request | None = None,
    ) -> ProtectedResult:
        """Decide, mask one record, audit. Denied fields are absent from the returned record."""
        return self._protect(principal, request, lambda _fields: [record], record_id, http_request)

    def protect_many(
        self,
        principal: Principal,
        request: AccessRequest,
        records: Iterable[Mapping[str, Any]],
        *,
        http_request: Request | None = None,
    ) -> ProtectedResult:
        """One decision and one audit event for a batch of records of the same resource."""
        return self._protect(principal, request, lambda _fields: records, None, http_request)

    def protect_query(
        self,
        principal: Principal,
        request: AccessRequest,
        fetch: Fetch,
        *,
        filter_fields: Iterable[str] = (),
        record_id: str | int | None = None,
        http_request: Request | None = None,
    ) -> ProtectedResult:
        """Decide, then fetch (only if allowed, with only the allowed fields), mask and audit once.

        * ``filter_fields``: fields the query will filter on. Each must be allowed with strategy NONE,
          otherwise the whole request is denied (``filter_not_permitted``) and ``fetch`` is not called.
        * ``record_id``: a single-record read. No row returned -> ``not_found`` (denied).
        * ``fetch`` raising -> audited as ``data_unavailable`` and ``DataUnavailableError`` is raised.
        """
        return self._protect(principal, request, fetch, record_id, http_request, tuple(filter_fields), query=True)

    def _protect(
        self,
        principal: Principal,
        request: AccessRequest,
        fetch: Fetch,
        record_id: str | int | None,
        http_request: Request | None,
        filter_fields: tuple[str, ...] = (),
        *,
        query: bool = False,
    ) -> ProtectedResult:
        decision = self.evaluate(principal, request)
        if decision.allowed and filter_fields:
            visible = {f.field for f in decision.fields if f.allowed and f.strategy is MaskingStrategy.NONE}
            if not set(filter_fields) <= visible:
                decision = _deny_all(decision.role, request, Reason.FILTER_NOT_PERMITTED, [f.field for f in decision.fields])
        out: list[dict[str, Any]] = []
        reason = decision.reason
        fetch_failed = False
        if decision.allowed:
            try:
                records = fetch(decision.allowed_fields)
            except Exception as exc:  # noqa: BLE001 - data store down or query failed: return nothing
                log.warning("privacy fetch error for %s (%s)", decision.resource, type(exc).__name__)
                records, reason, fetch_failed = [], Reason.DATA_UNAVAILABLE, True
            if not fetch_failed:
                try:
                    out, failures = self._mask(decision, records)
                    if failures:
                        reason = Reason.MASKING_FAILED
                except Exception as exc:  # noqa: BLE001 - e.g. records not iterable / not mappings
                    log.warning("privacy masking error (%s)", type(exc).__name__)
                    decision = _deny_all(decision.role, request, Reason.EVALUATION_ERROR, [f.field for f in decision.fields])
                    out, reason = [], Reason.EVALUATION_ERROR
                if query and record_id is not None and not out and decision.allowed:
                    reason = Reason.NOT_FOUND

        if reason in FAILURE_REASONS:
            outcome = AuditOutcome.FAILURE
        elif not decision.allowed or reason is Reason.NOT_FOUND:
            outcome = AuditOutcome.DENIED
        else:
            outcome = AuditOutcome.SUCCESS
        self._audit.record(
            AuditEventType.DATA_ACCESS, outcome, request=http_request,
            actor_user_id=principal.user_id, actor_role=str(principal.role)[:20], reason=reason.value,
            resource=decision.resource, operation=decision.operation,
            record_id=None if record_id is None else str(record_id),
        )  # fmt: skip
        if fetch_failed:
            raise DataUnavailableError("the data store is unavailable")
        return ProtectedResult(decision=decision, records=out, reason=reason)

    @staticmethod
    def _mask(decision: AccessDecision, records: Iterable[Mapping[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        allowed = [f for f in decision.fields if f.allowed]
        out, failures = [], 0
        for record in records:
            if not isinstance(record, Mapping):
                raise TypeError("record must be a mapping")
            masked: dict[str, Any] = {}
            for fd in allowed:
                if fd.field not in record:
                    continue  # nothing to return; never invent a value
                try:
                    masked[fd.field] = apply_strategy(
                        fd.strategy, record[fd.field], reveal_first=fd.reveal_first, reveal_last=fd.reveal_last
                    )
                except Exception as exc:  # noqa: BLE001 - never fall back to the stored value
                    log.warning("masking failed for %s.%s (%s)", decision.resource, fd.field, type(exc).__name__)
                    masked[fd.field] = REDACTED
                    failures += 1
            out.append(masked)
        return out, failures
