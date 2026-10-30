"""Customer Records for the support workspace: permission-aware schema discovery, masked search, record detail
with field-level explanations, and temporary-grant visibility (Task 05).

Sources: the only data source is the application's own MySQL business tables (synthetic seed data or rows an
administrator imported through the Task 04 dataset registry). It is labelled as such; no external bank
database is connected. Tables, columns, searchable fields and every value come from the server:

* tables = the six business datasets the caller's role has a read permission and a record scope for;
* columns = the privacy catalog, each with the caller's effective decision (``PrivacyEngine.evaluate``);
* search / sort = ``ProtectedDataService.search``: identifiers checked against the catalog, values bound,
  and the engine requires searched and sorted fields to be visible unmasked (otherwise 403);
* rows = masked by the engine before they leave the server (denied fields are absent, not hidden in the UI).

Temporary grants (``AccessRequestService.active_grants``) add the granted fields of ONE record, for the
requester only, until ``expires_at``. They are checked on every request and apply only to a record the caller
can already open; the unmasked values are read here, returned in a separate ``granted`` block and audited
as a ``data_access`` event with reason ``temporary_grant``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import Request
from sqlalchemy import Boolean, DateTime, Engine, Enum, Integer, Numeric, String, Text, select

from app.auth.audit import AuditWriter
from app.auth.permissions import permissions_for
from app.models.enums import AuditEventType, AuditOutcome, MaskingStrategy, PrivacyOperation, RoleCode
from app.privacy import AccessRequest, PrivacyEngine, Principal, Reason
from app.privacy.catalog import CATALOG
from app.privacy.repository import PolicyRepository
from app.services.access_requests import AccessRequestService
from app.services.protected_data import RESOURCES, DataAccessError, ProtectedDataService
from app.services.support import customer_in_scope
from app.services.workspace_errors import InvalidInput, NotFound

SOURCE_ID = "nishjay_business"
SOURCE = {
    "id": SOURCE_ID,
    "label": "NISHJAY business data (MySQL)",
    "description": "The application's own MySQL business tables, holding synthetic demo data or rows an administrator "
    "imported. Not a live banking system.",
    "synthetic": True,
}
TABLE_LABELS = {
    "customers": "Customers", "transactions": "Transactions", "support_tickets": "Support cases",
    "loans": "Loans", "kyc_documents": "KYC documents", "crm_notes": "CRM notes",
    "accounts": "Accounts", "fraud_alerts": "Fraud alerts",  # Task 07 datasets (labels added in Task 08)
}  # fmt: skip

STRATEGY_TEXT = {
    MaskingStrategy.NONE: "Shown in full: an administrator rule allows this field unmasked for your role.",
    MaskingStrategy.FULL: "Fully masked: the value is replaced by a fixed mask before it leaves the server.",
    MaskingStrategy.PARTIAL: "Partially masked: only the first {first} and last {last} character(s) are shown.",
    MaskingStrategy.EMAIL: "Email masked: the local part is hidden (first {first} character(s) shown) and the domain is kept.",
    MaskingStrategy.PHONE: "Phone masked: only the last {last} digit(s) are shown.",
    MaskingStrategy.ACCOUNT: "Number masked: only the last {last} character(s) are shown.",
    MaskingStrategy.NAME: "Name masked: only the first {first} letter(s) of each word are shown.",
    MaskingStrategy.REDACT: "Redacted: replaced by [REDACTED].",
    MaskingStrategy.SANITIZE: "Free text: detected identifiers (email, phone, card, Aadhaar, PAN, account numbers, customer "
    "references) are replaced by placeholders. Pattern-based, not NER: names and addresses in the text are not detected.",
}
DENY_TEXT = {
    Reason.NO_POLICY: "No policy rule exists for your role on this table, so every field is denied (default deny).",
    Reason.NO_FIELD_RULE: "No policy rule covers this field for your role, so it is denied (default deny).",
    Reason.DENIED_BY_POLICY: "An administrator rule denies this field to your role.",
}
FAIL_TEXT = "The policy could not be evaluated safely, so access is denied (fail closed)."
MAX_SEARCH_VALUE = 255


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


class RecordsService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, privacy: PrivacyEngine, repository: PolicyRepository,
        protected: ProtectedDataService, access: AccessRequestService,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._privacy = privacy
        self._repository = repository
        self._protected = protected
        self._access = access

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ discovery

    def _tables_for(self, principal: Principal) -> list[str]:
        perms = permissions_for(principal.role)
        role = RoleCode(principal.role)
        return [name for name, spec in RESOURCES.items() if spec.read_permission in perms and role in spec.scopes]

    def _check_table(self, principal: Principal, source: str, table: str) -> None:
        if source != SOURCE_ID or table not in self._tables_for(principal):
            raise NotFound("unknown_table", detail="No such data source or table for your role.")

    def explain(self, principal: Principal, table: str) -> list[dict[str, Any]]:
        """The caller's effective decision for every field of ``table``, with a plain-language explanation."""
        decision = self._privacy.evaluate(principal, AccessRequest(resource=table, operation=PrivacyOperation.READ.value))
        try:
            rule_ids = {r.get("field"): r.get("id") for r in self._repository.load(RoleCode(principal.role), table, PrivacyOperation.READ)}
        except Exception:  # noqa: BLE001 - explanations only; the decision above already failed closed
            rule_ids = {}
        out = []
        for name, spec in CATALOG[table].items():
            fd = decision.field(name)
            allowed = bool(fd and fd.allowed)
            reason = fd.reason if fd else decision.reason
            if allowed and fd.strategy is not None:
                text = STRATEGY_TEXT[fd.strategy].format(first=fd.reveal_first or 0, last=fd.reveal_last or 0)
                if fd.strategy in (MaskingStrategy.PHONE, MaskingStrategy.ACCOUNT) and fd.reveal_last is None:
                    text = text.replace("last 0", "last 4 (default)")
            else:
                text = DENY_TEXT.get(reason, FAIL_TEXT)
            why = f"Classified as {spec.sensitivity.value}-sensitivity personal data." if spec.sensitivity else "Not classified as personal data."
            out.append({
                "field": name, "kind": spec.kind.value, "sensitivity": spec.sensitivity.value if spec.sensitivity else None,
                "allowed": allowed, "strategy": fd.strategy.value if allowed and fd.strategy else None,
                "reveal_first": fd.reveal_first if allowed else None, "reveal_last": fd.reveal_last if allowed else None,
                "reason": reason.value, "rule_id": rule_ids.get(name), "explanation": text, "classification": why,
                "searchable": allowed and fd.strategy is MaskingStrategy.NONE,
            })  # fmt: skip
        return out

    def sources(self, principal: Principal) -> list[dict[str, Any]]:
        tables = []
        for name in self._tables_for(principal):
            fields = self.explain(principal, name)
            tables.append({
                "name": name, "label": TABLE_LABELS.get(name, name),
                "columns": [{k: f[k] for k in ("field", "kind", "sensitivity", "allowed", "strategy", "searchable")} for f in fields],
                "visible_columns": sum(1 for f in fields if f["allowed"]),
            })  # fmt: skip
        return [SOURCE | {"tables": tables}]

    # ------------------------------------------------------------------ search

    @staticmethod
    def _coerce(table: str, field: str, raw: str) -> Any:
        column = RESOURCES[table].table.c[field]
        bad = InvalidInput("invalid_value", errors=[{"loc": ["value"], "code": "format", "message": f"not a valid value for {field}"}])
        value = raw.strip()
        if not value or len(value) > MAX_SEARCH_VALUE:
            raise bad
        t = column.type
        if isinstance(t, Enum):
            if value not in t.enums:
                raise bad
            return value
        if isinstance(t, Boolean):
            if value.lower() not in ("true", "false", "1", "0"):
                raise bad
            return value.lower() in ("true", "1")
        if isinstance(t, Integer):
            if not value.lstrip("-").isdigit() or len(value) > 19:
                raise bad
            return int(value)
        if isinstance(t, Numeric):
            try:
                return Decimal(value)
            except InvalidOperation:
                raise bad from None
        if isinstance(t, DateTime):
            raise InvalidInput("unsupported_field", detail="Searching on date/time fields is not supported.")
        if isinstance(t, (String, Text)):
            return value
        raise bad

    def search(
        self, principal: Principal, *, source: str, table: str, field: str | None, value: str | None, sort: str | None,
        descending: bool, limit: int, offset: int, request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        self._check_table(principal, source, table)
        if (field is None) != (value is None):
            raise InvalidInput("incomplete_search", detail="Choose a search field and a value, or neither.")
        if field is not None and field not in CATALOG[table]:
            raise InvalidInput("unknown_field", detail="Unknown search field.")
        if sort is not None and sort not in CATALOG[table]:
            raise InvalidInput("unknown_field", detail="Unknown sort field.")
        bound = self._coerce(table, field, value) if field is not None and value is not None else None
        page = self._protected.search(
            principal, table, field=field, value=bound, sort=sort, descending=descending, limit=limit, offset=offset,
            http_request=request,
        )  # fmt: skip
        columns = [f for f in CATALOG[table] if f in page.fields]
        return {"source": source, "table": table, "columns": columns, "strategies": page.fields,
                "items": [{k: _jsonable(v) for k, v in r.items()} for r in page.items],
                "limit": limit, "offset": offset, "has_more": page.has_more}  # fmt: skip

    # ------------------------------------------------------------------ record detail

    def record(self, principal: Principal, *, source: str, table: str, record_id: int, request: Request | None) -> dict[str, Any]:
        self._check_table(principal, source, table)
        rec = self._protected.get(principal, table, record_id, http_request=request)
        explanations = self.explain(principal, table)
        granted: dict[str, Any] = {}
        grants = self._access.active_grants(principal, table, record_id)
        if grants:
            fields = sorted({f for g in grants for f in g["fields"] if f in CATALOG[table]})
            spec = RESOURCES[table]
            with self.engine.begin() as conn:
                row = conn.execute(select(*(spec.table.c[f] for f in fields)).where(spec.table.c.id == record_id)).first()
                self._audit.record_in(
                    conn, AuditEventType.DATA_ACCESS, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                    actor_role=principal.role, resource=table, operation="read", record_id=str(record_id),
                    reason="temporary_grant:" + ",".join(str(g["id"]) for g in grants),
                )  # fmt: skip
            if row is not None:
                granted = {f: _jsonable(row._mapping[f]) for f in fields}
        customer_id = rec.item.get("id") if table == "customers" else rec.item.get("customer_id")
        related: dict[str, Any] = {}
        if table == "customers":
            related["cases"] = self._related(principal, "support_tickets", record_id, request)
            related["notes"] = self._related(principal, "crm_notes", record_id, request)
        with self.engine.connect() as conn:
            cid = customer_id if isinstance(customer_id, int) else self._customer_of(conn, table, record_id)
            in_scope = cid is not None and customer_in_scope(conn, principal.user_id, cid)
        return {
            "source": source, "table": table, "record_id": record_id, "item": {k: _jsonable(v) for k, v in rec.item.items()},
            "strategies": rec.fields, "fields": explanations,
            "granted": granted, "grants": [{"id": g["id"], "fields": g["fields"], "expires_at": g["expires_at"]} for g in grants],
            "related": related, "customer_id": cid, "assigned_to_me": in_scope,
        }  # fmt: skip

    @staticmethod
    def _customer_of(conn, table: str, record_id: int) -> int | None:  # noqa: ANN001
        spec = RESOURCES[table]
        column = spec.table.c.id if table == "customers" else spec.table.c.get("customer_id")
        if column is None:
            return None
        return conn.execute(select(column).where(spec.table.c.id == record_id)).scalar()

    def _related(self, principal: Principal, table: str, customer_id: int, request: Request | None) -> dict[str, Any]:
        if table not in self._tables_for(principal):
            return {"items": [], "restricted_reason": "no_dataset_permission"}
        try:
            page = self._protected.search(principal, table, field="customer_id", value=customer_id, limit=20, http_request=request)
        except DataAccessError as exc:
            return {"items": [], "restricted_reason": exc.reason}
        return {"items": [{k: _jsonable(v) for k, v in r.items()} for r in page.items], "strategies": page.fields,
                "restricted_reason": None}  # fmt: skip
