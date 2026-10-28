"""FastAPI dependencies that enforce authentication, permissions and CSRF on the server.

Identity and role come ONLY from the validated session row (``AuthService.resolve``). Nothing the
client sends (headers, query parameters, body fields, browser storage) can change them.
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

from fastapi import Depends, Request

from app.auth.permissions import Permission
from app.auth.service import AuthService, SessionContext
from app.auth.tokens import tokens_equal
from app.core.errors import ApiError
from app.models.enums import AuditEventType, AuditOutcome

CSRF_HEADER = "X-CSRF-Token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


def current_session(request: Request, auth: AuthService = Depends(get_auth)) -> SessionContext:
    token = request.cookies.get(auth.settings.cookie_name)
    if not token:
        raise ApiError(401, "not_authenticated", "Please sign in to continue.")
    ctx = auth.resolve(token, request)
    request.state.session = ctx
    return ctx


def require_permission(permission: Permission) -> Callable[..., SessionContext]:
    def _dependency(
        request: Request, ctx: SessionContext = Depends(current_session), auth: AuthService = Depends(get_auth)
    ) -> SessionContext:
        if permission not in ctx.permissions:
            auth.audit.record(
                AuditEventType.ACCESS_DENIED, AuditOutcome.DENIED, request=request,
                actor_user_id=ctx.user_id, actor_role=ctx.role, permission=permission.value, reason="missing_permission",
            )  # fmt: skip
            raise ApiError(403, "forbidden", "You do not have permission to perform this action.")
        return ctx

    _dependency.__name__ = f"require_{permission.name.lower()}"
    _dependency.required_permission = permission  # type: ignore[attr-defined]  (used by the route inventory test)
    return _dependency


def origin_is_trusted(request: Request, trusted: list[str]) -> bool:
    """Same-origin or explicitly configured origin. A missing Origin header (non-browser client) is allowed:
    browsers always send Origin on cross-site POSTs, which is what CSRF relies on."""
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if origin == "null":
        return False
    own = f"{request.url.scheme}://{request.headers.get('host', '')}"
    parts = urlsplit(origin)
    normalized = f"{parts.scheme}://{parts.netloc}"
    return normalized == own or normalized in trusted


def enforce_trusted_origin(request: Request, auth: AuthService, ctx: SessionContext | None = None) -> None:
    if request.method in UNSAFE_METHODS and not origin_is_trusted(request, auth.settings.cors_origins):
        auth.audit.record(
            AuditEventType.ORIGIN_REJECTED, AuditOutcome.DENIED, request=request,
            actor_user_id=ctx.user_id if ctx else None, actor_role=ctx.role if ctx else None, reason="untrusted_origin",
        )  # fmt: skip
        raise ApiError(403, "origin_rejected", "Request origin is not allowed.")


def require_csrf(
    request: Request, ctx: SessionContext = Depends(current_session), auth: AuthService = Depends(get_auth)
) -> SessionContext:
    """For state-changing requests made with the session cookie: trusted Origin AND matching CSRF token."""
    enforce_trusted_origin(request, auth, ctx)
    if request.method in UNSAFE_METHODS and not tokens_equal(request.headers.get(CSRF_HEADER), ctx.csrf_token):
        auth.audit.record(
            AuditEventType.CSRF_REJECTED, AuditOutcome.DENIED, request=request,
            actor_user_id=ctx.user_id, actor_role=ctx.role,
            reason="missing_token" if not request.headers.get(CSRF_HEADER) else "token_mismatch",
        )  # fmt: skip
        raise ApiError(403, "csrf_failed", "Security check failed. Reload the page and try again.")
    return ctx
