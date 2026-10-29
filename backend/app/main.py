"""FastAPI application factory.

Run (from ``backend/``):  ``python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000 --reload``

A factory (rather than a module-level ``app``) means importing this module never reads ``.env`` or
touches the database, which keeps tests and tooling side-effect free.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.routes import admin, auth, data, health
from app.auth.audit import AuditWriter
from app.auth.service import AuthService
from app.core.clock import Clock
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.middleware import install_middleware
from app.db.session import Database
from app.privacy import PrivacyEngine, SqlPolicyRepository
from app.services.protected_data import ProtectedDataService

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Authorization", "Content-Type", "X-Requested-With", "X-CSRF-Token", "X-Request-ID"]


def create_app(settings: Settings | None = None, *, clock: Clock | None = None) -> FastAPI:
    settings = settings or get_settings()
    clock = clock or Clock()
    database = Database(settings)
    audit = AuditWriter(lambda: database.engine, clock)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        database.dispose()

    is_prod = settings.app_env == "production"
    app = FastAPI(
        title="NISHJAY API",
        version=__version__,
        summary=(
            "Authentication & authorization foundation (Task 01C), deterministic privacy engine (Task 02) and "
            "privacy-protected, read-only business-data endpoints (Task 03). No dashboard endpoints yet."
        ),
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.clock = clock
    app.state.auth = AuthService(settings, lambda: database.engine, clock, audit)
    # Task 02: rules from MySQL (privacy_policy_rules; empty = deny everything).
    app.state.privacy = PrivacyEngine(SqlPolicyRepository(lambda: database.engine), audit)
    # Task 03: the only path from the business tables to a response (scope + field policy + masking + audit).
    app.state.protected_data = ProtectedDataService(lambda: database.engine, app.state.privacy, audit)

    install_error_handlers(app, safe_validation_paths=data.DATA_PATHS)
    install_middleware(app)
    # Narrow CORS: only the explicitly configured origins (default: the local Vite dev server).
    # In local development the SPA normally calls the API through the Vite proxy (same origin), so CORS
    # is only needed for direct cross-origin calls.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        expose_headers=["X-Request-ID", "Retry-After"],
        max_age=600,
    )

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(data.router)
    return app
