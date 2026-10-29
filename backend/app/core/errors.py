"""API error type with a stable JSON shape: ``{"detail": <human message>, "code": <machine code>}``."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app.db.session import DatabaseNotConfiguredError

log = logging.getLogger("nishjay.api")


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        detail: str,
        *,
        headers: dict[str, str] | None = None,
        clear_session_cookie: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.headers = headers or {}
        self.clear_session_cookie = clear_session_cookie
        self.extra = extra or {}  # additional safe JSON members (Task 04: ``errors``, ``ref_id``)


def install_error_handlers(app: FastAPI, *, safe_validation_paths: tuple[str, ...] = ()) -> None:
    @app.exception_handler(RequestValidationError)
    async def _invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        """Business-data paths (Task 03): ``{detail, code, errors}`` with locations and messages only, never
        the submitted values. Other paths keep FastAPI's default 422 body unchanged."""
        if not request.url.path.startswith(safe_validation_paths) or not safe_validation_paths:
            return await request_validation_exception_handler(request, exc)
        errors = [{"loc": [str(p)[:64] for p in e.get("loc", ())], "msg": str(e.get("msg", ""))[:200]} for e in exc.errors()[:20]]
        return JSONResponse(
            {"detail": "Invalid request parameters.", "code": "invalid_request", "errors": errors},
            status_code=422, headers={"Cache-Control": "no-store"},
        )  # fmt: skip

    @app.exception_handler(DatabaseNotConfiguredError)
    async def _no_db(_: Request, __: DatabaseNotConfiguredError) -> JSONResponse:
        return JSONResponse(
            {"detail": "The service is not available right now.", "code": "service_unavailable"}, status_code=503
        )

    @app.exception_handler(OperationalError)
    async def _db_down(_: Request, exc: OperationalError) -> JSONResponse:
        # Driver messages can contain user/host details: log only the error class.
        log.warning("Database operational error (%s)", type(exc.orig or exc).__name__)
        return JSONResponse(
            {"detail": "The service is not available right now.", "code": "service_unavailable"}, status_code=503
        )

    @app.exception_handler(ApiError)
    async def _handle(request: Request, exc: ApiError) -> JSONResponse:
        body = exc.extra | {"detail": exc.detail, "code": exc.code}
        response = JSONResponse(body, status_code=exc.status_code, headers=exc.headers)
        if exc.clear_session_cookie:
            settings = request.app.state.settings
            response.delete_cookie(
                settings.cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="strict"
            )
        response.headers["Cache-Control"] = "no-store"
        return response
