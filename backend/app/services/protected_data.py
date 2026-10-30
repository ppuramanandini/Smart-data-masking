"""Privacy-protected reads of business data (Task 03).

The only path from the business tables to an API response. Every read goes through the same steps:

1. Identity: a ``Principal`` built from the server-side session (never from the request).
2. Dataset gate: the role must hold the resource's read permission (``app.auth.permissions``).
3. Record scope: the role must have a scope for the resource; some scopes restrict rows (a support agent
   sees tickets assigned to them or unassigned; a loan officer sees their own or unassigned loans).
   Out-of-scope rows are indistinguishable from missing ones (404), so ids cannot be probed.
4. Field decision, fetch, masking, audit: ``PrivacyEngine.protect_query``. Only fields with an explicit
   ALLOW rule are selected from the database at all; each is masked per its rule (free text with
   ``sanitize`` has detected identifiers replaced); one ``data_access`` audit event is written.
5. A typed result holding only those masked fields.

Failure handling is fail-closed: a missing permission, scope or policy is a denial; a policy-store,
database or audit failure returns NO data (``ProtectionUnavailable``). Error messages are fixed strings.

Filters are an allowlist per resource, compared for equality with bound parameters (no SQL is built
from request text). Filtering on a field needs that field to be visible UNMASKED to the caller; the
engine enforces this, because a filter result reveals the filtered value.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NoReturn

from fastapi import Request
from sqlalchemy import ColumnElement, Engine, Table, or_, select

from app.auth.permissions import Permission, permissions_for
from app.models.banking import CrmNote, Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.bfsi import Account, FraudAlert
from app.models.support import SupportTask
from app.models.enums import AuditEventType, AuditOutcome, PrivacyOperation, RoleCode
from app.privacy import AccessRequest, PrivacyEngine, Principal, Reason
from app.privacy.catalog import CATALOG
from app.privacy.engine import FAILURE_REASONS, AuditSink, DataUnavailableError

log = logging.getLogger("nishjay.data")

DEFAULT_LIMIT = 25
MAX_LIMIT = 100
MAX_OFFSET = 10_000
MAX_BATCH_IDS = 100

# A scope returns extra WHERE conditions for the principal (empty = every row of the resource).
Scope = Callable[[Principal, Table], Sequence[ColumnElement[bool]]]


def all_rows(_principal: Principal, _table: Table) -> Sequence[ColumnElement[bool]]:
    return ()


def assigned_or_unassigned(column: str) -> Scope:
    def scope(principal: Principal, table: Table) -> Sequence[ColumnElement[bool]]:
        c = table.c[column]
        return (or_(c == principal.user_id, c.is_(None)),)

    return scope


@dataclass(frozen=True)
class ResourceSpec:
    name: str  # privacy catalog resource == table name
    table: Table
    read_permission: Permission
    scopes: Mapping[RoleCode, Scope]  # a role without an entry gets NO rows, whatever its permissions
    filters: frozenset[str] = frozenset()  # columns a list request may filter on (equality)


def assigned_customers(column: str) -> Scope:
    """Task 07: a support agent's rows are those of customers they work on (a task or a ticket assigned to them)."""

    def scope(principal: Principal, table: Table) -> Sequence[ColumnElement[bool]]:
        tasks = select(SupportTask.__table__.c.customer_id).where(SupportTask.__table__.c.assigned_to_user_id == principal.user_id)
        tickets = select(SupportTicket.__table__.c.customer_id).where(SupportTicket.__table__.c.assigned_to_user_id == principal.user_id)
        c = table.c[column]
        return (or_(c.in_(tasks), c.in_(tickets)),)

    return scope


RESOURCES: dict[str, ResourceSpec] = {
    spec.name: spec
    for spec in (
        # Task 07: support agents see only the customers assigned to them (and those customers' rows elsewhere);
        # the administrator's dataset gates cover every table (fields still need explicit rules).
        ResourceSpec(
            "customers", Customer.__table__, Permission.CUSTOMERS_READ,
            {r: (assigned_customers("id") if r is RoleCode.SUPPORT else all_rows) for r in RoleCode}, frozenset({"segment", "risk_level"}),
        ),
        ResourceSpec(
            "transactions", Transaction.__table__, Permission.TRANSACTIONS_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.SUPPORT: assigned_customers("customer_id"), RoleCode.ANALYST: all_rows, RoleCode.FRAUD: all_rows},
            frozenset({"customer_id", "status", "txn_type", "channel", "is_flagged"}),
        ),
        ResourceSpec(
            "support_tickets", SupportTicket.__table__, Permission.SUPPORT_TICKETS_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.SUPPORT: assigned_or_unassigned("assigned_to_user_id"), RoleCode.FRAUD: all_rows},  # fraud: Task 08
            frozenset({"customer_id", "status", "priority"}),
        ),
        ResourceSpec(
            "loans", Loan.__table__, Permission.LOANS_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.LOAN: assigned_or_unassigned("officer_user_id"), RoleCode.ANALYST: all_rows,
             RoleCode.FRAUD: all_rows},  # fraud: Task 08
            frozenset({"customer_id", "status", "loan_type"}),
        ),
        ResourceSpec(
            "kyc_documents", KycDocument.__table__, Permission.KYC_DOCUMENTS_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.FRAUD: all_rows, RoleCode.LOAN: all_rows},
            frozenset({"customer_id", "status", "document_type"}),
        ),
        ResourceSpec(
            "crm_notes", CrmNote.__table__, Permission.CRM_NOTES_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.SUPPORT: assigned_customers("customer_id")}, frozenset({"customer_id"}),
        ),
        ResourceSpec(  # Task 07
            "accounts", Account.__table__, Permission.ACCOUNTS_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.SUPPORT: assigned_customers("customer_id"), RoleCode.ANALYST: all_rows,
             RoleCode.FRAUD: all_rows, RoleCode.LOAN: all_rows},
            frozenset({"customer_id", "status", "account_type"}),
        ),
        ResourceSpec(  # Task 07
            "fraud_alerts", FraudAlert.__table__, Permission.FRAUD_ALERTS_READ,
            {RoleCode.ADMIN: all_rows, RoleCode.ANALYST: all_rows, RoleCode.FRAUD: all_rows},
            frozenset({"customer_id", "severity", "status", "alert_type"}),
        ),
    )  # fmt: skip
}


# ---------------------------------------------------------------------------------------- errors


class DataAccessError(Exception):
    """Base class. ``detail`` is a fixed, safe message (never contains values or internal errors)."""

    status_code = 403
    code = "data_access_denied"
    detail = "You do not have access to this data."

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason  # safe reason code (also in the audit log)


class AccessDenied(DataAccessError):
    pass


class FilterNotPermitted(DataAccessError):
    code = "filter_not_permitted"
    detail = "You cannot filter on that field."


class RecordNotFound(DataAccessError):
    status_code = 404
    code = "not_found"
    detail = "Record not found."


class InvalidQuery(DataAccessError):
    status_code = 400
    code = "invalid_query"
    detail = "Invalid query parameters."


class ProtectionUnavailable(DataAccessError):
    status_code = 503
    code = "data_unavailable"
    detail = "This data is not available right now."


# ---------------------------------------------------------------------------------------- results


@dataclass(frozen=True)
class ProtectedPage:
    items: list[dict[str, Any]]
    fields: dict[str, str]  # returned field -> masking strategy applied
    limit: int
    offset: int
    has_more: bool


@dataclass(frozen=True)
class ProtectedRecord:
    item: dict[str, Any]
    fields: dict[str, str] = field(default_factory=dict)


# ---------------------------------------------------------------------------------------- service


class ProtectedDataService:
    def __init__(self, engine_provider: Callable[[], Engine], privacy: PrivacyEngine, audit: AuditSink) -> None:
        self._engine_provider = engine_provider
        self._privacy = privacy
        self._audit = audit

    def list(
        self,
        principal: Principal,
        resource: str,
        *,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        filters: Mapping[str, Any] | None = None,
        operation: str = PrivacyOperation.READ.value,
        http_request: Request | None = None,
    ) -> ProtectedPage:
        spec, scope = self._authorize(principal, resource, operation, http_request)
        if type(limit) is not int or type(offset) is not int or not (1 <= limit <= MAX_LIMIT and 0 <= offset <= MAX_OFFSET):
            raise InvalidQuery("invalid_page")
        active = {k: v for k, v in (filters or {}).items() if v is not None}
        if not set(active) <= spec.filters:
            raise InvalidQuery("unknown_filter")
        conditions = [*scope, *(spec.table.c[k] == v for k, v in active.items())]
        more: list[bool] = []

        def fetch(fields: tuple[str, ...]) -> list[dict[str, Any]]:
            rows = self._select(spec.table, fields, conditions, limit=limit + 1, offset=offset)
            more.append(len(rows) > limit)
            return rows[:limit]

        result = self._run(principal, spec, fetch, filter_fields=tuple(active), record_id=None, http_request=http_request)
        return ProtectedPage(result.records, _strategies(result), limit, offset, bool(more and more[0]))

    def get(
        self,
        principal: Principal,
        resource: str,
        record_id: int,
        *,
        operation: str = PrivacyOperation.READ.value,
        http_request: Request | None = None,
    ) -> ProtectedRecord:
        spec, scope = self._authorize(principal, resource, operation, http_request)
        if type(record_id) is not int or not 1 <= record_id < 2**63:
            raise InvalidQuery("invalid_id")
        conditions = [*scope, spec.table.c.id == record_id]

        def fetch(fields: tuple[str, ...]) -> list[dict[str, Any]]:
            return self._select(spec.table, fields, conditions, limit=1, offset=0)

        # Looking a record up by id is a filter on ``id``: it needs ``id`` visible unmasked.
        result = self._run(principal, spec, fetch, filter_fields=("id",), record_id=record_id, http_request=http_request)
        if result.reason is Reason.NOT_FOUND or not result.records:
            raise RecordNotFound(Reason.NOT_FOUND.value)
        return ProtectedRecord(result.records[0], _strategies(result))

    def search(
        self,
        principal: Principal,
        resource: str,
        *,
        field: str | None = None,
        value: Any = None,
        sort: str | None = None,
        descending: bool = False,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        http_request: Request | None = None,
    ) -> ProtectedPage:
        """Task 05: equality search on ANY catalog field of the resource, optionally sorted by one field.

        Both the searched and the sorted field are passed to the engine as filter fields, so each must be
        visible UNMASKED to the caller: a match, and an ordering, would otherwise reveal masked values.
        Identifiers are checked against the catalog (never taken from the request into SQL); the value is
        a bound parameter.
        """
        spec, scope = self._authorize(principal, resource, PrivacyOperation.READ.value, http_request)
        if type(limit) is not int or type(offset) is not int or not (1 <= limit <= MAX_LIMIT and 0 <= offset <= MAX_OFFSET):
            raise InvalidQuery("invalid_page")
        catalog = CATALOG.get(spec.name, {})
        if field is not None and field not in catalog:
            raise InvalidQuery("unknown_filter")
        if sort is not None and sort not in catalog:
            raise InvalidQuery("unknown_sort")
        conditions = [*scope, *((spec.table.c[field] == value,) if field is not None else ())]
        order = []
        if sort is not None:
            order.append(spec.table.c[sort].desc() if descending else spec.table.c[sort].asc())
        filter_fields = tuple(dict.fromkeys(f for f in (field, sort) if f is not None))
        more: list[bool] = []

        def fetch(fields: tuple[str, ...]) -> list[dict[str, Any]]:
            rows = self._select(spec.table, fields, conditions, limit=limit + 1, offset=offset, order=order)
            more.append(len(rows) > limit)
            return rows[:limit]

        result = self._run(principal, spec, fetch, filter_fields=filter_fields, record_id=None, http_request=http_request)
        return ProtectedPage(result.records, _strategies(result), limit, offset, bool(more and more[0]))

    def get_many(
        self,
        principal: Principal,
        resource: str,
        ids: Sequence[int],
        *,
        fields: Sequence[str] | None = None,
        http_request: Request | None = None,
    ) -> ProtectedPage:
        """Task 05: several records by id in ONE decision and ONE audit event (e.g. the customers of a task
        list). Like ``get``, a lookup by id is a filter on ``id``, which must be visible unmasked; records
        outside the caller's scope are simply absent."""
        spec, scope = self._authorize(principal, resource, PrivacyOperation.READ.value, http_request)
        wanted = sorted({i for i in ids if type(i) is int and 1 <= i < 2**63})
        if len(wanted) != len(set(ids)) or len(wanted) > MAX_BATCH_IDS:
            raise InvalidQuery("invalid_id")
        requested = tuple(dict.fromkeys(("id", *fields))) if fields is not None else None
        if not wanted:
            return ProtectedPage([], {}, MAX_BATCH_IDS, 0, False)
        conditions = [*scope, spec.table.c.id.in_(wanted)]

        def fetch(fields_: tuple[str, ...]) -> list[dict[str, Any]]:
            return self._select(spec.table, fields_, conditions, limit=len(wanted), offset=0)

        result = self._run(
            principal, spec, fetch, filter_fields=("id",), record_id=None, http_request=http_request, fields=requested
        )
        return ProtectedPage(result.records, _strategies(result), MAX_BATCH_IDS, 0, False)

    # ------------------------------------------------------------------ internals

    def _authorize(
        self, principal: Principal, resource: str, operation: str, http_request: Request | None
    ) -> tuple[ResourceSpec, Sequence[ColumnElement[bool]]]:
        spec = RESOURCES.get(resource) if isinstance(resource, str) else None
        if spec is None:
            self._deny(principal, str(resource)[:64], operation, Reason.UNKNOWN_RESOURCE.value, http_request)
        if operation != PrivacyOperation.READ.value:  # no export endpoint or permission exists yet
            self._deny(principal, spec.name, operation, "operation_not_permitted", http_request)
        if spec.read_permission not in permissions_for(str(principal.role)):
            self._deny(principal, spec.name, operation, "missing_permission", http_request)
        scope = spec.scopes.get(RoleCode(principal.role))
        if scope is None:
            self._deny(principal, spec.name, operation, "no_record_scope", http_request)
        return spec, tuple(scope(principal, spec.table))

    def _deny(self, principal: Principal, resource: str, operation: str, reason: str, http_request: Request | None) -> NoReturn:
        try:
            self._audit.record(
                AuditEventType.DATA_ACCESS, AuditOutcome.DENIED, request=http_request,
                actor_user_id=principal.user_id, actor_role=str(principal.role)[:20], reason=reason,
                resource=resource, operation=str(operation)[:16],
            )  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - still denied; report unavailability, not the error
            log.warning("audit write failed (%s)", type(exc).__name__)
            raise ProtectionUnavailable("audit_unavailable") from None
        raise AccessDenied(reason)

    def _run(self, principal: Principal, spec: ResourceSpec, fetch, *, filter_fields, record_id, http_request, fields=None):  # noqa: ANN001, ANN202
        request = AccessRequest(resource=spec.name, operation=PrivacyOperation.READ.value, fields=fields)
        try:
            result = self._privacy.protect_query(
                principal, request, fetch, filter_fields=filter_fields, record_id=record_id, http_request=http_request
            )
        except DataUnavailableError:
            raise ProtectionUnavailable(Reason.DATA_UNAVAILABLE.value) from None
        except Exception as exc:  # noqa: BLE001 - e.g. the audit write failed: return nothing
            log.warning("protected read failed for %s (%s)", spec.name, type(exc).__name__)
            raise ProtectionUnavailable("protection_failed") from None
        if result.decision.allowed:
            return result
        reason = result.decision.reason
        if reason is Reason.FILTER_NOT_PERMITTED:
            raise FilterNotPermitted(reason.value)
        if reason in FAILURE_REASONS:
            raise ProtectionUnavailable(reason.value)
        raise AccessDenied(reason.value)

    def _select(
        self, table: Table, fields: tuple[str, ...], conditions: Sequence[ColumnElement[bool]], *, limit: int, offset: int,
        order: Sequence[Any] = (),
    ) -> list[dict[str, Any]]:
        query = select(*(table.c[f] for f in fields)).where(*conditions).order_by(*order, table.c.id).limit(limit).offset(offset)
        with self._engine_provider().connect() as conn:
            return [dict(row._mapping) for row in conn.execute(query)]


def _strategies(result: Any) -> dict[str, str]:
    """Returned field -> strategy, so a client can tell a masked value from a real one."""
    return {f.field: f.strategy.value for f in result.decision.fields if f.allowed and f.strategy is not None}
