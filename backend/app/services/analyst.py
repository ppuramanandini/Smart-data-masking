"""Data Analyst workspace services (Task 06).

Every analytical path - the SQL editor, natural-language SQL, saved queries, history reruns, charts, exports and the
overview distribution - goes through ONE pipeline:

    parse (``sqlguard``, allowlisted grammar)  ->  plan (``planner``: tables, columns, current policy, record scope,
    small-group threshold, row cap, timeout)  ->  execute the compiled SQLAlchemy statement in a READ ONLY transaction
    ->  mask every value with the policy strategy  ->  return / chart / export.

The plan is rebuilt from the stored SQL text on every run, rerun, chart and export, so an earlier authorisation is
never reused. Rejections are recorded (history + audit + notification) with reason codes only.

History stores the canonical SQL of successful runs (its literals can only compare columns the analyst sees unmasked)
and SANITISED text for rejected ones (identifiers typed into a rejected query are replaced). No result values are
stored anywhere; exported files are generated on request and never kept.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime, time as dtime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, String, delete, func, insert, or_, select, type_coerce, update
from sqlalchemy.exc import DBAPIError, OperationalError

from app.analyst import exporters
from app.analyst import nl as nlgen
from app.analyst.planner import Output, Plan, Planner, PolicyUnavailable, QueryRejected, accessible_tables, mask_rows
from app.analyst.sqlguard import parse, render
from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.core.config import Settings
from app.models.analyst import AnalystExport, AnalystQueryRun, AnalystSavedQuery
from app.models.datasets import Dataset
from app.models.enums import (
    AuditEventType,
    AuditOutcome,
    DatasetStatus,
    ExportFormat,
    ExportStatus,
    MaskingStrategy,
    NotificationCategory,
    NotificationLink,
    PrivacyOperation,
    QueryMode,
    QueryRunStatus,
)
from app.models.privacy import PrivacyPolicyRule
from app.models.security import AuditEvent
from app.privacy import AccessRequest, PrivacyEngine, Principal
from app.privacy.catalog import CATALOG
from app.privacy.detection import sanitize
from app.privacy.strategies import REDACTED, apply_strategy
from app.services.ai_gateway import AiGateway
from app.services.notifications import NotificationService
from app.services.records import SOURCE, SOURCE_ID, TABLE_LABELS, RecordsService
from app.services.workspace_errors import Conflict, Forbidden, InvalidInput, NotFound, RateLimited

log = logging.getLogger("nishjay.analyst")

R = AnalystQueryRun.__table__.c
S = AnalystSavedQuery.__table__.c
X = AnalystExport.__table__.c
A = AuditEvent.__table__.c
POLICY_CODES = frozenset({"table_not_permitted", "column_not_permitted", "masked_column_use", "no_visible_columns"})
MAX_CHART_POINTS = 50
# Synthetic, fixed sample values for the "example masked output" column of Effective Masking (never real data).
EXAMPLES = {
    "name": "Asha Verma", "email": "asha.verma@example.com", "phone": "+91 98765 43210", "account": "4111111111111111",
    "code": "CUS-1001", "text": "Customer called about card 4111111111111111", "free_text": "Call +91 98765 43210 re card",
    "number": "52000.50", "flag": "true", "datetime": "2026-10-29T09:00:00",
}  # fmt: skip


def _safe_sql_for_history(sql: str) -> str:
    try:
        return sanitize(sql[:5000])
    except Exception:  # noqa: BLE001
        return "[unavailable]"


class AnalystService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings, privacy: PrivacyEngine,
        records: RecordsService, notifications: NotificationService, ai: AiGateway,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._settings = settings
        self._privacy = privacy
        self._records = records
        self._notifications = notifications
        self._ai = ai

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ schema & masking

    def sources(self, principal: Principal) -> list[dict[str, Any]]:
        return self._records.sources(principal)

    def masking(self, principal: Principal, table: str) -> dict[str, Any]:
        if table not in accessible_tables(principal):
            raise NotFound("unknown_table", detail="No such data source or table for your role.")
        read = self._records.explain(principal, table)
        export = self._privacy.evaluate(principal, AccessRequest(resource=table, operation=PrivacyOperation.EXPORT.value))
        with self.engine.connect() as conn:
            updated = {r.field_name: r.updated_at for r in conn.execute(
                select(PrivacyPolicyRule.__table__.c.field_name, PrivacyPolicyRule.__table__.c.updated_at).where(
                    PrivacyPolicyRule.__table__.c.role_code == principal.role, PrivacyPolicyRule.__table__.c.resource == table,
                    PrivacyPolicyRule.__table__.c.is_active.is_(True),
                ))}  # fmt: skip
        fields = []
        for f in read:
            ed = export.field(f["field"])
            example = None
            if f["allowed"] and f["strategy"]:
                try:
                    example = str(apply_strategy(f["strategy"], EXAMPLES.get(f["kind"], "sample"), reveal_first=f["reveal_first"], reveal_last=f["reveal_last"]))
                except Exception:  # noqa: BLE001
                    example = REDACTED
            fields.append(f | {
                "query_permitted": f["allowed"], "filter_permitted": f["searchable"], "aggregate_permitted": f["searchable"],
                "export_permitted": bool(ed and ed.allowed), "export_strategy": ed.strategy.value if ed and ed.allowed and ed.strategy else None,
                "example": example, "policy_updated_at": updated.get(f["field"]),
            })  # fmt: skip
        return {"table": table, "fields": fields, "example_note": "Examples apply the policy to a fixed synthetic sample, never to stored data."}

    # ------------------------------------------------------------------ validation and execution

    def _planner(self, principal: Principal) -> Planner:
        return Planner(self._privacy, principal)

    def _plan(self, principal: Principal, sql: str, *, max_rows: int | None = None) -> Plan:
        s = self._settings
        return self._planner(principal).plan(sql, max_rows=max_rows or s.analyst_max_rows, timeout_ms=s.analyst_query_timeout_ms,
                                             k=s.analyst_min_group_size)  # fmt: skip

    def validate(self, principal: Principal, sql: str) -> dict[str, Any]:
        try:
            plan = self._plan(principal, sql)
        except QueryRejected as exc:
            return {"ok": False, "errors": [exc.out()], "sql": None, "columns": [], "tables": [], "warnings": []}
        except PolicyUnavailable:
            return {"ok": False, "errors": [{"code": "policy_unavailable", "message": "The policy store is unavailable; nothing can run.", "pos": None}],
                    "sql": None, "columns": [], "tables": [], "warnings": []}  # fmt: skip
        return {"ok": True, "errors": [], "sql": plan.canonical_sql, "columns": [o.out() for o in plan.outputs],
                "tables": plan.tables, "warnings": plan.warnings}  # fmt: skip

    def format(self, sql: str) -> dict[str, Any]:
        try:
            return {"ok": True, "sql": render(parse(sql)), "errors": []}
        except QueryRejected as exc:
            return {"ok": False, "sql": None, "errors": [exc.out()]}

    def _execute(self, plan: Plan) -> tuple[list[dict[str, Any]], bool, int, int]:
        """(masked rows, truncated, suppressed groups, duration ms). Raises OperationalError / DBAPIError."""
        started = time.perf_counter()
        with self.engine.connect() as conn:
            # Defence in depth: the statement is a compiled SELECT anyway; the transaction is also READ ONLY.
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            rows = conn.execute(plan.select).all()
            suppressed = int(conn.execute(plan.suppressed_select).scalar_one()) if plan.suppressed_select is not None else 0
            conn.rollback()
        duration = int((time.perf_counter() - started) * 1000)
        truncated = len(rows) > plan.limit
        return mask_rows(plan, rows[: plan.limit]), truncated, suppressed, duration

    def _rate_check(self, principal: Principal, request: Request | None) -> None:
        now = self._clock.now()
        with self.engine.connect() as conn:
            n = conn.execute(select(func.count()).where(
                A.actor_user_id == principal.user_id, A.event_type == AuditEventType.QUERY_RUN.value, A.occurred_at >= now - timedelta(minutes=10),
            )).scalar_one()  # fmt: skip
        if n >= self._settings.analyst_queries_per_10_min:
            self._audit.record(AuditEventType.QUERY_RUN, AuditOutcome.DENIED, request=request, actor_user_id=principal.user_id,
                               actor_role=principal.role, reason="denied:rate_limited")  # fmt: skip
            raise RateLimited("query_rate_limited", detail="Too many queries in a short time. Wait a few minutes and try again.")

    def run(
        self, principal: Principal, sql: str, *, mode: QueryMode = QueryMode.SQL, saved_query_id: int | None = None,
        request: Request | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        self._rate_check(principal, request)
        now = self._clock.now()
        base = {"run_id": None, "status": "denied", "sql": None, "columns": [], "rows": [], "row_count": 0, "truncated": False,
                "duration_ms": 0, "suppressed_groups": 0, "warnings": [], "errors": [], "tables": [], "created_at": now}  # fmt: skip
        try:
            plan = self._plan(principal, sql)
        except QueryRejected as exc:
            return self._record_rejection(principal, sql, exc.code, [exc.out()], mode, saved_query_id, request, base)
        except PolicyUnavailable:
            return self._record_rejection(principal, sql, "policy_unavailable",
                                          [{"code": "policy_unavailable", "message": "The policy store is unavailable; nothing ran.", "pos": None}],
                                          mode, saved_query_id, request, base | {"status": "failed"})  # fmt: skip
        try:
            rows, truncated, suppressed, duration = self._execute(plan)
            status, reason = QueryRunStatus.SUCCEEDED, "succeeded"
        except OperationalError as exc:
            code = getattr(exc.orig, "args", [None])[0]
            reason = "timeout" if code == 3024 else "source_unavailable"
            log.warning("analyst query failed (%s)", reason)
            rows, truncated, suppressed, duration, status = [], False, 0, 0, QueryRunStatus.FAILED
        except DBAPIError as exc:
            code = getattr(exc.orig, "args", [None])[0]
            reason = "timeout" if code == 3024 else "query_failed"
            log.warning("analyst query failed (%s)", reason)
            rows, truncated, suppressed, duration, status = [], False, 0, 0, QueryRunStatus.FAILED
        warnings = list(plan.warnings)
        if suppressed:
            warnings.append(f"{suppressed} group(s) with fewer than {plan.k} rows were suppressed to protect individuals.")
        if truncated:
            warnings.append(f"Only the first {plan.limit} rows are shown.")
        with self.engine.begin() as conn:
            run_id = int(conn.execute(insert(AnalystQueryRun.__table__).values(
                user_id=principal.user_id, saved_query_id=saved_query_id, mode=mode.value, source=SOURCE_ID, tables=plan.tables,
                sql_text=plan.canonical_sql if status is QueryRunStatus.SUCCEEDED else _safe_sql_for_history(plan.canonical_sql),
                status=status.value, reason=reason, row_count=len(rows), duration_ms=duration, suppressed_groups=suppressed, created_at=now,
            )).inserted_primary_key[0])  # fmt: skip
            self._audit.record_in(
                conn, AuditEventType.QUERY_RUN, AuditOutcome.SUCCESS if status is QueryRunStatus.SUCCEEDED else AuditOutcome.FAILURE,
                request=request, actor_user_id=principal.user_id, actor_role=principal.role, resource=plan.tables[0],
                operation=mode.value[:16], record_id=str(run_id), reason=f"{status.value}:{reason}"[:64],
            )  # fmt: skip
            tables = ", ".join(plan.tables)
            if status is QueryRunStatus.SUCCEEDED:
                self._notify(conn, principal, NotificationCategory.QUERY_RESULT, f"Query #{run_id} completed: {len(rows)} row(s) from {tables}.", run_id)
                if suppressed:
                    self._notify(conn, principal, NotificationCategory.INFERENCE_RISK,
                                 f"Query #{run_id}: {suppressed} small group(s) were suppressed (fewer than {plan.k} rows).", run_id)  # fmt: skip
            elif reason == "source_unavailable":
                self._notify(conn, principal, NotificationCategory.SOURCE_DOWN, f"Query #{run_id} failed: the data source is unavailable.", run_id)
            else:
                self._notify(conn, principal, NotificationCategory.QUERY_RESULT, f"Query #{run_id} failed ({reason}).", run_id)
            if saved_query_id is not None:
                conn.execute(update(AnalystSavedQuery.__table__).where(S.id == saved_query_id).values(last_run_at=now))
        errors = [] if status is QueryRunStatus.SUCCEEDED else [{"code": reason, "message": {
            "timeout": "The query took too long and was stopped. Narrow it down (filters, LIMIT) and try again.",
            "source_unavailable": "The data source is unavailable right now. Nothing was returned.",
        }.get(reason, "The query could not be completed."), "pos": None}]  # fmt: skip
        return base | {"run_id": run_id, "status": status.value, "sql": plan.canonical_sql, "columns": [o.out() for o in plan.outputs],
                       "rows": rows, "row_count": len(rows), "truncated": truncated, "duration_ms": duration, "suppressed_groups": suppressed,
                       "warnings": warnings, "errors": errors, "tables": plan.tables}  # fmt: skip

    def _record_rejection(
        self, principal: Principal, sql: str, code: str, errors: list[dict[str, Any]], mode: QueryMode, saved_query_id: int | None,
        request: Request | None, base: dict[str, Any],
    ) -> dict[str, Any]:  # fmt: skip
        now = self._clock.now()
        status = QueryRunStatus.FAILED if base.get("status") == "failed" else QueryRunStatus.DENIED
        tables = self._tables_named(sql)
        with self.engine.begin() as conn:
            run_id = int(conn.execute(insert(AnalystQueryRun.__table__).values(
                user_id=principal.user_id, saved_query_id=saved_query_id, mode=mode.value, source=SOURCE_ID, tables=tables,
                sql_text=_safe_sql_for_history(sql), status=status.value, reason=code[:64], row_count=0, duration_ms=0,
                suppressed_groups=0, created_at=now,
            )).inserted_primary_key[0])  # fmt: skip
            self._audit.record_in(
                conn, AuditEventType.QUERY_RUN, AuditOutcome.DENIED if status is QueryRunStatus.DENIED else AuditOutcome.FAILURE,
                request=request, actor_user_id=principal.user_id, actor_role=principal.role, resource=tables[0] if tables else None,
                operation=mode.value[:16], record_id=str(run_id), reason=f"{status.value}:{code}"[:64],
            )  # fmt: skip
            self._notify(conn, principal, NotificationCategory.QUERY_RESULT, f"Query #{run_id} was blocked ({code}).", run_id)
            if saved_query_id is not None and code in POLICY_CODES:
                self._notifications.notify(conn, principal.user_id, NotificationCategory.SAVED_QUERY,
                                           f"Saved query #{saved_query_id} can no longer run under the current policy ({code}).",
                                           NotificationLink.SAVED_QUERY, saved_query_id)  # fmt: skip
        return base | {"run_id": run_id, "status": status.value, "errors": errors, "tables": tables}

    @staticmethod
    def _tables_named(sql: str) -> list[str]:
        """Allowlisted table names mentioned in a rejected query (for history/audit; never arbitrary text)."""
        words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", sql or ""))
        return [t for t in CATALOG if t in words][:6]

    def _notify(self, conn, principal: Principal, category: NotificationCategory, message: str, run_id: int) -> None:  # noqa: ANN001
        self._notifications.notify(conn, principal.user_id, category, message, NotificationLink.QUERY_RUN, run_id)

    # ------------------------------------------------------------------ history

    def _own_run(self, principal: Principal, run_id: int) -> Any:
        with self.engine.connect() as conn:
            row = conn.execute(select(AnalystQueryRun.__table__).where(R.id == run_id, R.user_id == principal.user_id)).first()
        if row is None:
            raise NotFound("run_not_found", detail="Query run not found.")
        return row

    def history(self, principal: Principal, *, status: str | None, limit: int, offset: int) -> tuple[list[dict[str, Any]], bool]:
        q = select(R.id, R.saved_query_id, R.mode, R.source, R.tables, R.sql_text, R.status, R.reason, R.row_count, R.duration_ms,
                   R.suppressed_groups, R.created_at).where(R.user_id == principal.user_id)  # fmt: skip
        if status:
            q = q.where(R.status == status)
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(q.order_by(R.id.desc()).limit(limit + 1).offset(offset))]
        return rows[:limit], len(rows) > limit

    def run_detail(self, principal: Principal, run_id: int) -> dict[str, Any]:
        return dict(self._own_run(principal, run_id)._mapping)

    def rerun(self, principal: Principal, run_id: int, request: Request | None) -> dict[str, Any]:
        row = self._own_run(principal, run_id)
        if row.status != QueryRunStatus.SUCCEEDED.value:
            raise Conflict("not_rerunnable", detail="Only successful queries can be rerun from history; edit the query instead.")
        return self.run(principal, row.sql_text, mode=QueryMode(row.mode), saved_query_id=row.saved_query_id, request=request)

    # ------------------------------------------------------------------ charts

    def visualize(
        self, principal: Principal, run_id: int, *, chart_type: str, dimension: str, measure: str, title: str | None,
        request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        row = self._own_run(principal, run_id)
        if row.status != QueryRunStatus.SUCCEEDED.value:
            raise Conflict("not_visualizable", detail="Only a successful query result can be visualised.")
        try:
            plan = self._plan(principal, row.sql_text)  # current policy, not the policy of the original run
        except QueryRejected as exc:
            raise Forbidden(exc.code, detail=f"The query is no longer permitted: {exc.message}") from None
        outs = {o.name: o for o in plan.outputs}
        dim = outs.get(dimension)
        if dim is None or dim.role != "dimension":
            raise InvalidInput("invalid_dimension", detail="Choose a dimension the policy lets you group by (unmasked category or date column).")
        meas: Output | None = None
        if measure != "__count__":
            meas = outs.get(measure)
            if meas is None or meas.role != "measure":
                raise InvalidInput("invalid_measure", detail="Choose a numeric measure the policy lets you aggregate, or the row count.")
        try:
            rows, _, suppressed, _ = self._execute(plan)
        except DBAPIError:
            raise InvalidInput("source_unavailable", detail="The data source is unavailable; the chart could not be built.") from None
        k = plan.k
        groups: dict[str, list[float]] = {}
        counts: dict[str, int] = {}
        for r in rows:
            label = "(empty)" if r.get(dimension) is None else str(r[dimension])
            counts[label] = counts.get(label, 0) + 1
            if meas is not None and r.get(measure) is not None:
                groups.setdefault(label, []).append(float(r[measure]))
        points = []
        small = 0
        for label, n in counts.items():
            if plan.aggregate:
                # rows are already groups of at least k (suppressed in SQL); combine only additive measures
                if meas is None:
                    value = float(n)
                elif len(groups.get(label, [])) > 1 and meas.func not in ("COUNT", "SUM"):
                    raise InvalidInput("ambiguous_measure", detail="Several rows share this dimension; choose a COUNT or SUM measure, or group the query by this dimension only.")
                else:
                    value = sum(groups.get(label, [0.0]))
            else:
                if n < k:  # a chart over individual rows: small categories are hidden too
                    small += 1
                    continue
                value = float(n) if meas is None else sum(groups.get(label, [0.0]))
            points.append({"label": label, "value": round(value, 4)})
        points.sort(key=lambda p: (-p["value"], p["label"]) if chart_type != "line" else (p["label"],))
        warnings = []
        if len(points) > MAX_CHART_POINTS:
            warnings.append(f"Only the first {MAX_CHART_POINTS} categories are shown.")
            points = points[:MAX_CHART_POINTS]
        hidden = small + suppressed
        if hidden:
            warnings.append(f"{hidden} category/categories with fewer than {k} rows are hidden.")
        self._audit.record(AuditEventType.VISUALIZATION, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                           actor_role=principal.role, resource=plan.tables[0], operation="chart", record_id=str(run_id), reason=chart_type)  # fmt: skip
        return {"run_id": run_id, "chart_type": chart_type, "title": (title or f"{'Rows' if meas is None else measure} by {dimension}")[:120],
                "dimension": dimension, "measure": measure, "points": points, "hidden_groups": hidden, "warnings": warnings}  # fmt: skip

    # ------------------------------------------------------------------ exports

    def export(self, principal: Principal, run_id: int, fmt: ExportFormat, request: Request | None) -> tuple[bytes, str, str]:
        row = self._own_run(principal, run_id)
        now = self._clock.now()

        def deny(reason: str, detail: str, status: ExportStatus = ExportStatus.DENIED) -> Exception:
            with self.engine.begin() as conn:
                eid = conn.execute(insert(AnalystExport.__table__).values(
                    user_id=principal.user_id, run_id=run_id, format=fmt.value, status=status.value, reason=reason[:64], row_count=0, created_at=now,
                )).inserted_primary_key[0]  # fmt: skip
                self._audit.record_in(conn, AuditEventType.DATA_EXPORT, AuditOutcome.DENIED if status is ExportStatus.DENIED else AuditOutcome.FAILURE,
                                      request=request, actor_user_id=principal.user_id, actor_role=principal.role,
                                      resource=(row.tables or [None])[0], operation="export", record_id=str(eid), reason=f"{fmt.value}:{reason}"[:64])  # fmt: skip
                self._notify(conn, principal, NotificationCategory.EXPORT, f"Export of query #{run_id} ({fmt.value}) was denied: {reason}.", run_id)
            return Forbidden(reason, detail=detail) if status is ExportStatus.DENIED else InvalidInput(reason, detail=detail)

        if row.status != QueryRunStatus.SUCCEEDED.value:
            raise deny("run_not_succeeded", "Only a successful query result can be exported.")
        try:
            plan = self._plan(principal, row.sql_text, max_rows=self._settings.analyst_max_export_rows)
        except QueryRejected as exc:
            raise deny(exc.code, f"The query is no longer permitted: {exc.message}") from None
        except PolicyUnavailable:
            raise deny("policy_unavailable", "The policy store is unavailable; nothing was exported.", ExportStatus.FAILED) from None
        planner = self._planner(principal)
        blocked = []
        for o in plan.outputs:
            if o.field is None:  # COUNT(*): no field value is exported
                continue
            ed = planner.decisions(o.table, PrivacyOperation.EXPORT).get(o.field)  # type: ignore[arg-type]
            if ed is None or not ed.allowed or (o.kind != "column" and ed.strategy is not MaskingStrategy.NONE):
                blocked.append(o.name)
                continue
            if o.kind == "column":  # export with the EXPORT rule's masking (it may differ from the read rule)
                o.strategy, o.reveal_first, o.reveal_last = (ed.strategy.value if ed.strategy else None), ed.reveal_first, ed.reveal_last
        if blocked:
            raise deny("export_not_permitted", f"No export rule allows these columns: {', '.join(blocked)}. Remove them or ask an administrator.")
        try:
            rows, truncated, _, _ = self._execute(plan)
        except DBAPIError:
            raise deny("source_unavailable", "The data source is unavailable; nothing was exported.", ExportStatus.FAILED) from None
        columns = [o.name for o in plan.outputs]
        body = exporters.to_csv(columns, rows) if fmt is ExportFormat.CSV else exporters.to_xlsx(columns, rows)
        with self.engine.begin() as conn:
            eid = conn.execute(insert(AnalystExport.__table__).values(
                user_id=principal.user_id, run_id=run_id, format=fmt.value, status=ExportStatus.COMPLETED.value,
                reason="truncated" if truncated else None, row_count=len(rows), created_at=now,
            )).inserted_primary_key[0]  # fmt: skip
            self._audit.record_in(conn, AuditEventType.DATA_EXPORT, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource=plan.tables[0], operation="export", record_id=str(eid),
                                  reason=f"{fmt.value}:completed")  # fmt: skip
            self._notify(conn, principal, NotificationCategory.EXPORT, f"Export of query #{run_id} completed: {len(rows)} row(s) as {fmt.value.upper()}.", run_id)
        media = "text/csv; charset=utf-8" if fmt is ExportFormat.CSV else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        return body, media, exporters.safe_filename(f"nishjay_query_{run_id}", fmt.value)

    def exports(self, principal: Principal, *, limit: int) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            q = select(X.id, X.run_id, X.format, X.status, X.reason, X.row_count, X.created_at).where(X.user_id == principal.user_id)
            return [dict(r._mapping) for r in conn.execute(q.order_by(X.id.desc()).limit(limit))]

    # ------------------------------------------------------------------ saved queries

    def _check_saved_sql(self, sql: str) -> str:
        try:
            return render(parse(sql))
        except QueryRejected as exc:
            raise InvalidInput("invalid_sql", detail=exc.message, errors=[{"loc": ["sql"], "code": exc.code, "message": exc.message}]) from None

    def saved(self, principal: Principal) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(select(AnalystSavedQuery.__table__).where(S.owner_user_id == principal.user_id).order_by(S.name))]
        for r in rows:  # validity under the CURRENT policy (nothing is executed)
            v = self.validate(principal, r["sql_text"])
            r["valid"] = v["ok"]
            r["invalid_reason"] = None if v["ok"] else v["errors"][0]["code"]
        return rows

    def save(self, principal: Principal, *, name: str, description: str | None, sql: str, saved_id: int | None, request: Request | None) -> dict[str, Any]:
        canonical = self._check_saved_sql(sql)
        clean_name = " ".join(name.split())[:100]
        if not clean_name:
            raise InvalidInput("invalid_name", errors=[{"loc": ["name"], "code": "required", "message": "required"}])
        desc = sanitize(" ".join(description.split())[:500]) if description else None
        now = self._clock.now()
        with self.engine.begin() as conn:
            dup = conn.execute(select(S.id).where(S.owner_user_id == principal.user_id, S.name == clean_name)).first()
            if dup is not None and dup.id != saved_id:
                raise Conflict("duplicate_name", detail="You already have a saved query with that name.", ref_id=dup.id)
            if saved_id is None:
                saved_id = int(conn.execute(insert(AnalystSavedQuery.__table__).values(
                    owner_user_id=principal.user_id, name=clean_name, description=desc, source=SOURCE_ID, sql_text=canonical,
                    created_at=now, updated_at=now,
                )).inserted_primary_key[0])  # fmt: skip
                reason = "created"
            else:
                n = conn.execute(update(AnalystSavedQuery.__table__).where(S.id == saved_id, S.owner_user_id == principal.user_id).values(
                    name=clean_name, description=desc, sql_text=canonical, updated_at=now)).rowcount  # fmt: skip
                if n != 1:
                    raise NotFound("saved_query_not_found", detail="Saved query not found.")
                reason = "updated"
            self._audit.record_in(conn, AuditEventType.QUERY_SAVED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, operation="save", record_id=str(saved_id), reason=reason)  # fmt: skip
        return self._own_saved(principal, saved_id)

    def _own_saved(self, principal: Principal, saved_id: int) -> dict[str, Any]:
        with self.engine.connect() as conn:
            row = conn.execute(select(AnalystSavedQuery.__table__).where(S.id == saved_id, S.owner_user_id == principal.user_id)).first()
        if row is None:  # another analyst's query looks exactly like a missing one
            raise NotFound("saved_query_not_found", detail="Saved query not found.")
        r = dict(row._mapping)
        v = self.validate(principal, r["sql_text"])
        return r | {"valid": v["ok"], "invalid_reason": None if v["ok"] else v["errors"][0]["code"]}

    def delete_saved(self, principal: Principal, saved_id: int, request: Request | None) -> None:
        with self.engine.begin() as conn:
            n = conn.execute(delete(AnalystSavedQuery.__table__).where(S.id == saved_id, S.owner_user_id == principal.user_id)).rowcount
            if n != 1:
                raise NotFound("saved_query_not_found", detail="Saved query not found.")
            self._audit.record_in(conn, AuditEventType.QUERY_SAVED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, operation="delete", record_id=str(saved_id), reason="deleted")  # fmt: skip

    def run_saved(self, principal: Principal, saved_id: int, request: Request | None) -> dict[str, Any]:
        sq = self._own_saved(principal, saved_id)
        return self.run(principal, sq["sql_text"], mode=QueryMode.SAVED, saved_query_id=saved_id, request=request)

    # ------------------------------------------------------------------ natural language

    def _columns(self, principal: Principal, table: str) -> list[nlgen.Column]:
        return [nlgen.Column(f["field"], f["kind"], f["searchable"], f["allowed"]) for f in self._records.explain(principal, table)]

    def schema_text(self, principal: Principal, tables: list[str] | None = None) -> str:
        lines = ["Permitted schema (column: masking; only 'none' columns may be filtered, grouped, sorted or aggregated):"]
        for t in tables or accessible_tables(principal):
            cols = [f"{f['field']} ({f['kind']}: {f['strategy'] if f['allowed'] else 'not permitted'})" for f in self._records.explain(principal, t) if f["allowed"]]
            if cols:
                lines.append(f"- {t}: " + ", ".join(cols))
        return "\n".join(lines)

    def nl_query(self, principal: Principal, *, table: str, request_text: str, http_request: Request | None) -> dict[str, Any]:
        if table not in accessible_tables(principal):
            raise NotFound("unknown_table", detail="No such data source or table for your role.")
        if not request_text.strip() or len(request_text) > 1000:
            raise InvalidInput("invalid_request_text", errors=[{"loc": ["request"], "code": "length", "message": "1-1000 characters"}])
        stages = None
        if self._ai.model is not None:
            res = self._ai.run(principal, mode="sql", prompt=request_text, table=None, record_id=None, request=http_request,
                               server_context=self.schema_text(principal, [table]) + f"\nUse table: {table}")  # fmt: skip
            stages = res["stages"]
            raw = res.get("output") or ""
            m = re.search(r"```(?:sql)?\s*(.*?)```", raw, re.S | re.I)
            sql = (m.group(1) if m else raw).strip()
            engine, explanation = res.get("engine"), "Generated by the AI model from the sanitised request and the permitted schema."
            if res["status"] != "completed" or not sql:
                return {"sql": None, "engine": engine, "explanation": "The AI model could not generate SQL for this request.",
                        "validation": None, "stages": stages, "model_configured": True}  # fmt: skip
            if re.search(r"\[(PERSON|EMAIL|PHONE|CARD|AADHAAR|PAN|ACCOUNT|CUSTREF)_\d+\]", sql):
                explanation += " Personal data in the request was replaced by placeholders: add filter values yourself if the policy allows them."
        else:
            gen = nlgen.generate(request_text, table, self._columns(principal, table), self._clock.now())
            if gen.sql is None:
                return {"sql": None, "engine": "deterministic_fallback", "explanation": gen.explanation, "validation": None,
                        "stages": None, "model_configured": False}  # fmt: skip
            sql, engine, explanation = gen.sql, "deterministic_fallback", gen.explanation
        v = self.validate(principal, sql)
        return {"sql": v["sql"] or sql, "engine": engine, "explanation": explanation, "validation": v, "stages": stages,
                "model_configured": self._ai.model is not None}  # fmt: skip

    # ------------------------------------------------------------------ AI assistant

    def assist(self, principal: Principal, *, mode: str, prompt: str, sql: str | None, run_id: int | None, request: Request | None) -> dict[str, Any]:
        context = [self.schema_text(principal)]
        if sql:
            v = self.validate(principal, sql)
            context.append("SQL (validated by the server):\n" + v["sql"] if v["ok"] else
                           "SQL (rejected by the server: " + v["errors"][0]["message"] + "):\n" + _safe_sql_for_history(sql))  # fmt: skip
        if run_id is not None:
            row = self._own_run(principal, run_id)
            if row.status == QueryRunStatus.SUCCEEDED.value:
                try:
                    plan = self._plan(principal, row.sql_text, max_rows=20)
                    rows, _, _, _ = self._execute(plan)
                    header = [o.name + (" (masked)" if o.out()["masked"] else "") for o in plan.outputs]
                    lines = [" | ".join(header)] + [" | ".join(str(r[o.name]) for o in plan.outputs) for r in rows]
                    context.append(f"Actual result of query #{run_id} (first {len(rows)} rows, masked by policy on the server):\n" + "\n".join(lines))
                except QueryRejected as exc:
                    context.append(f"Query #{run_id} is no longer permitted ({exc.code}); no rows were included.")
            else:
                context.append(f"Query #{run_id} did not run: status {row.status}, reason {row.reason}.")
        return self._ai.run(principal, mode=mode, prompt=prompt, table=None, record_id=None, request=request, server_context="\n\n".join(context))

    # ------------------------------------------------------------------ overview

    def overview(self, principal: Principal, *, days: int) -> dict[str, Any]:
        now = self._clock.now()
        start = datetime.combine((now - timedelta(days=days - 1)).date(), dtime.min)
        tables = accessible_tables(principal)
        analysable = []
        distribution_options = []
        for t in tables:
            fields = self._records.explain(principal, t)
            if any(f["allowed"] for f in fields):
                analysable.append(t)
            distribution_options += [{"table": t, "field": f["field"]} for f in fields if f["searchable"] and f["kind"] in ("code", "flag")]
        with self.engine.connect() as conn:
            datasets = int(conn.execute(select(func.count()).select_from(Dataset.__table__).where(
                Dataset.__table__.c.status == DatasetStatus.IMPORTED.value, Dataset.__table__.c.resource.in_(analysable or [""])
            )).scalar_one())  # fmt: skip
            mine = R.user_id == principal.user_id
            executed = int(conn.execute(select(func.count()).where(mine, R.status == QueryRunStatus.SUCCEEDED.value)).scalar_one())
            exports = int(conn.execute(select(func.count()).where(X.user_id == principal.user_id, X.status == ExportStatus.COMPLETED.value)).scalar_one())
            day = func.date(R.created_at)
            per_day = conn.execute(select(day.label("d"), R.status, func.count().label("n"), func.coalesce(func.sum(R.row_count), 0).label("rows"))
                                   .where(mine, R.created_at >= start).group_by(day, R.status)).all()  # fmt: skip
            recent = [dict(r._mapping) for r in conn.execute(
                select(R.id, R.mode, R.source, R.tables, R.status, R.reason, R.row_count, R.created_at, R.saved_query_id)
                .where(mine).order_by(R.id.desc()).limit(5))]  # fmt: skip
        series = {(start.date() + timedelta(days=i)).isoformat(): {"date": (start.date() + timedelta(days=i)).isoformat(), "rows": 0,
                  "succeeded": 0, "denied": 0, "failed": 0} for i in range(days)}  # fmt: skip
        for r in per_day:
            key = r.d.isoformat() if hasattr(r.d, "isoformat") else str(r.d)
            if key in series:
                series[key][r.status] += int(r.n)
                series[key]["rows"] += int(r.rows)
        return {
            "kpis": {"accessible_datasets": datasets, "accessible_tables": len(analysable), "queries_executed": executed, "exports_completed": exports},
            "tables": [{"name": t, "label": TABLE_LABELS.get(t, t)} for t in analysable],
            "activity": list(series.values()), "days": days, "recent": recent, "distribution_options": distribution_options,
            "source": SOURCE, "as_of": now,
        }  # fmt: skip

    def distribution(self, principal: Principal, *, table: str, field: str, request: Request | None) -> dict[str, Any]:
        if table not in accessible_tables(principal) or field not in CATALOG.get(table, {}):
            raise NotFound("unknown_field", detail="No such table or field for your role.")
        sql = f"SELECT {field}, COUNT(*) AS count FROM {table} GROUP BY {field} ORDER BY count DESC LIMIT 20"
        try:
            plan = self._plan(principal, sql)
        except QueryRejected as exc:
            raise Forbidden(exc.code, detail=exc.message) from None
        try:
            rows, _, suppressed, _ = self._execute(plan)
        except DBAPIError:
            raise InvalidInput("source_unavailable", detail="The data source is unavailable.") from None
        self._audit.record(AuditEventType.QUERY_RUN, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                           actor_role=principal.role, resource=table, operation="distribution", reason="succeeded:distribution")  # fmt: skip
        return {"table": table, "field": field, "sql": plan.canonical_sql, "k": plan.k, "hidden_groups": suppressed,
                "points": [{"label": "(empty)" if r[field] is None else str(r[field]), "value": int(r["count"])} for r in rows]}  # fmt: skip

    # ------------------------------------------------------------------ activity

    def activity(
        self, principal: Principal, *, q: str | None, action: str | None, source: str | None, outcome: str | None,
        since: datetime | None, until: datetime | None, limit: int, before_id: int | None,
    ) -> tuple[list[dict[str, Any]], int | None]:  # fmt: skip
        query = select(A.id, A.occurred_at, A.event_type, A.outcome, A.resource, A.operation, A.record_id, A.reason, A.request_id).where(
            A.actor_user_id == principal.user_id
        )
        et = type_coerce(A.event_type, String)
        if action:
            query = query.where(et == action)
        if source:
            query = query.where(A.resource == source)
        if outcome:
            query = query.where(A.outcome == outcome)
        if since:
            query = query.where(A.occurred_at >= since)
        if until:
            query = query.where(A.occurred_at <= until)
        if q:
            like = q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.where(or_(et.like(like, escape="\\"), A.resource.like(like, escape="\\"), A.record_id == q.strip()))
        if before_id is not None:
            query = query.where(A.id < before_id)
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(query.order_by(A.id.desc()).limit(limit + 1))]
        more = len(rows) > limit
        rows = rows[:limit]
        return rows, (rows[-1]["id"] if more and rows else None)


__all__ = ["AnalystService"]
