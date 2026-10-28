"""/api/v1/auth: login, logout, current session."""

from __future__ import annotations

from datetime import UTC

from fastapi import APIRouter, Depends, Request, Response, status

from app.auth.dependencies import CSRF_HEADER, enforce_trusted_origin, get_auth, require_permission
from app.auth.permissions import Permission
from app.auth.service import AuthService, SessionContext
from app.auth.tokens import tokens_equal
from app.core.errors import ApiError
from app.models.enums import AuditEventType, AuditOutcome, SessionRevokeReason
from app.schemas.auth import LoginRequest, SessionOut, UserOut

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def session_out(ctx: SessionContext) -> SessionOut:
    return SessionOut(
        user=UserOut(id=ctx.user_id, email=ctx.email, full_name=ctx.full_name, role=ctx.role, role_label=ctx.role_label),
        permissions=sorted(p.value for p in ctx.permissions),
        csrf_token=ctx.csrf_token,
        idle_expires_at=ctx.idle_expires_at.replace(tzinfo=UTC),
        absolute_expires_at=ctx.absolute_expires_at.replace(tzinfo=UTC),
    )


def _set_cookie(response: Response, auth: AuthService, token: str) -> None:
    s = auth.settings
    # No Max-Age/Expires: a browser-session cookie. The server enforces idle and absolute expiry.
    response.set_cookie(s.cookie_name, token, httponly=True, secure=s.cookie_secure, samesite="strict", path="/")


def _clear_cookie(response: Response, auth: AuthService) -> None:
    s = auth.settings
    response.delete_cookie(s.cookie_name, path="/", secure=s.cookie_secure, httponly=True, samesite="strict")


@router.post(
    "/login",
    response_model=SessionOut,
    responses={401: {"description": "Invalid email or password (generic)"}, 429: {"description": "Rate limited"}},
)
def login(body: LoginRequest, request: Request, response: Response, auth: AuthService = Depends(get_auth)) -> SessionOut:
    enforce_trusted_origin(request, auth)  # blocks login CSRF from other sites
    issued = auth.login(body.email, body.password, request)
    # Session fixation defence: any session presented with this request is ended; a fresh one is issued.
    old = request.cookies.get(auth.settings.cookie_name)
    if old:
        auth.revoke_presented_token(old, SessionRevokeReason.ROTATED)
    _set_cookie(response, auth, issued.token)
    return session_out(issued.context)


@router.get("/session", response_model=SessionOut)
def get_session(ctx: SessionContext = Depends(require_permission(Permission.SESSION_READ))) -> SessionOut:
    return session_out(ctx)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(request: Request, response: Response, auth: AuthService = Depends(get_auth)) -> Response:
    """Ends the current session. With a valid session the CSRF token and a trusted Origin are required.
    Without a valid session there is nothing to protect: the cookie is simply cleared."""
    token = request.cookies.get(auth.settings.cookie_name)
    ctx: SessionContext | None = None
    if token:
        try:
            ctx = auth.resolve(token, request)
        except ApiError:
            ctx = None
    if ctx is not None:
        enforce_trusted_origin(request, auth, ctx)
        if not tokens_equal(request.headers.get(CSRF_HEADER), ctx.csrf_token):
            auth.audit.record(
                AuditEventType.CSRF_REJECTED, AuditOutcome.DENIED, request=request,
                actor_user_id=ctx.user_id, actor_role=ctx.role, reason="logout_without_token",
            )  # fmt: skip
            raise ApiError(403, "csrf_failed", "Security check failed. Reload the page and try again.")
        auth.revoke_session(ctx.session_id, SessionRevokeReason.LOGOUT)
        auth.audit.record(
            AuditEventType.LOGOUT, AuditOutcome.SUCCESS, request=request, actor_user_id=ctx.user_id, actor_role=ctx.role
        )
    response.status_code = status.HTTP_204_NO_CONTENT
    _clear_cookie(response, auth)
    return response
