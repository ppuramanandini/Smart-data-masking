"""/api/v1/notifications: the signed-in user's own persisted notifications (Task 05). Any approved role.

A user only ever sees and changes their own rows; someone else's notification id looks like a missing one.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import admin_api_error
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.schemas.support import MAX_ID, Id, NotificationPage
from app.services.notifications import NotificationService
from app.services.workspace_errors import AdminError

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])
Me = Annotated[SessionContext, Depends(require_permission(Permission.SESSION_READ))]


class NotificationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unread_only: bool = False
    limit: int = Field(20, ge=1, le=100)
    before_id: Id | None = None


class ReadAllOut(BaseModel):
    marked: int


def _svc(request: Request) -> NotificationService:
    return request.app.state.notifications


@router.get("", response_model=NotificationPage)
def list_notifications(q: Annotated[NotificationQuery, Query()], ctx: Me, svc: NotificationService = Depends(_svc)) -> NotificationPage:
    return NotificationPage.model_validate(svc.list(ctx.user_id, unread_only=q.unread_only, limit=q.limit, before_id=q.before_id))


@router.post("/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
def mark_read(
    notification_id: Annotated[int, Path(ge=1, le=MAX_ID)], ctx: Me,
    _c: SessionContext = Depends(require_csrf), svc: NotificationService = Depends(_svc),
) -> None:  # fmt: skip
    try:
        svc.mark_read(ctx.user_id, notification_id)
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.post("/read-all", response_model=ReadAllOut)
def mark_all_read(ctx: Me, _c: SessionContext = Depends(require_csrf), svc: NotificationService = Depends(_svc)) -> ReadAllOut:
    return ReadAllOut(marked=svc.mark_all_read(ctx.user_id))
