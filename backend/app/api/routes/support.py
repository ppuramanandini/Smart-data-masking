"""/api/v1/support: the Customer Support Agent workspace (Task 05).

Every route needs a session whose database role holds ``support:work``; state-changing routes also need the
CSRF token and a trusted Origin. Identity comes only from the session (``Principal.from_session``). Customer
data is returned only through the privacy engine (masked, audited); see ``app.services.support`` and
``app.services.records``. 422 bodies never echo submitted values (prompts and notes can hold personal data).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status

from app.api.deps import admin_api_error
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.models.enums import NotificationCategory, NotificationLink, SupportTaskStatus
from app.privacy import Principal
from app.schemas import support as s
from app.services.access_requests import AccessRequestService
from app.services.ai_gateway import AiGateway
from app.services.blind_check import BlindCheckService
from app.services.notifications import NotificationService
from app.services.protected_data import DataAccessError
from app.services.records import RecordsService
from app.services.support import SupportService
from app.services.workspace_errors import AdminError

PREFIX = "/api/v1/support"
router = APIRouter(prefix=PREFIX, tags=["support workspace"])
WORK = Permission.SUPPORT_WORK
TaskId = Annotated[int, Path(ge=1, le=s.MAX_ID)]
ReqId = Annotated[int, Path(ge=1, le=s.MAX_ID)]
Agent = Annotated[SessionContext, Depends(require_permission(WORK))]
Csrf = Annotated[SessionContext, Depends(require_csrf)]


def _support(request: Request) -> SupportService:
    return request.app.state.support


def _records(request: Request) -> RecordsService:
    return request.app.state.records


def _access(request: Request) -> AccessRequestService:
    return request.app.state.access_requests


def _blind(request: Request) -> BlindCheckService:
    return request.app.state.blind_checks


def _ai(request: Request) -> AiGateway:
    return request.app.state.ai_gateway


def _notes(request: Request) -> NotificationService:
    return request.app.state.notifications


def _err(exc: AdminError) -> ApiError:
    return admin_api_error(exc)


def _denied(exc: DataAccessError, ctx: SessionContext, resource: str, notifications: NotificationService) -> ApiError:
    """A policy denial: tell the agent once (de-duplicated for 10 minutes) and answer with the safe error."""
    if exc.status_code == 403:
        message = f"Access to {resource} was denied by policy ({exc.reason})."
        try:
            with notifications.engine.begin() as conn:
                if not notifications.recently_notified(conn, ctx.user_id, NotificationCategory.DENIED, message, 10):
                    notifications.notify(conn, ctx.user_id, NotificationCategory.DENIED, message, NotificationLink.NONE)
        except Exception:  # noqa: BLE001 - the denial itself is already audited; a notification is best effort
            pass
    return ApiError(exc.status_code, exc.code, exc.detail)


# ------------------------------------------------------------------ overview, tasks, notes


@router.get("/overview", response_model=s.OverviewOut)
def overview(request: Request, ctx: Agent, svc: SupportService = Depends(_support)) -> s.OverviewOut:
    """Counts from the agent's own persisted tasks and requests, today's work queue and recent notifications."""
    return s.OverviewOut.model_validate(svc.overview(Principal.from_session(ctx), request))


@router.get("/tasks", response_model=s.TaskPage)
def list_tasks(request: Request, q: Annotated[s.TaskQuery, Query()], ctx: Agent, svc: SupportService = Depends(_support)) -> s.TaskPage:
    """Only tasks assigned to the caller. ``filter=all`` = open tasks; ``completed`` = completed ones."""
    try:
        items, more = svc.list_tasks(
            Principal.from_session(ctx), day=q.day, q=q.q, filter_=q.filter, sort=q.sort, limit=q.limit, offset=q.offset, request=request
        )
    except AdminError as exc:
        raise _err(exc) from None
    return s.TaskPage(items=[s.TaskOut.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/tasks/{task_id}", response_model=s.TaskDetailOut)
def task_detail(task_id: TaskId, request: Request, ctx: Agent, svc: SupportService = Depends(_support)) -> s.TaskDetailOut:
    try:
        return s.TaskDetailOut.model_validate(svc.task_detail(Principal.from_session(ctx), task_id, request))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/tasks/{task_id}/notes", response_model=s.NoteCreated, status_code=status.HTTP_201_CREATED)
def add_note(task_id: TaskId, body: s.NoteIn, request: Request, ctx: Agent, _c: Csrf, svc: SupportService = Depends(_support)) -> s.NoteCreated:
    """Store a note (``crm_notes``) for the task's customer. Never changes the task's status."""
    try:
        return s.NoteCreated.model_validate(svc.add_note(Principal.from_session(ctx), task_id, body.text, request))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/tasks/{task_id}/status", status_code=status.HTTP_204_NO_CONTENT)
def set_status(task_id: TaskId, body: s.StatusIn, request: Request, ctx: Agent, _c: Csrf, svc: SupportService = Depends(_support)) -> None:
    try:
        svc.set_status(Principal.from_session(ctx), task_id, SupportTaskStatus(body.status), request)
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/tasks/{task_id}/complete", status_code=status.HTTP_204_NO_CONTENT)
def complete(task_id: TaskId, request: Request, ctx: Agent, _c: Csrf, svc: SupportService = Depends(_support)) -> None:
    """Explicit completion: leaves the active queue, shows under Completed, history and notes kept."""
    try:
        svc.set_status(Principal.from_session(ctx), task_id, SupportTaskStatus.COMPLETED, request)
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/tasks/{task_id}/follow-up", response_model=s.FollowUpOut, status_code=status.HTTP_201_CREATED)
def follow_up(task_id: TaskId, body: s.FollowUpIn, request: Request, ctx: Agent, _c: Csrf, svc: SupportService = Depends(_support)) -> s.FollowUpOut:
    try:
        return s.FollowUpOut.model_validate(svc.schedule_follow_up(
            Principal.from_session(ctx), task_id, due_at=body.due_at, title=body.title, priority=body.priority, request=request
        ))  # fmt: skip
    except AdminError as exc:
        raise _err(exc) from None


@router.get("/activity", response_model=s.ActivityPage)
def activity(q: Annotated[s.ActivityQuery, Query()], ctx: Agent, svc: SupportService = Depends(_support)) -> s.ActivityPage:
    """The caller's own audit events (backend-recorded), newest first. Identifiers and reason codes only."""
    items, nxt = svc.activity(Principal.from_session(ctx), q=q.q, outcome=q.outcome, limit=q.limit, before_id=q.before_id)
    return s.ActivityPage(items=[s.ActivityOut.model_validate(i) for i in items], next_before_id=nxt)


# ------------------------------------------------------------------ records and masking


@router.get("/sources", response_model=list[s.SourceOut])
def sources(ctx: Agent, svc: RecordsService = Depends(_records)) -> list[s.SourceOut]:
    """Data sources, tables and columns the caller's role may query, each column with its effective policy."""
    return [s.SourceOut.model_validate(x) for x in svc.sources(Principal.from_session(ctx))]


@router.get("/records", response_model=s.RecordPage)
def search_records(
    request: Request, q: Annotated[s.RecordQuery, Query()], ctx: Agent, svc: RecordsService = Depends(_records),
    notes: NotificationService = Depends(_notes),
) -> s.RecordPage:  # fmt: skip
    """Masked rows. Searching or sorting needs the field to be visible unmasked to you (otherwise 403)."""
    try:
        page = svc.search(
            Principal.from_session(ctx), source=q.source, table=q.table, field=q.field, value=q.value, sort=q.sort,
            descending=q.order == "desc", limit=q.limit, offset=q.offset, request=request,
        )  # fmt: skip
    except AdminError as exc:
        raise _err(exc) from None
    except DataAccessError as exc:
        raise _denied(exc, ctx, q.table, notes) from None
    return s.RecordPage.model_validate(page)


@router.get("/records/{source}/{table}/{record_id}", response_model=s.RecordDetailOut)
def record_detail(
    source: Annotated[str, Path(max_length=64)], table: Annotated[str, Path(max_length=64)], record_id: TaskId,
    request: Request, ctx: Agent, svc: RecordsService = Depends(_records), notes: NotificationService = Depends(_notes),
) -> s.RecordDetailOut:  # fmt: skip
    """One masked record with field explanations, related cases/notes, and values of an ACTIVE temporary grant."""
    try:
        return s.RecordDetailOut.model_validate(
            svc.record(Principal.from_session(ctx), source=source, table=table, record_id=record_id, request=request)
        )
    except AdminError as exc:
        raise _err(exc) from None
    except DataAccessError as exc:
        raise _denied(exc, ctx, table, notes) from None


@router.get("/masking/{table}", response_model=s.MaskingOut)
def masking(table: Annotated[str, Path(max_length=64)], ctx: Agent, svc: RecordsService = Depends(_records)) -> s.MaskingOut:
    """Effective masking for the caller's role (read-only; policies are edited by administrators only)."""
    principal = Principal.from_session(ctx)
    try:
        svc._check_table(principal, "nishjay_business", table)  # noqa: SLF001
    except AdminError as exc:
        raise _err(exc) from None
    return s.MaskingOut(table=table, fields=[s.FieldExplanation.model_validate(f) for f in svc.explain(principal, table)])


# ------------------------------------------------------------------ blind checks


@router.get("/blind-checks/rules", response_model=list[s.BlindRuleOut])
def blind_rules(ctx: Agent, svc: BlindCheckService = Depends(_blind)) -> list[s.BlindRuleOut]:
    return [s.BlindRuleOut.model_validate(r) for r in svc.rules(Principal.from_session(ctx))]


@router.post("/blind-checks", response_model=s.BlindCheckOut)
def run_blind_check(body: s.BlindCheckIn, request: Request, ctx: Agent, _c: Csrf, svc: BlindCheckService = Depends(_blind)) -> s.BlindCheckOut:
    """Evaluate an approved rule on the server; only TRUE / FALSE (or not evaluable) is returned."""
    try:
        return s.BlindCheckOut.model_validate(svc.run(Principal.from_session(ctx), body.rule_id, body.customer_id, body.value, request))
    except AdminError as exc:
        raise _err(exc) from None


# ------------------------------------------------------------------ temporary access


@router.get("/access-requests/requestable", response_model=list[s.RequestableOut])
def requestable(ctx: Agent, svc: AccessRequestService = Depends(_access)) -> list[s.RequestableOut]:
    return [s.RequestableOut.model_validate(r) for r in svc.requestable(Principal.from_session(ctx))]


@router.get("/access-requests", response_model=s.AccessRequestPage)
def my_requests(q: Annotated[s.AccessListQuery, Query()], ctx: Agent, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestPage:
    items, more = svc.list_for_requester(
        Principal.from_session(ctx), status=q.status.value if q.status else None, limit=q.limit, offset=q.offset
    )
    return s.AccessRequestPage(items=[s.AccessRequestOut.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/access-requests/{request_id}", response_model=s.AccessRequestOut)
def my_request(request_id: ReqId, ctx: Agent, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    try:
        return s.AccessRequestOut.model_validate(svc.get_for_requester(Principal.from_session(ctx), request_id))
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/access-requests", response_model=s.AccessRequestOut, status_code=status.HTTP_201_CREATED)
def create_request(
    body: s.AccessRequestIn, request: Request, ctx: Agent, _c: Csrf, svc: AccessRequestService = Depends(_access)
) -> s.AccessRequestOut:
    """Ask for specific fields of one record, at most 30 minutes. Nothing is granted until two different
    approvers (not you) approve."""
    if body.source != "nishjay_business":
        raise ApiError(404, "unknown_source", "No such data source.")
    try:
        return s.AccessRequestOut.model_validate(svc.create(
            Principal.from_session(ctx), resource=body.table, record_id=body.record_id, fields=body.fields, reason=body.reason,
            minutes=body.minutes, ticket_id=body.ticket_id, request=request,
        ))  # fmt: skip
    except AdminError as exc:
        raise _err(exc) from None


@router.post("/access-requests/{request_id}/revoke", response_model=s.AccessRequestOut)
def withdraw_request(request_id: ReqId, request: Request, ctx: Agent, _c: Csrf, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    """The requester may withdraw a pending request or end an active grant early."""
    try:
        return s.AccessRequestOut.model_validate(svc.revoke(Principal.from_session(ctx), request_id, as_approver=False, request=request))
    except AdminError as exc:
        raise _err(exc) from None


# ------------------------------------------------------------------ AI assistant


@router.get("/assistant/status", response_model=s.AssistantStatusOut)
def assistant_status(_: Agent, ai: AiGateway = Depends(_ai)) -> s.AssistantStatusOut:
    return s.AssistantStatusOut.model_validate(ai.status())


@router.post("/assistant", response_model=s.AssistOut)
def assist(body: s.AssistIn, request: Request, ctx: Agent, _c: Csrf, ai: AiGateway = Depends(_ai)) -> s.AssistOut:
    """Run the privacy gateway: detect -> tokenise -> (model) -> validate -> restore. Fails closed."""
    principal = Principal.from_session(ctx)
    try:
        context = _task_context(request.app.state.support, principal, body.task_id, request) if body.task_id else None
        if body.mode == "summarize" and not context:
            raise ApiError(422, "invalid_request", "Summarize needs one of your tasks (task_id).")
        return s.AssistOut.model_validate(ai.run(
            principal, mode=body.mode, prompt=body.prompt, table=body.table, record_id=body.record_id, request=request,
            server_context=context,
        ))  # fmt: skip
    except AdminError as exc:
        raise _err(exc) from None


def _task_context(svc: SupportService, principal: Principal, task_id: int, request: Request) -> str:
    """Task 07: the agent's own task (404 for anyone else's), with its case and notes as the policy shows them."""
    t = svc.task_detail(principal, task_id, request)
    lines = [f"Support task T-{t['id']} ({t['task_type']}, {t['status']}, {t['priority']} priority): {t['title']}"]
    if t.get("ticket"):
        lines.append("Related case: " + ", ".join(f"{k}: {v}" for k, v in t["ticket"].items() if k in ("ticket_ref", "subject", "status", "priority", "description")))
    notes = [n for n in t["notes"] if n.get("text")]
    lines += [f"Note ({n['created_at']:%Y-%m-%d}): {n['text']}" for n in notes[:30]]
    if len(notes) < len(t["notes"]):
        lines.append(f"{len(t['notes']) - len(notes)} note(s) are not visible to your role and were not included.")
    return "Interactions (already masked by policy on the server):\n" + "\n".join(lines)
