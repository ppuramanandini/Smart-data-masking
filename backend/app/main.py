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
from app.api.routes import (
    admin, admin_datasets, admin_fraud, admin_monitoring, admin_policies, admin_support, analyst, auth, data, fraud, health, knowledge,
    notifications, source_data, support,
)
from app.auth.audit import AuditWriter
from app.auth.service import AuthService
from app.core.clock import Clock
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.middleware import install_middleware
from app.db import relocation
from app.db.session import Database
from app.fraud import runtime as fraud_runtime
from app.fraud.assistant import FraudAssistant
from app.privacy import PrivacyEngine, SqlPolicyRepository
from app.services.datasets import DatasetService
from app.services.monitoring import MonitoringService
from app.services.policy_admin import PolicyAdminService
from app.services.access_requests import AccessRequestService
from app.services.ai_gateway import AiGateway, GroqClient
from app.services.analyst import AnalystService
from app.services.blind_check import BlindCheckService
from app.services.notifications import NotificationService
from app.services.protected_data import ProtectedDataService
from app.services.records import RecordsService
from app.services.source_data import SourceDataService
from app.services.support import SupportService
from app.services.user_admin import UserAdminService

ADMIN_PREFIX = "/api/v1/admin"

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Authorization", "Content-Type", "X-Requested-With", "X-CSRF-Token", "X-Request-ID"]


def create_app(settings: Settings | None = None, *, clock: Clock | None = None) -> FastAPI:
    settings = settings or get_settings()
    relocation.apply(settings)  # Task 09: application tables relocated by an operator import (configuration only)
    clock = clock or Clock()
    database = Database(settings)
    audit = AuditWriter(lambda: database.engine, clock)

    @asynccontextmanager
    async def lifespan(app_: FastAPI) -> AsyncIterator[None]:
        yield
        # Task 08: stop the in-process investigation worker if it was started (state is in MySQL; nothing is lost).
        app_.state.fraud.shutdown()
        database.dispose()

    is_prod = settings.app_env == "production"
    app = FastAPI(
        title="NISHJAY API",
        version=__version__,
        summary=(
            "Authentication & authorization foundation (Task 01C), deterministic privacy engine (Task 02), "
            "privacy-protected, read-only business-data endpoints (Task 03) and the Admin backend: dataset "
            "registry and CSV import, PII scan summaries, policy and user administration, monitoring (Task 04), and the "
            "Customer Support workspace with dual-approval temporary access and a privacy-preserving AI gateway (Task 05), and the "
            "Data Analyst workspace with validated read-only SQL, masked results, charts and exports (Task 06), and the "
            "Fraud Investigator workspace with persisted investigation runs, live events, batches and a Knowledge Base (Task 08)."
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
    # Task 04: Admin data management. Policy writes go to the same table the engine reads on every request.
    app.state.datasets = DatasetService(lambda: database.engine, audit, clock, settings)
    app.state.policy_admin = PolicyAdminService(lambda: database.engine, audit, clock)
    app.state.user_admin = UserAdminService(lambda: database.engine, audit, clock, app.state.auth.passwords)
    # Task 05: Customer Support workspace. Same engine, policy store and audit writer as everything else.
    app.state.notifications = NotificationService(lambda: database.engine, clock)
    app.state.support = SupportService(
        lambda: database.engine, audit, clock, app.state.protected_data, app.state.privacy, app.state.notifications
    )
    app.state.access_requests = AccessRequestService(lambda: database.engine, audit, clock, app.state.notifications)
    app.state.records = RecordsService(
        lambda: database.engine, audit, app.state.privacy, SqlPolicyRepository(lambda: database.engine),
        app.state.protected_data, app.state.access_requests,
    )  # fmt: skip
    app.state.blind_checks = BlindCheckService(lambda: database.engine, audit, clock, app.state.notifications)
    app.state.ai_gateway = AiGateway(
        lambda: database.engine, audit, clock, app.state.protected_data,
        GroqClient(settings) if settings.groq_api_key is not None else None,
    )  # fmt: skip
    # Task 06: Data Analyst workspace. Same engine, policy store, records, notifications and AI gateway.
    app.state.analyst = AnalystService(
        lambda: database.engine, audit, clock, settings, app.state.privacy, app.state.records, app.state.notifications,
        app.state.ai_gateway,
    )  # fmt: skip
    # Task 08: Fraud Investigator workspace (cases, executions, batches, knowledge base, worker) on the same services.
    app.state.fraud = fraud_runtime.build(
        lambda: database.engine, audit, clock, settings, app.state.privacy, app.state.protected_data, app.state.notifications
    )
    # Task 09: the nine imported source-dataset tables, read through the same privacy engine and audit.
    app.state.source_data = SourceDataService(lambda: database.engine, app.state.privacy, audit, app.state.records)
    app.state.fraud_assistant = FraudAssistant(app.state.ai_gateway, app.state.fraud.cases, app.state.fraud.knowledge)
    app.state.monitoring = MonitoringService(
        lambda: database.engine, database, clock, app.state.policy_admin, app.state.user_admin
    )

    # Admin request bodies can hold passwords: their 422 responses never echo submitted values either.
    # Support requests carry notes and AI prompts: their 422 responses never echo submitted values either.
    install_error_handlers(app, safe_validation_paths=(*data.DATA_PATHS, ADMIN_PREFIX, support.PREFIX, "/api/v1/notifications", analyst.PREFIX,
                                                       fraud.PREFIX, knowledge.PREFIX, source_data.PREFIX))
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
    app.include_router(admin_datasets.router)
    app.include_router(admin_policies.router)
    app.include_router(admin_monitoring.router)
    app.include_router(data.router)
    app.include_router(support.router)
    app.include_router(notifications.router)
    app.include_router(admin_support.router)
    app.include_router(analyst.router)
    app.include_router(fraud.router)
    app.include_router(knowledge.router)
    app.include_router(admin_fraud.router)
    app.include_router(source_data.router)
    return app
