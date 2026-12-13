"""Read access to the nine imported source-dataset tables (Task 09), through the privacy engine.

One reusable service for all nine tables (no per-table code):

* **allowlist**: only the tables in ``app.privacy.source_catalog.SOURCE_TABLES``; no other table name reaches SQL;
* **dynamic columns**: each table's columns and primary key are read from MySQL (``information_schema``) at first use,
  in their real order and spelling; a column the catalog does not classify is listed as unclassified and never read;
* **authorisation**: the existing dataset permission (gate) and a fixed record scope (see the catalog module); a refusal
  is audited as a denied ``data_access`` exactly like the other datasets;
* **fields**: ``PrivacyEngine.protect_query`` decides per field from the saved policies (default deny), fetches ONLY the
  allowed columns, masks them and writes the audit row; a record is opened by its primary key, which must itself be
  visible unmasked (a lookup on a masked key would reveal it).

Database errors are reported as "unavailable" with the exception type only (never SQL, values or parameters).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NoReturn

from fastapi import Request
from sqlalchemy import Column, Engine, MetaData, Table, func, inspect, select
from sqlalchemy.exc import SQLAlchemyError

from app.auth.audit import AuditWriter
from app.auth.permissions import permissions_for
from app.models.enums import AuditEventType, AuditOutcome, PrivacyOperation, RoleCode
from app.privacy import AccessRequest, PrivacyEngine, Principal, Reason
from app.privacy.engine import DataUnavailableError
from app.privacy.source_catalog import SCOPED_ROLES, SOURCE_TABLES, SourceTable, field_of
from app.services.protected_data import FAILURE_REASONS, AccessDenied, FilterNotPermitted, ProtectionUnavailable, RecordNotFound
from app.services.records import RecordsService
from app.services.workspace_errors import NotFound

log = logging.getLogger(__name__)
MAX_LIMIT = 100


@dataclass(frozen=True)
class Reflected:
    table: Table  # columns keyed by their lower-case field name; SQL uses the real column names
    columns: list[str]  # real names, in table order
    key: list[str]  # real primary-key column names


class SourceDataService:
    def __init__(self, engine_provider: Callable[[], Engine], privacy: PrivacyEngine, audit: AuditWriter, records: RecordsService) -> None:
        self._engine_provider = engine_provider
        self._privacy = privacy
        self._audit = audit
        self._records = records
        self._cache: dict[str, Reflected | None] = {}
        self._lock = threading.Lock()

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ discovery

    def _reflect(self, name: str) -> Reflected | None:
        """Columns and primary key of an allowlisted table, or None when the table does not exist in this database."""
        with self._lock:
            if name in self._cache:
                return self._cache[name]
        try:
            insp = inspect(self.engine)
            if name not in insp.get_table_names():
                found = None
            else:
                cols = insp.get_columns(name)
                key = list(insp.get_pk_constraint(name).get("constrained_columns") or [])
                table = Table(name, MetaData(), *(Column(c["name"], c["type"], key=field_of(c["name"]), primary_key=c["name"] in key) for c in cols))
                found = Reflected(table, [c["name"] for c in cols], key)
        except SQLAlchemyError as exc:
            log.warning("source dataset discovery failed for %s (%s)", name, type(exc).__name__)
            raise ProtectionUnavailable("data_unavailable") from None
        with self._lock:
            self._cache[name] = found
        return found

    def _deny(self, principal: Principal, resource: str, reason: str, request: Request | None) -> NoReturn:
        self._audit.record(AuditEventType.DATA_ACCESS, AuditOutcome.DENIED, request=request, actor_user_id=principal.user_id,
                           actor_role=str(principal.role)[:20], reason=reason, resource=resource, operation="read")  # fmt: skip
        raise AccessDenied(reason)

    @staticmethod
    def _permitted(principal: Principal, source: SourceTable) -> bool:
        try:
            role = RoleCode(principal.role)
        except ValueError:
            return False
        return source.gate in permissions_for(role) and role in SCOPED_ROLES

    def _authorize(self, principal: Principal, name: str, request: Request | None) -> tuple[SourceTable, Reflected]:
        source = SOURCE_TABLES.get(name)
        if source is None:
            raise NotFound("unknown_dataset", detail="No such dataset.")
        if not self._permitted(principal, source):
            self._deny(principal, source.resource, "missing_permission" if source.gate not in permissions_for(principal.role) else "no_record_scope", request)
        reflected = self._reflect(name)
        if reflected is None:
            raise NotFound("dataset_not_loaded", detail="This dataset has not been imported into this database.")
        return source, reflected

    def _columns(self, principal: Principal, source: SourceTable, reflected: Reflected) -> list[dict[str, Any]]:
        explained = {f["field"]: f for f in self._records.explain(principal, source.resource)}
        out = []
        for col in reflected.columns:
            f = explained.get(field_of(col))
            if f is None:  # present in the database but not classified: never read
                out.append({"column": col, "field": field_of(col), "classified": False, "allowed": False, "strategy": None,
                            "sensitivity": None, "kind": None, "explanation": "Not classified in the privacy catalog, so it is denied.",
                            "primary_key": col in reflected.key})  # fmt: skip
            else:
                out.append({"column": col, "classified": True, "primary_key": col in reflected.key}
                           | {k: f[k] for k in ("field", "allowed", "strategy", "sensitivity", "kind", "explanation")})  # fmt: skip
        return out

    def datasets(self, principal: Principal) -> list[dict[str, Any]]:
        """The source datasets this role may open (gate + scope) that exist in this database, with their columns."""
        out = []
        for name, source in SOURCE_TABLES.items():
            if not self._permitted(principal, source):
                continue
            reflected = self._reflect(name)
            if reflected is None:
                continue
            cols = self._columns(principal, source, reflected)
            out.append({"name": name, "label": source.label, "resource": source.resource, "primary_key": reflected.key,
                        "columns": cols, "visible_columns": sum(1 for c in cols if c["allowed"])})  # fmt: skip
        return out

    # ------------------------------------------------------------------ records

    def _protect(self, principal: Principal, source: SourceTable, fetch: Callable[[Sequence[str]], list[dict[str, Any]]], *,
                 filter_fields: tuple[str, ...] = (), record_id: str | None = None, request: Request | None) -> Any:  # fmt: skip
        try:
            result = self._privacy.protect_query(principal, AccessRequest(resource=source.resource, operation=PrivacyOperation.READ.value),
                                                 fetch, filter_fields=filter_fields, record_id=record_id, http_request=request)  # fmt: skip
        except DataUnavailableError:
            raise ProtectionUnavailable("data_unavailable") from None
        except Exception as exc:  # noqa: BLE001 - e.g. the audit write failed: return nothing
            log.warning("protected source read failed for %s (%s)", source.resource, type(exc).__name__)
            raise ProtectionUnavailable("protection_failed") from None
        if result.decision.allowed:
            return result
        reason = result.decision.reason
        if reason is Reason.NOT_FOUND:
            raise RecordNotFound(reason.value)
        if reason is Reason.FILTER_NOT_PERMITTED:
            raise FilterNotPermitted(reason.value)
        if reason in FAILURE_REASONS:
            raise ProtectionUnavailable(reason.value)
        raise AccessDenied(reason.value)

    def page(self, principal: Principal, name: str, *, limit: int, offset: int, request: Request | None) -> dict[str, Any]:
        source, reflected = self._authorize(principal, name, request)
        t = reflected.table
        order = [t.c[field_of(k)] for k in reflected.key] or [t.c[field_of(reflected.columns[0])]]
        more: list[bool] = []

        def fetch(fields: Sequence[str]) -> list[dict[str, Any]]:
            readable = [f for f in fields if f in t.c]
            rows = [dict(r._mapping) for r in self._rows(select(*(t.c[f].label(f) for f in readable)).order_by(*order).limit(limit + 1).offset(offset))]
            more.append(len(rows) > limit)
            return rows[:limit]

        result = self._protect(principal, source, fetch, request=request)
        total = self._count(t)  # only after the read itself was allowed
        strategies = {f.field: f.strategy.value for f in result.decision.fields if f.allowed and f.strategy is not None}
        return {"dataset": name, "label": source.label, "resource": source.resource, "primary_key": reflected.key,
                "columns": self._columns(principal, source, reflected), "strategies": strategies, "items": result.records,
                "limit": limit, "offset": offset, "has_more": bool(more and more[0]), "total": int(total)}  # fmt: skip

    def record(self, principal: Principal, name: str, key: str, *, request: Request | None) -> dict[str, Any]:
        source, reflected = self._authorize(principal, name, request)
        if len(reflected.key) != 1:
            raise NotFound("no_single_key", detail="Records of this dataset cannot be opened individually.")
        t = reflected.table
        pk = field_of(reflected.key[0])

        def fetch(fields: Sequence[str]) -> list[dict[str, Any]]:
            readable = [f for f in fields if f in t.c]
            return [dict(r._mapping) for r in self._rows(select(*(t.c[f].label(f) for f in readable)).where(t.c[pk] == key).limit(1))]

        result = self._protect(principal, source, fetch, filter_fields=(pk,), record_id=key, request=request)
        if result.reason is Reason.NOT_FOUND or not result.records:
            raise RecordNotFound(Reason.NOT_FOUND.value)
        strategies = {f.field: f.strategy.value for f in result.decision.fields if f.allowed and f.strategy is not None}
        return {"dataset": name, "label": source.label, "key": key, "columns": self._columns(principal, source, reflected),
                "strategies": strategies, "item": result.records[0]}  # fmt: skip

    def _rows(self, query: Any) -> list[Any]:
        """Rows of a read inside ``fetch``: a database error becomes the engine's audited ``data_unavailable``."""
        try:
            with self.engine.connect() as conn:
                return conn.execute(query).all()
        except SQLAlchemyError as exc:
            log.warning("source dataset query failed (%s)", type(exc).__name__)
            raise DataUnavailableError("source query failed") from None

    def _count(self, table: Table) -> int:
        try:
            with self.engine.connect() as conn:
                return int(conn.execute(select(func.count()).select_from(table)).scalar_one())
        except SQLAlchemyError as exc:
            log.warning("source dataset count failed (%s)", type(exc).__name__)
            raise ProtectionUnavailable("data_unavailable") from None
