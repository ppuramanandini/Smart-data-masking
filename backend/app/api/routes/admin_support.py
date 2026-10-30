"""/api/v1/admin: support assignments and temporary-access approvals (Task 05, administrators).

* ``support_tasks:manage``: assign work to an active Customer Support Agent (the agent is notified).
* ``access_requests:approve``: decide on temporary access requests. A grant needs two approvals from two
  different approvers, neither of them the requester; any rejection ends the request; approvers can revoke an
  active grant. See ``app.services.access_requests`` for the locking and expiry rules.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status

from app.api.deps import admin_api_error
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.privacy import Principal
from app.schemas import support as s
from app.services.access_requests import AccessRequestService
from app.services.support import SupportService
from app.services.workspace_errors import AdminError

router = APIRouter(prefix="/api/v1/admin", tags=["admin: support"])
Assigner = Annotated[SessionContext, Depends(require_permission(Permission.SUPPORT_TASKS_MANAGE))]
Approver = Annotated[SessionContext, Depends(require_permission(Permission.ACCESS_APPROVE))]
Csrf = Annotated[SessionContext, Depends(require_csrf)]
ReqId = Annotated[int, Path(ge=1, le=s.MAX_ID)]


def _support(request: Request) -> SupportService:
    return request.app.state.support


def _access(request: Request) -> AccessRequestService:
    return request.app.state.access_requests


@router.get("/support-tasks", response_model=s.AdminTaskPage)
def list_support_tasks(q: Annotated[s.AdminTaskQuery, Query()], _: Assigner, svc: SupportService = Depends(_support)) -> s.AdminTaskPage:
    items, more = svc.admin_list_tasks(
        assignee_user_id=q.assignee_user_id, status=q.status.value if q.status else None, limit=q.limit, offset=q.offset
    )
    return s.AdminTaskPage(items=[s.AdminTaskOut.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.post("/support-tasks", response_model=s.Created, status_code=status.HTTP_201_CREATED)
def assign_support_task(body: s.AssignTaskIn, request: Request, ctx: Assigner, _c: Csrf, svc: SupportService = Depends(_support)) -> s.Created:
    try:
        return s.Created.model_validate(svc.assign_task(
            Principal.from_session(ctx), assignee_user_id=body.assignee_user_id, customer_id=body.customer_id,
            task_type=body.task_type, priority=body.priority, title=body.title, due_at=body.due_at, ticket_id=body.ticket_id,
            request=request,
        ))  # fmt: skip
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.get("/access-approvals", response_model=s.AccessRequestPage)
def list_access_approvals(q: Annotated[s.AccessListQuery, Query()], _: Approver, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestPage:
    items, more = svc.list_for_approvers(status=q.status.value if q.status else None, limit=q.limit, offset=q.offset)
    return s.AccessRequestPage(items=[s.AccessRequestOut.model_validate(i) for i in items], limit=q.limit, offset=q.offset, has_more=more)


@router.post("/access-approvals/{request_id}/decision", response_model=s.AccessRequestOut)
def decide_access_request(
    request_id: ReqId, body: s.DecisionIn, request: Request, ctx: Approver, _c: Csrf, svc: AccessRequestService = Depends(_access)
) -> s.AccessRequestOut:
    """Approve or reject. Refused (and audited) for the requester, for an approver deciding twice, and for any
    request that is no longer pending."""
    try:
        return s.AccessRequestOut.model_validate(svc.decide(Principal.from_session(ctx), request_id, body.decision, body.comment, request))
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.post("/access-approvals/{request_id}/revoke", response_model=s.AccessRequestOut)
def revoke_access_request(request_id: ReqId, request: Request, ctx: Approver, _c: Csrf, svc: AccessRequestService = Depends(_access)) -> s.AccessRequestOut:
    try:
        return s.AccessRequestOut.model_validate(svc.revoke(Principal.from_session(ctx), request_id, as_approver=True, request=request))
    except AdminError as exc:
        raise admin_api_error(exc) from None
