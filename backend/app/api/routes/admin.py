"""/api/v1/admin: security administration (Administrator role only): audit log and staff accounts.

Datasets, policies and monitoring live in ``admin_datasets``, ``admin_policies`` and ``admin_monitoring``
under the same prefix. Every route needs a session holding an administrator-only permission; every
state-changing route also needs the CSRF token and a trusted Origin (``require_csrf``).
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status
from sqlalchemy import select

from app.api.deps import admin_api_error, get_monitoring, get_user_admin
from app.auth.dependencies import get_auth, require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import AuthService, SessionContext
from app.core.errors import ApiError
from app.models.enums import AuditEventType, AuditOutcome, SessionRevokeReason
from app.models.identity import User
from app.privacy import Principal
from app.schemas.admin import MAX_ID, AuditQuery, UserAdminOut, UserCreate, UserPage, UserQuery, UserUpdate
from app.schemas.auth import AuditEventOut, RevokeSessionsOut
from app.services.admin_errors import AdminError
from app.services.monitoring import MonitoringService
from app.services.user_admin import UserAdminService

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
UserId = Annotated[int, Path(ge=1, le=MAX_ID)]
ERRORS = {
    401: {"description": "Not signed in"},
    403: {"description": "Not an administrator, or CSRF / Origin check failed"},
    404: {"description": "No such user"},
    409: {"description": "Conflict (email taken, own account, last administrator)"},
    422: {"description": "Invalid input (locations and codes only; values are never echoed)"},
    503: {"description": "Database unavailable; nothing was changed"},
}


@router.get("/audit-events", response_model=list[AuditEventOut])
def list_audit_events(
    q: Annotated[AuditQuery, Query()],
    _: SessionContext = Depends(require_permission(Permission.AUDIT_READ)),
    monitoring: MonitoringService = Depends(get_monitoring),
) -> list[AuditEventOut]:
    """Newest first, read-only. Keyset pagination: pass the last ``id`` you received as ``before_id``.
    Filters (all optional, combined with AND): ``event_type``, ``outcome``, ``actor_user_id``,
    ``target_user_id``, ``user_id`` (actor OR target), ``actor_role``, ``resource``, ``record_id``,
    ``since`` (inclusive) / ``until`` (exclusive)."""
    filters = {k: getattr(v, "value", v) for k, v in q.model_dump(exclude={"limit", "before_id"}).items()}
    return [AuditEventOut(**row) for row in monitoring.audit_events(filters, limit=q.limit, before_id=q.before_id)]


# ======================================================================== users


@router.get("/users", response_model=UserPage, responses=ERRORS)
def list_users(
    q: Annotated[UserQuery, Query()],
    _: SessionContext = Depends(require_permission(Permission.USERS_MANAGE)),
    users: UserAdminService = Depends(get_user_admin),
) -> UserPage:
    """Staff accounts, by id. ``q`` searches email and full name (substring, case-insensitive)."""
    items, more = users.list(q=q.q, role=q.role.value if q.role else None, is_active=q.is_active, limit=q.limit, offset=q.offset)
    return UserPage(items=[UserAdminOut(**u) for u in items], limit=q.limit, offset=q.offset, has_more=more)


@router.post("/users", response_model=UserAdminOut, status_code=status.HTTP_201_CREATED, responses=ERRORS)
def create_user(
    body: UserCreate,
    request: Request,
    ctx: SessionContext = Depends(require_permission(Permission.USERS_MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    users: UserAdminService = Depends(get_user_admin),
) -> UserAdminOut:
    """Create a staff account with one of the five roles. ``password`` is optional: without it the account
    cannot sign in until a password is set (``python -m app.cli set-password``)."""
    try:
        created = users.create(
            Principal.from_session(ctx), email=body.email, full_name=body.full_name, role=body.role,
            password=body.password, request=request,
        )  # fmt: skip
    except AdminError as exc:
        raise admin_api_error(exc) from None
    return UserAdminOut(**created)


@router.get("/users/{user_id}", response_model=UserAdminOut, responses=ERRORS)
def get_user(
    user_id: UserId,
    _: SessionContext = Depends(require_permission(Permission.USERS_MANAGE)),
    users: UserAdminService = Depends(get_user_admin),
) -> UserAdminOut:
    try:
        return UserAdminOut(**users.get(user_id))
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.patch("/users/{user_id}", response_model=UserAdminOut, responses=ERRORS)
def update_user(
    user_id: UserId,
    body: UserUpdate,
    request: Request,
    ctx: SessionContext = Depends(require_permission(Permission.USERS_MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    users: UserAdminService = Depends(get_user_admin),
) -> UserAdminOut:
    """Change ``role``, ``is_active`` or ``full_name``. A role change or deactivation signs the user out
    everywhere. You cannot change your own role or status, or remove the last active administrator."""
    try:
        return UserAdminOut(**users.update(Principal.from_session(ctx), user_id, body.model_dump(exclude_unset=True), request))
    except AdminError as exc:
        raise admin_api_error(exc) from None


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
