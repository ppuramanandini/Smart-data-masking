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
from app.api.routes import health
from app.core.config import Settings, get_settings
from app.db.session import Database

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Authorization", "Content-Type", "X-Requested-With"]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    database = Database(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        database.dispose()

    is_prod = settings.app_env == "production"
    app = FastAPI(
        title="NISHJAY API",
        version=__version__,
        summary="Backend foundation (Task 01B). No authentication, masking or business endpoints yet.",
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.database = database

    # Narrow CORS: only the explicitly configured origins (default: the local Vite dev server).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=CORS_METHODS,
        allow_headers=CORS_HEADERS,
        max_age=600,
    )

    app.include_router(health.router)
    return app
