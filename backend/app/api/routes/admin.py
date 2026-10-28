"""/api/v1/admin: security administration (Administrator role only). Not a dashboard."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from app.auth.dependencies import get_auth, require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import AuthService, SessionContext
from app.core.errors import ApiError
from app.models.enums import AuditEventType, AuditOutcome, SessionRevokeReason
from app.models.identity import User
from app.models.security import AuditEvent
from app.schemas.auth import AuditEventOut, RevokeSessionsOut
from sqlalchemy import select

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


@router.get("/audit-events", response_model=list[AuditEventOut])
def list_audit_events(
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = Query(None, ge=1),
    event_type: AuditEventType | None = None,
    _: SessionContext = Depends(require_permission(Permission.AUDIT_READ)),
    auth: AuthService = Depends(get_auth),
) -> list[AuditEventOut]:
    """Newest first. Read-only."""
    q = select(AuditEvent.__table__).order_by(AuditEvent.id.desc()).limit(limit)
    if before_id is not None:
        q = q.where(AuditEvent.id < before_id)
    if event_type is not None:
        q = q.where(AuditEvent.event_type == event_type.value)
    with auth.engine.connect() as conn:
        return [AuditEventOut(**row._mapping) for row in conn.execute(q)]


@router.post("/users/{user_id}/revoke-sessions", response_model=RevokeSessionsOut)
def revoke_user_sessions(
    user_id: int,
    request: Request,
    ctx: SessionContext = Depends(require_permission(Permission.SESSIONS_REVOKE)),
    _csrf: SessionContext = Depends(require_csrf),
    auth: AuthService = Depends(get_auth),
) -> RevokeSessionsOut:
    """Invalidate every active session of a user (e.g. a lost device). State-changing: CSRF required."""
    with auth.engine.connect() as conn:
        if conn.execute(select(User.id).where(User.id == user_id)).first() is None:
            raise ApiError(404, "not_found", "User not found.")
    revoked = auth.revoke_all_for_user(user_id, SessionRevokeReason.ADMIN_REVOKED)
    auth.audit.record(
        AuditEventType.SESSION_REVOKED, AuditOutcome.SUCCESS, request=request,
        actor_user_id=ctx.user_id, actor_role=ctx.role, target_user_id=user_id, reason=f"admin_revoked:{revoked}",
    )  # fmt: skip
    return RevokeSessionsOut(user_id=user_id, revoked=revoked)
