"""API error type with a stable JSON shape: ``{"detail": <human message>, "code": <machine code>}``."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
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
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.code = code
        self.detail = detail
        self.headers = headers or {}
        self.clear_session_cookie = clear_session_cookie


def install_error_handlers(app: FastAPI) -> None:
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
        response = JSONResponse({"detail": exc.detail, "code": exc.code}, status_code=exc.status_code, headers=exc.headers)
        if exc.clear_session_cookie:
            settings = request.app.state.settings
            response.delete_cookie(
                settings.cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="strict"
            )
        response.headers["Cache-Control"] = "no-store"
        return response
