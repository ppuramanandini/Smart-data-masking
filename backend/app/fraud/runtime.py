"""Builds the Task 08 services once, for the API process and for the standalone worker process alike."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import Engine

from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.core.config import Settings
from app.fraud.cases import CaseService
from app.fraud.executions import ExecutionService
from app.fraud.knowledge.service import KnowledgeService
from app.fraud.worker import InvestigationWorker, InvestigationWorkflow
from app.privacy import PrivacyEngine
from app.services.notifications import NotificationService
from app.services.protected_data import ProtectedDataService


@dataclass
class FraudServices:
    cases: CaseService
    executions: ExecutionService
    knowledge: KnowledgeService
    workflow: InvestigationWorkflow
    worker: InvestigationWorker
    embedded: bool = False

    def ensure_worker(self) -> None:
        """Start the in-process worker on first use of the fraud / knowledge API (never at import or app start-up, so an
        app that never serves those routes never touches the database). Queued work is persisted, so nothing is lost
        before it starts; on start it recovers interrupted runs."""
        if self.embedded:
            self.worker.start()

    def shutdown(self) -> None:
        self.worker.stop()


def build(
    engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings, privacy: PrivacyEngine,
    protected: ProtectedDataService, notifications: NotificationService,
) -> FraudServices:  # fmt: skip
    cases = CaseService(engine_provider, audit, clock, settings, privacy, protected, notifications)
    executions = ExecutionService(engine_provider, audit, clock, settings, cases, notifications)
    knowledge = KnowledgeService(engine_provider, audit, clock, settings, notifications)
    workflow = InvestigationWorkflow(engine_provider, audit, clock, settings, protected, knowledge, cases, executions)
    worker = InvestigationWorker(engine_provider, clock, settings, workflow, executions, knowledge, notifications)
    return FraudServices(cases, executions, knowledge, workflow, worker, embedded_worker_enabled(settings))


def embedded_worker_enabled(settings: Settings) -> bool:
    if settings.investigation_worker == "external":
        return False
    if settings.investigation_worker == "embedded":
        return True
    return settings.app_env != "test"  # "auto": tests drive the worker explicitly
