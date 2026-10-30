"""/api/v1/analyst: the Data Analyst workspace (Task 06).

Permissions (analyst role only): ``analyst:work`` for reading the workspace, ``analyst:query`` to validate, run,
visualise and generate SQL, ``analyst:export`` for CSV/Excel, ``analyst:save_queries`` for saved queries. Writes also
need the CSRF token and a trusted Origin. Identity always comes from the session. Temporary access, blind checks,
record detail and the AI gateway reuse the Task 05 services (same rules, same audit). 422 bodies never echo input.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, Response, status

from app.api.deps import admin_api_error
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.models.enums import ExportFormat, QueryMode
from app.privacy import Principal
from app.schemas import analyst as a
from app.schemas import support as s
from app.services.access_requests import AccessRequestService
from app.services.ai_gateway import AiGateway
from app.services.analyst import AnalystService
from app.services.blind_check import BlindCheckService
from app.services.protected_data import DataAccessError
from app.services.records import RecordsService
from app.services.workspace_errors import AdminError

PREFIX = "/api/v1/analyst"
router = APIRouter(prefix=PREFIX, tags=["analyst workspace"])
Work = Annotated[SessionContext, Depends(require_permission(Permission.ANALYST_WORK))]
Querier = Annotated[SessionContext, Depends(require_permission(Permission.ANALYST_QUERY))]
Exporter = Annotated[SessionContext, Depends(require_permission(Permission.ANALYST_EXPORT))]
Saver = Annotated[SessionContext, Depends(require_permission(Permission.ANALYST_SAVE_QUERIES))]
Csrf = Annotated[SessionContext, Depends(require_csrf)]
Rid = Annotated[int, Path(ge=1, le=s.MAX_ID)]


def _svc(request: Request) -> AnalystService:
    return request.app.state.analyst


def _p(ctx: SessionContext) -> Principal:
    return Principal.from_session(ctx)


def _err(exc: AdminError) -> ApiError:
    return admin_api_error(exc)


# ------------------------------------------------------------------ overview, schema, masking


@router.get("/overview", response_model=a.OverviewOut)
def overview(q: Annotated[a.OverviewQuery, Query()], ctx: Work, svc: AnalystService = Depends(_svc)) -> a.OverviewOut:
    """KPIs and charts from the caller's own persisted query and export history, and the tables the policy opens."""
    return a.OverviewOut.model_validate(svc.overview(_p(ctx), days=q.days))


@router.get("/distribution", response_model=a.DistributionOut)
def distribution(request: Request, q: Annotated[a.DistributionQuery, Query()], ctx: Querier, svc: AnalystService = Depends(_svc)) -> a.DistributionOut:
    """COUNT(*) by one unmasked category, through the query pipeline (small groups hidden)."""
    try:
        return a.DistributionOut.model_validate(svc.distribution(_p(ctx), table=q.table, field=q.field, request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.get("/sources", response_model=list[s.SourceOut])
def sources(ctx: Work, svc: AnalystService = Depends(_svc)) -> list[s.SourceOut]:
    return [s.SourceOut.model_validate(x) for x in svc.sources(_p(ctx))]


@router.get("/masking/{table}", response_model=a.MaskingOut)
def masking(table: Annotated[str, Path(max_length=64)], ctx: Work, svc: AnalystService = Depends(_svc)) -> a.MaskingOut:
    try:
        return a.MaskingOut.model_validate(svc.masking(_p(ctx), table))
    except AdminError as exc:
        raise _err(exc) from None


# ------------------------------------------------------------------ queries


@router.post("/queries/validate", response_model=a.ValidateOut)
def validate(body: a.SqlIn, ctx: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.ValidateOut:
    """Parse and authorise without executing."""
    return a.ValidateOut.model_validate(svc.validate(_p(ctx), body.sql))


@router.post("/queries/format", response_model=a.FormatOut)
def format_sql(body: a.SqlIn, _: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.FormatOut:
    return a.FormatOut.model_validate(svc.format(body.sql))


@router.post("/queries/run", response_model=a.RunOut)
def run(body: a.RunIn, request: Request, ctx: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.RunOut:
    """Validate against the current policy, execute read-only, mask, record history. A rejected query is answered with
    ``status: denied`` and reasons (nothing was executed)."""
    try:
        return a.RunOut.model_validate(svc.run(_p(ctx), body.sql, mode=QueryMode(body.mode), request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/queries/nl", response_model=a.NlOut)
def nl_query(body: a.NlIn, request: Request, ctx: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.NlOut:
    """Natural language -> SQL for review (never executed here). AI model if configured, else a labelled fallback."""
    if body.source != "nishjay_business":
        raise ApiError(404, "unknown_source", "No such data source.")
    try:
        return a.NlOut.model_validate(svc.nl_query(_p(ctx), table=body.table, request_text=body.request, http_request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.get("/queries/history", response_model=a.HistoryPage)
def history(q: Annotated[a.HistoryQuery, Query()], ctx: Work, svc: AnalystService = Depends(_svc)) -> a.HistoryPage:
    items, more = svc.history(_p(ctx), status=q.status, limit=q.limit, offset=q.offset)
    return a.HistoryPage(items=[a.HistoryItem.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/queries/history/{run_id}", response_model=a.HistoryItem)
def history_item(run_id: Rid, ctx: Work, svc: AnalystService = Depends(_svc)) -> a.HistoryItem:
    try:
        return a.HistoryItem.model_validate(svc.run_detail(_p(ctx), run_id))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/queries/history/{run_id}/rerun", response_model=a.RunOut)
def rerun(run_id: Rid, request: Request, ctx: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.RunOut:
    try:
        return a.RunOut.model_validate(svc.rerun(_p(ctx), run_id, request))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/queries/history/{run_id}/visualize", response_model=a.ChartOut)
def visualize(run_id: Rid, body: a.VisualizeIn, request: Request, ctx: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.ChartOut:
    """Chart data computed on the server from a re-run of the query under the current policy."""
    try:
        return a.ChartOut.model_validate(svc.visualize(_p(ctx), run_id, chart_type=body.chart_type, dimension=body.dimension,
                                                       measure=body.measure, title=body.title, request=request))  # fmt: skip
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/queries/history/{run_id}/export", responses={200: {"content": {"text/csv": {}, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {}}}})
def export(run_id: Rid, body: a.ExportIn, request: Request, ctx: Exporter, _c: Csrf, svc: AnalystService = Depends(_svc)) -> Response:
    """CSV or Excel of the query result, re-executed now; every column needs an EXPORT policy rule and is masked with it."""
    try:
        data, media, filename = svc.export(_p(ctx), run_id, ExportFormat(body.format), request)
    except AdminError as exc:
        raise _err(exc) from None
    return Response(data, media_type=media, headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "no-store"})


@router.get("/exports", response_model=list[a.ExportOut])
def exports(ctx: Work, svc: AnalystService = Depends(_svc)) -> list[a.ExportOut]:
    return [a.ExportOut.model_validate(e) for e in svc.exports(_p(ctx), limit=50)]


# ------------------------------------------------------------------ saved queries


@router.get("/saved-queries", response_model=list[a.SavedOut])
def saved(ctx: Saver, svc: AnalystService = Depends(_svc)) -> list[a.SavedOut]:
    """The caller's own saved queries, each checked against the CURRENT policy (nothing is executed)."""
    return [a.SavedOut.model_validate(x) for x in svc.saved(_p(ctx))]


@router.post("/saved-queries", response_model=a.SavedOut, status_code=status.HTTP_201_CREATED)
def save(body: a.SavedIn, request: Request, ctx: Saver, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.SavedOut:
    try:
        return a.SavedOut.model_validate(svc.save(_p(ctx), name=body.name, description=body.description, sql=body.sql, saved_id=None, request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.put("/saved-queries/{saved_id}", response_model=a.SavedOut)
def update_saved(saved_id: Rid, body: a.SavedIn, request: Request, ctx: Saver, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.SavedOut:
    try:
        return a.SavedOut.model_validate(svc.save(_p(ctx), name=body.name, description=body.description, sql=body.sql, saved_id=saved_id, request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.delete("/saved-queries/{saved_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved(saved_id: Rid, request: Request, ctx: Saver, _c: Csrf, svc: AnalystService = Depends(_svc)) -> None:
    try:
        svc.delete_saved(_p(ctx), saved_id, request)
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/saved-queries/{saved_id}/run", response_model=a.RunOut)
def run_saved(saved_id: Rid, request: Request, ctx: Saver, _q: Querier, _c: Csrf, svc: AnalystService = Depends(_svc)) -> a.RunOut:
    """Re-validated against the current policy on every run (a saved query stores no permission)."""
    try:
        return a.RunOut.model_validate(svc.run_saved(_p(ctx), saved_id, request))
    except AdminError as exc:
        raise _err(exc) from None


# ------------------------------------------------------------------ record detail, temporary access, blind checks (Task 05 services)


def _records(request: Request) -> RecordsService:
    return request.app.state.records


def _access(request: Request) -> AccessRequestService:
    return request.app.state.access_requests


def _blind(request: Request) -> BlindCheckService:
    return request.app.state.blind_checks


@router.get("/records/{source}/{table}/{record_id}", response_model=s.RecordDetailOut)
def record_detail(
    source: Annotated[str, Path(max_length=64)], table: Annotated[str, Path(max_length=64)], record_id: Rid, request: Request,
    ctx: Work, svc: RecordsService = Depends(_records),
) -> s.RecordDetailOut:  # fmt: skip
    """One masked record with field explanations and the values of an ACTIVE temporary grant of the caller."""
    try:
        return s.RecordDetailOut.model_validate(svc.record(_p(ctx), source=source, table=table, record_id=record_id, request=request))
    except AdminError as exc:
        raise _err(exc) from None
    except DataAccessError as exc:
        raise ApiError(exc.status_code, exc.code, exc.detail) from None


@router.get("/access-requests/requestable", response_model=list[s.RequestableOut])
def requestable(ctx: Work, svc: AccessRequestService = Depends(_access)) -> list[s.RequestableOut]:
    return [s.RequestableOut.model_validate(r) for r in svc.requestable(_p(ctx))]


@router.get("/access-requests", response_model=s.AccessRequestPage)
def my_requests(q: Annotated[s.AccessListQuery, Query()], ctx: Work, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestPage:
    items, more = svc.list_for_requester(_p(ctx), status=q.status.value if q.status else None, limit=q.limit, offset=q.offset)
    return s.AccessRequestPage(items=[s.AccessRequestOut.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/access-requests/{request_id}", response_model=s.AccessRequestOut)
def my_request(request_id: Rid, ctx: Work, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    try:
        return s.AccessRequestOut.model_validate(svc.get_for_requester(_p(ctx), request_id))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/access-requests", response_model=s.AccessRequestOut, status_code=status.HTTP_201_CREATED)
def create_request(body: s.AccessRequestIn, request: Request, ctx: Work, _c: Csrf, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    """Same dual-approval rules as Task 05: two different approvers, never the requester, at most 30 minutes."""
    if body.source != "nishjay_business":
        raise ApiError(404, "unknown_source", "No such data source.")
    try:
        return s.AccessRequestOut.model_validate(svc.create(
            _p(ctx), resource=body.table, record_id=body.record_id, fields=body.fields, reason=body.reason, minutes=body.minutes,
            ticket_id=body.ticket_id, request=request,
        ))  # fmt: skip
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/access-requests/{request_id}/revoke", response_model=s.AccessRequestOut)
def withdraw(request_id: Rid, request: Request, ctx: Work, _c: Csrf, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    try:
        return s.AccessRequestOut.model_validate(svc.revoke(_p(ctx), request_id, as_approver=False, request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.get("/blind-checks/rules", response_model=list[s.BlindRuleOut])
def blind_rules(ctx: Work, svc: BlindCheckService = Depends(_blind)) -> list[s.BlindRuleOut]:
    return [s.BlindRuleOut.model_validate(r) for r in svc.rules(_p(ctx))]


@router.post("/blind-checks", response_model=s.BlindCheckOut)
def blind_check(body: s.BlindCheckIn, request: Request, ctx: Work, _c: Csrf, svc: BlindCheckService = Depends(_blind)) -> s.BlindCheckOut:
    try:
        return s.BlindCheckOut.model_validate(svc.run(_p(ctx), body.rule_id, body.customer_id, body.value, request))
    except AdminError as exc:
        raise _err(exc) from None


# ------------------------------------------------------------------ AI assistant and activity


def _ai(request: Request) -> AiGateway:
    return request.app.state.ai_gateway


@router.get("/assistant/status", response_model=s.AssistantStatusOut)
def assistant_status(_: Work, ai: AiGateway = Depends(_ai)) -> s.AssistantStatusOut:
    return s.AssistantStatusOut.model_validate(ai.status())


@router.post("/assistant", response_model=s.AssistOut)
def assist(body: a.AnalystAssistIn, request: Request, ctx: Work, _c: Csrf, svc: AnalystService = Depends(_svc)) -> s.AssistOut:
    """The shared privacy gateway; the server adds the permitted schema and, for a run id, the actual masked rows."""
    try:
        return s.AssistOut.model_validate(svc.assist(_p(ctx), mode=body.mode, prompt=body.prompt, sql=body.sql, run_id=body.run_id, request=request))
    except AdminError as exc:
        raise _err(exc) from None


@router.get("/activity", response_model=s.ActivityPage)
def activity(q: Annotated[a.ActivityQuery, Query()], ctx: Work, svc: AnalystService = Depends(_svc)) -> s.ActivityPage:
    items, nxt = svc.activity(_p(ctx), q=q.q, action=q.action, source=q.source, outcome=q.outcome, since=q.since, until=q.until,
                              limit=q.limit, before_id=q.before_id)  # fmt: skip
    return s.ActivityPage(items=[s.ActivityOut.model_validate(i) for i in items], next_before_id=nxt)
