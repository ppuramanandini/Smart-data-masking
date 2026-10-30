"""/api/v1/fraud: the Fraud Investigator workspace (Task 08).

Permissions (fraud role): ``fraud:work`` to read the workspace (overview, own + unassigned cases, records, masking,
access requests, AI, activity); ``fraud:execute`` to request / cancel investigation runs on OWN eligible cases;
``fraud:batch_execute`` for sequential batches; ``fraud:resolve`` to decide a case in human review or escalation.
Writes also need the CSRF token and a trusted Origin. Identity always comes from the session; every case, execution,
batch and record is re-authorised on the server on every request (including each poll of an event stream).

Live progress: ``GET /executions/{id}/events`` and ``GET /batches/{id}/events`` are Server-Sent Events replaying the
PERSISTED event history (``Last-Event-ID`` / ``after`` resume after a reconnect). The browser never runs anything.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse

from app.api.deps import admin_api_error
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.fraud.assistant import FraudAssistant
from app.fraud.cases import CaseService
from app.fraud.executions import ExecutionService
from app.privacy import Principal
from app.schemas import analyst as a
from app.schemas import fraud as f
from app.schemas import support as s
from app.services.access_requests import AccessRequestService
from app.services.ai_gateway import AiGateway
from app.services.analyst import AnalystService
from app.services.protected_data import DataAccessError
from app.services.records import RecordsService
from app.services.workspace_errors import AdminError

PREFIX = "/api/v1/fraud"
router = APIRouter(prefix=PREFIX, tags=["fraud investigator workspace"])
Work = Annotated[SessionContext, Depends(require_permission(Permission.FRAUD_WORK))]
Executor = Annotated[SessionContext, Depends(require_permission(Permission.FRAUD_EXECUTE))]
Batcher = Annotated[SessionContext, Depends(require_permission(Permission.FRAUD_BATCH_EXECUTE))]
Resolver = Annotated[SessionContext, Depends(require_permission(Permission.FRAUD_RESOLVE))]
Csrf = Annotated[SessionContext, Depends(require_csrf)]
Rid = Annotated[int, Path(ge=1, le=s.MAX_ID)]
STREAM_SECONDS = 300  # one SSE connection; EventSource reconnects with Last-Event-ID afterwards
RELATED = ("accounts", "transactions", "fraud_alerts", "loans", "support_tickets")


def _cases(request: Request) -> CaseService:
    request.app.state.fraud.ensure_worker()
    return request.app.state.fraud.cases


def _ex(request: Request) -> ExecutionService:
    request.app.state.fraud.ensure_worker()
    return request.app.state.fraud.executions


def _p(ctx: SessionContext) -> Principal:
    return Principal.from_session(ctx)


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except AdminError as exc:
        raise admin_api_error(exc) from None
    except DataAccessError as exc:
        raise ApiError(exc.status_code, exc.code, exc.detail) from None


# ------------------------------------------------------------------ overview and cases


@router.get("/overview")
def overview(ctx: Work, svc: CaseService = Depends(_cases)) -> dict[str, Any]:
    return jsonable_encoder(svc.overview(_p(ctx)))


@router.get("/cases", response_model=f.CasePage)
def cases(request: Request, q: Annotated[f.CaseQuery, Query()], ctx: Work, svc: CaseService = Depends(_cases)) -> f.CasePage:
    return f.CasePage.model_validate(jsonable_encoder(_call(svc.list, _p(ctx), **q.model_dump(), request=request)))


@router.get("/cases/{case_id}")
def case_detail(case_id: Rid, request: Request, ctx: Work, svc: CaseService = Depends(_cases)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.detail, _p(ctx), case_id, request))


@router.post("/cases/{case_id}/claim")
def claim(case_id: Rid, request: Request, ctx: Work, _c: Csrf, svc: CaseService = Depends(_cases)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.claim, _p(ctx), case_id, request))


@router.post("/cases/{case_id}/decision")
def decide(case_id: Rid, body: f.DecisionIn, request: Request, ctx: Resolver, _c: Csrf, svc: CaseService = Depends(_cases)) -> dict[str, Any]:
    """Final investigator decision on an OWN case in human review or escalation (confirmed fraud / false positive)."""
    return jsonable_encoder(_call(svc.decide, _p(ctx), case_id, body.decision, body.note, request))


@router.post("/cases/{case_id}/execute", status_code=status.HTTP_202_ACCEPTED)
def execute(case_id: Rid, body: f.ExecuteIn, request: Request, ctx: Executor, _c: Csrf, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    """Queue the investigation workflow for an OWN, eligible case (re-validated here). The same idempotency key returns
    the original execution. 409 when the case is not eligible or already has an active run."""
    return jsonable_encoder(_call(svc.request, _p(ctx), case_id, body.idempotency_key, request))


# ------------------------------------------------------------------ executions


@router.get("/executions/{execution_id}")
def execution(execution_id: Rid, ctx: Work, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.get, _p(ctx), execution_id))


@router.post("/executions/{execution_id}/cancel")
def cancel(execution_id: Rid, request: Request, ctx: Executor, _c: Csrf, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.cancel, _p(ctx), execution_id, request))


def _sse(event: str, data: Any, event_id: int | None = None) -> str:
    head = f"id: {event_id}\n" if event_id is not None else ""
    return f"{head}event: {event}\ndata: {json.dumps(jsonable_encoder(data), separators=(',', ':'))}\n\n"


@router.get("/executions/{execution_id}/events", response_class=StreamingResponse)
def execution_events(
    execution_id: Rid, request: Request, ctx: Work, after: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    svc: ExecutionService = Depends(_ex),
) -> StreamingResponse:  # fmt: skip
    """Server-Sent Events: the run's persisted events after ``after`` (or ``Last-Event-ID``), then live ones."""
    principal = _p(ctx)
    last = request.headers.get("last-event-id", "")
    cursor = int(last) if last.isdigit() and int(last) < 1_000_000 else after
    _call(svc.events_after, principal, execution_id, cursor)  # authorise before the stream starts (404 otherwise)

    def stream() -> Iterator[str]:
        pos, idle, end_at = cursor, 0, time.monotonic() + STREAM_SECONDS
        yield "retry: 2000\n\n"
        while time.monotonic() < end_at:
            try:
                events, ended = svc.events_after(principal, execution_id, pos)
            except (AdminError, DataAccessError):
                yield _sse("error", {"code": "not_available"})
                return
            for e in events:
                pos = e["seq"]
                yield _sse(e["event_type"], e, e["seq"])
            if ended:
                yield _sse("end", {"execution_id": execution_id})
                return
            idle = 0 if events else idle + 1
            if idle and idle % 30 == 0:
                yield ": keep-alive\n\n"
            time.sleep(0.5)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ batches


@router.post("/batches/validate")
def validate_batch(body: f.BatchSelectIn, ctx: Batcher, _c: Csrf, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    """Pre-execution validation of a selection: eligible cases in execution order, and every exclusion with its reason."""
    return jsonable_encoder(_call(svc.validate, _p(ctx), body.case_ids))


@router.post("/batches", status_code=status.HTTP_202_ACCEPTED)
def start_batch(body: f.BatchStartIn, request: Request, ctx: Batcher, _c: Csrf, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.start_batch, _p(ctx), body.case_ids, body.idempotency_key, request))


@router.get("/batches")
def batches(ctx: Work, svc: ExecutionService = Depends(_ex)) -> list[dict[str, Any]]:
    return jsonable_encoder(svc.batches(_p(ctx)))


@router.get("/batches/{batch_id}")
def batch(batch_id: Rid, ctx: Work, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.get_batch, _p(ctx), batch_id))


@router.post("/batches/{batch_id}/control")
def control_batch(batch_id: Rid, body: f.BatchActionIn, request: Request, ctx: Batcher, _c: Csrf, svc: ExecutionService = Depends(_ex)) -> dict[str, Any]:
    """pause (after the current case), resume, or cancel (pending cases are skipped; the running case finishes safely)."""
    return jsonable_encoder(_call(svc.control_batch, _p(ctx), batch_id, body.action, request))


@router.get("/batches/{batch_id}/events", response_class=StreamingResponse)
def batch_events(batch_id: Rid, ctx: Work, svc: ExecutionService = Depends(_ex)) -> StreamingResponse:
    """Server-Sent Events: a ``batch`` snapshot whenever the persisted batch state changes, until it ends."""
    principal = _p(ctx)
    _call(svc.get_batch, principal, batch_id)

    def stream() -> Iterator[str]:
        last, seq, end_at = "", 0, time.monotonic() + STREAM_SECONDS
        yield "retry: 2000\n\n"
        while time.monotonic() < end_at:
            try:
                snap = jsonable_encoder(svc.get_batch(principal, batch_id))
            except (AdminError, DataAccessError):
                yield _sse("error", {"code": "not_available"})
                return
            snap.pop("elapsed_ms", None)
            body = json.dumps(snap, sort_keys=True)
            if body != last:
                last, seq = body, seq + 1
                yield _sse("batch", snap, seq)
            if snap["status"] in ("completed", "cancelled"):
                yield _sse("end", {"batch_id": batch_id})
                return
            time.sleep(0.7)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ customer records (reuses the Task 05 records service)


def _records(request: Request) -> RecordsService:
    return request.app.state.records


@router.get("/sources", response_model=list[s.SourceOut])
def sources(ctx: Work, svc: RecordsService = Depends(_records)) -> list[s.SourceOut]:
    return [s.SourceOut.model_validate(x) for x in svc.sources(_p(ctx))]


def _case_customer(request: Request, principal: Principal, case_id: int) -> int:
    detail = _call(request.app.state.fraud.cases.detail, principal, case_id, request)
    return int(detail["customer_id"])


@router.get("/records", response_model=s.RecordPage)
def search_records(request: Request, q: Annotated[f.FraudRecordQuery, Query()], ctx: Work, svc: RecordsService = Depends(_records)) -> s.RecordPage:
    """Masked search (equality on a field visible unmasked, optional sort). With ``case_id`` the search is limited to the
    case's customer, so only evidence relevant to that ticket is listed."""
    principal = _p(ctx)
    field, value = q.field, q.value
    if q.case_id is not None:
        if field is not None:
            raise ApiError(422, "invalid_request", "Searching inside a case is limited to the case's customer.")
        field, value = ("id" if q.table == "customers" else "customer_id"), str(_case_customer(request, principal, q.case_id))
    return s.RecordPage.model_validate(_call(
        svc.search, principal, source=q.source, table=q.table, field=field, value=value, sort=q.sort, descending=q.order == "desc",
        limit=q.limit, offset=q.offset, request=request,
    ))  # fmt: skip


@router.get("/records/{source}/{table}/{record_id}")
def record_detail(
    source: Annotated[str, Path(max_length=64)], table: Annotated[str, Path(max_length=64)], record_id: Rid, request: Request, ctx: Work,
    case_id: Annotated[int | None, Query(ge=1, le=s.MAX_ID)] = None, svc: RecordsService = Depends(_records),
) -> dict[str, Any]:  # fmt: skip
    """One masked record with explanations, active temporary grants and related evidence (accounts, transactions,
    fraud alerts, loans, support cases) of the same customer, each read through the policy. With ``case_id`` the record
    must belong to that case's customer (otherwise 404: evidence outside the ticket is not shown in its context)."""
    principal = _p(ctx)
    out = _call(svc.record, principal, source=source, table=table, record_id=record_id, request=request)
    if case_id is not None and out.get("customer_id") != _case_customer(request, principal, case_id):
        raise ApiError(404, "not_linked", "This record is not evidence of the selected case.")
    out.pop("assigned_to_me", None)
    if out.get("customer_id"):
        out["related"] = {t: svc._related(principal, t, int(out["customer_id"]), request) for t in RELATED if not (t == table)}
    return jsonable_encoder(out)


# ------------------------------------------------------------------ masking and temporary access (Task 05/06 services)


@router.get("/masking/{table}", response_model=a.MaskingOut)
def masking(table: Annotated[str, Path(max_length=64)], request: Request, ctx: Work) -> a.MaskingOut:
    svc: AnalystService = request.app.state.analyst
    return a.MaskingOut.model_validate(_call(svc.masking, _p(ctx), table))


def _access(request: Request) -> AccessRequestService:
    return request.app.state.access_requests


class FraudAccessIn(s.AccessRequestIn):
    fraud_case_id: s.Id | None = None
    purpose: str | None = None


@router.get("/access-requests/requestable", response_model=list[s.RequestableOut])
def requestable(ctx: Work, svc: AccessRequestService = Depends(_access)) -> list[s.RequestableOut]:
    return [s.RequestableOut.model_validate(r) for r in svc.requestable(_p(ctx))]


@router.get("/access-requests", response_model=s.AccessRequestPage)
def my_requests(q: Annotated[s.AccessListQuery, Query()], ctx: Work, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestPage:
    items, more = svc.list_for_requester(_p(ctx), status=q.status.value if q.status else None, limit=q.limit, offset=q.offset)
    return s.AccessRequestPage(items=[s.AccessRequestOut.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/access-requests/{request_id}", response_model=s.AccessRequestOut)
def my_request(request_id: Rid, ctx: Work, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    return s.AccessRequestOut.model_validate(_call(svc.get_for_requester, _p(ctx), request_id))


@router.post("/access-requests", response_model=s.AccessRequestOut, status_code=status.HTTP_201_CREATED)
def create_request(body: FraudAccessIn, request: Request, ctx: Work, _c: Csrf, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    """Temporary evidence access: the same dual-approval engine as Task 05 (two different administrators, never the
    requester, at most 30 minutes, expiry on the server clock, revocable). Optionally tied to an OWN fraud case."""
    if body.source != "nishjay_business":
        raise ApiError(404, "unknown_source", "No such data source.")
    if body.purpose and len(body.purpose.strip()) > 200:
        raise ApiError(422, "invalid_request", "The evidence purpose must be at most 200 characters.")
    reason = body.reason + (f" Evidence purpose: {body.purpose.strip()}" if body.purpose and body.purpose.strip() else "")
    return s.AccessRequestOut.model_validate(_call(
        svc.create, _p(ctx), resource=body.table, record_id=body.record_id, fields=body.fields, reason=reason[:500], minutes=body.minutes,
        ticket_id=None, request=request, fraud_case_id=body.fraud_case_id,
    ))  # fmt: skip


@router.post("/access-requests/{request_id}/revoke", response_model=s.AccessRequestOut)
def withdraw(request_id: Rid, request: Request, ctx: Work, _c: Csrf, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    return s.AccessRequestOut.model_validate(_call(svc.revoke, _p(ctx), request_id, as_approver=False, request=request))


# ------------------------------------------------------------------ AI assistant and activity


@router.get("/assistant/status", response_model=s.AssistantStatusOut)
def assistant_status(request: Request, _: Work) -> s.AssistantStatusOut:
    ai: AiGateway = request.app.state.ai_gateway
    return s.AssistantStatusOut.model_validate(ai.status())


@router.post("/assistant")
def assist(body: f.FraudAssistIn, request: Request, ctx: Work, _c: Csrf) -> dict[str, Any]:
    """The shared privacy gateway with server-built case context and retrieved, access-checked policy passages."""
    assistant: FraudAssistant = request.app.state.fraud_assistant
    out = _call(assistant.assist, _p(ctx), mode=body.mode, prompt=body.prompt, case_id=body.case_id, request=request)
    return jsonable_encoder(s.AssistOut.model_validate(out).model_dump() | {"sources": out["sources"], "case_id": out["case_id"]})


@router.get("/activity", response_model=s.ActivityPage)
def activity(q: Annotated[a.ActivityQuery, Query()], request: Request, ctx: Work) -> s.ActivityPage:
    svc: AnalystService = request.app.state.analyst
    items, nxt = svc.activity(_p(ctx), q=q.q, action=q.action, source=q.source, outcome=q.outcome, since=q.since, until=q.until,
                              limit=q.limit, before_id=q.before_id)  # fmt: skip
    return s.ActivityPage(items=[s.ActivityOut.model_validate(i) for i in items], next_before_id=nxt)
