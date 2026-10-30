"""/api/v1/admin/fraud-cases: administrator oversight of fraud investigations (Task 08, ``fraud_cases:manage``).

The administrator creates investigation cases from fraud alerts (preview first, then ``confirm``), assigns them to
active fraud investigators (or back to the unassigned queue), changes priority, and reads every case, execution and
batch. The administrator never executes an investigation or decides a case.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.encoders import jsonable_encoder

from app.api.deps import admin_api_error
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.fraud.cases import CaseService
from app.privacy import Principal
from app.schemas import fraud as f
from app.schemas.support import MAX_ID
from app.services.workspace_errors import AdminError

router = APIRouter(prefix="/api/v1/admin/fraud-cases", tags=["admin fraud oversight"])
Manage = Annotated[SessionContext, Depends(require_permission(Permission.FRAUD_CASES_MANAGE))]
Csrf = Annotated[SessionContext, Depends(require_csrf)]
Rid = Annotated[int, Path(ge=1, le=MAX_ID)]


def _svc(request: Request) -> CaseService:
    request.app.state.fraud.ensure_worker()
    return request.app.state.fraud.cases


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.get("", response_model=f.CasePage)
def list_cases(request: Request, q: Annotated[f.CaseQuery, Query()], ctx: Manage, svc: CaseService = Depends(_svc)) -> f.CasePage:
    return f.CasePage.model_validate(jsonable_encoder(_call(svc.list, Principal.from_session(ctx), **q.model_dump(), request=request)))


@router.get("/investigators")
def investigators(_: Manage, svc: CaseService = Depends(_svc)) -> list[dict[str, Any]]:
    return svc.investigators()


@router.post("")
def create_cases(body: f.AdminCreateCasesIn, request: Request, ctx: Manage, _c: Csrf, svc: CaseService = Depends(_svc)) -> dict[str, Any]:
    """One case per open fraud alert without a case. ``confirm: false`` only previews how many would be created."""
    return _call(svc.create_from_alerts, Principal.from_session(ctx), alert_ids=body.alert_ids, assign=body.assign, confirm=body.confirm, request=request)


@router.patch("/{case_id}")
def update_case(case_id: Rid, body: f.AdminCaseUpdateIn, request: Request, ctx: Manage, _c: Csrf, svc: CaseService = Depends(_svc)) -> dict[str, Any]:
    assignee: Any = None if body.unassign else (body.assigned_to_user_id if body.assigned_to_user_id is not None else "keep")
    return jsonable_encoder(_call(svc.administer, Principal.from_session(ctx), case_id, assignee=assignee, priority=body.priority, request=request))
