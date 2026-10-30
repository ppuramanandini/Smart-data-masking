"""The investigation worker and the versioned investigation workflow (Task 08).

Run it as a separate process (``python -m app.fraud``) or let the API start it in-process
(``INVESTIGATION_WORKER=auto|embedded``). Either way it is the ONLY executor: the browser only reads state.

All state lives in MySQL, so the worker can stop at any time:

* it claims work with ``SELECT ... FOR UPDATE SKIP LOCKED`` (several workers never take the same run);
* every step writes its events in its own short transaction and refreshes ``heartbeat_at``;
* the final ticket update (case status, resolution, execution result, events, notifications, audit) is ONE transaction,
  guarded by ``status = 'running'`` so a run is finalised exactly once;
* on start-up (and periodically) runs whose heartbeat is older than ``INVESTIGATION_STALE_SECONDS`` are marked failed
  with ``interrupted`` (the case may be retried), documents stuck in processing are re-queued and stalled batches resume.

Workflow ``fraud-investigation/1.0`` (each step is an event group in the live panel):

1. ``evidence``   load the alert, transaction, customer, accounts, transaction history and other alerts through
                  ``ProtectedDataService`` AS THE REQUESTING INVESTIGATOR (policy, masking, scope and audit apply);
2. ``knowledge``  retrieve applicable policy passages the investigator's role may see (access checked at retrieval);
3. ``checks``     run the deterministic checks of ``app.fraud.rules`` on fields visible unmasked;
4. ``evaluation`` decide the outcome with ``rules.evaluate`` (no model involved);
5. ``finalize``   update the ticket within the allowed transitions and record the resolution.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import Engine, insert, select, update

from app.auth.audit import AuditWriter
from app.auth.permissions import Permission, permissions_for
from app.core.clock import Clock
from app.core.config import Settings
from app.fraud import rules
from app.fraud.cases import PRIORITY_RANK, CaseService
from app.fraud.executions import ExecutionService
from app.fraud.knowledge.service import KnowledgeService
from app.models.bfsi import FraudAlert
from app.models.enums import (
    AuditEventType,
    AuditOutcome,
    BatchItemStatus,
    BatchStatus,
    ExecutionOutcome,
    ExecutionStatus,
    FraudCaseStatus,
    NotificationCategory,
    NotificationLink,
)
from app.models.fraud import FraudCase, FraudCaseResolution, InvestigationBatch, InvestigationBatchItem, InvestigationCheck, InvestigationExecution
from app.models.identity import Role, User
from app.privacy import Principal
from app.services.protected_data import DataAccessError, ProtectedDataService
from app.services.workspace_errors import AdminError

log = logging.getLogger(__name__)
F = FraudCase.__table__.c
AL = FraudAlert.__table__.c
X = InvestigationExecution.__table__.c
BT = InvestigationBatch.__table__.c
BI = InvestigationBatchItem.__table__.c
HISTORY_PAGES = 3  # up to 300 of the customer's most recent transactions
CATEGORY_QUERY = {
    "high_value": "high value transaction threshold large debit verification",
    "velocity": "transaction velocity frequency burst rapid succession",
    "card_testing": "card testing failed transactions small amounts",
    "merchant_risk": "merchant category risk high risk merchants",
    "geo_anomaly": "location anomaly geographic inconsistency",
    "new_device": "new device login unrecognised device",
}  # fmt: skip


class _Stop(Exception):
    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


class InvestigationWorkflow:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings, protected: ProtectedDataService,
        knowledge: KnowledgeService, cases: CaseService, executions: ExecutionService, *, sleep: Callable[[float], None] = time.sleep,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._settings = settings
        self._protected = protected
        self._knowledge = knowledge
        self._cases = cases
        self._ex = executions
        self._sleep = sleep
        self.checks = rules.CHECKS  # replaceable in tests (e.g. to inject a failing check)

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ helpers

    def _emit(self, ex: Any, event_type: str, message: str, *, step: str | None = None, data: dict[str, Any] | None = None) -> None:
        with self.engine.begin() as conn:
            self._ex.emit(conn, ex.id, ex.case_id, event_type, message, step=step, data=data)

    def _step(self, ex: Any, name: str) -> None:
        """Enter a step: refresh the heartbeat, then stop here if a cancel was requested or the deadline passed."""
        if self._settings.investigation_step_delay_ms:
            self._sleep(self._settings.investigation_step_delay_ms / 1000)
        now = self._clock.now()
        with self.engine.begin() as conn:
            row = conn.execute(select(X.cancel_requested, X.deadline_at, X.status).where(X.id == ex.id)).first()
            if row is None or row.status != ExecutionStatus.RUNNING.value:
                raise _Stop("lost")
            if row.cancel_requested:
                raise _Stop("cancelled")
            if row.deadline_at is not None and now > row.deadline_at:
                raise _Stop("timeout")
            conn.execute(update(InvestigationExecution.__table__).where(X.id == ex.id).values(heartbeat_at=now, current_step=name))

    # ------------------------------------------------------------------ run

    def run(self, execution_id: int) -> None:
        with self.engine.connect() as conn:
            ex = conn.execute(
                select(X.id, X.case_id, X.batch_id, X.requested_by_user_id, X.prior_status, F.case_ref, F.fraud_alert_id, F.assigned_to_user_id,
                       AL.severity, AL.alert_type, AL.customer_id, AL.transaction_id)
                .join(FraudCase.__table__, F.id == X.case_id).join(FraudAlert.__table__, AL.id == F.fraud_alert_id).where(X.id == execution_id)
            ).first()  # fmt: skip
            user = conn.execute(select(User.__table__.c.is_active, Role.__table__.c.code).join(Role.__table__, Role.__table__.c.id == User.__table__.c.role_id)
                                .where(User.__table__.c.id == ex.requested_by_user_id)).first() if ex else None  # fmt: skip
        if ex is None:
            return
        try:
            if user is None or not user.is_active or Permission.FRAUD_EXECUTE not in permissions_for(user.code) or ex.assigned_to_user_id != ex.requested_by_user_id:
                raise _Stop("not_authorized")  # authorisation is re-checked when the run starts, not only when it was requested
            principal = Principal(ex.requested_by_user_id, user.code)

            self._step(ex, "evidence")
            self._emit(ex, "evidence.loading", "Loading the alert, transaction, customer, accounts and history under your policy.", step="evidence")
            ev = self.load_evidence(principal, ex.fraud_alert_id)
            self._emit(ex, "evidence.loaded",
                       f"Loaded {len(ev.refs)} evidence record(s)" + (f"; unavailable: {', '.join(ev.missing)}" if ev.missing else "") + ".",
                       step="evidence", data={"refs": ev.refs[:50], "missing": ev.missing})  # fmt: skip

            self._step(ex, "knowledge")
            self._emit(ex, "knowledge.retrieval.started", "Searching approved knowledge documents for the applicable policy.", step="knowledge")
            citations, kb_note = self.retrieve(principal, ex.alert_type, ex.severity)
            self._emit(ex, "knowledge.retrieval.completed",
                       kb_note or f"Retrieved {len(citations)} passage(s): " + "; ".join(f"{c['title']} v{c['version']} §{c['ordinal']}" for c in citations),
                       step="knowledge", data={"citations": citations})  # fmt: skip

            self._step(ex, "checks")
            outcomes = []
            for fn in self.checks:
                self._emit(ex, "check.started", f"Running check {fn.__name__.removeprefix('check_')}.", step="checks", data={"check": fn.__name__.removeprefix("check_")})
                outcome = fn(ev)
                outcomes.append(outcome)
                with self.engine.begin() as conn:
                    conn.execute(insert(InvestigationCheck.__table__).values(
                        execution_id=ex.id, check_key=outcome.key, name=outcome.name, rule_version=outcome.version, mandatory=outcome.mandatory,
                        result=outcome.result.value, severity=outcome.severity.value, explanation=outcome.explanation[:500],
                        evidence_refs=outcome.evidence_refs, created_at=self._clock.now(),
                    ))  # fmt: skip
                    self._ex.emit(conn, ex.id, ex.case_id, "check.completed", f"{outcome.name}: {outcome.result.value}.", step="checks",
                                  data={"check": outcome.key, "result": outcome.result.value, "severity": outcome.severity.value,
                                        "refs": outcome.evidence_refs[:10]})  # fmt: skip

            self._step(ex, "evaluation")
            self._emit(ex, "evaluation.started", "Evaluating evidence completeness, checks, contradictions and policy.", step="evaluation")
            evaluation = rules.evaluate(ev, outcomes, citations, severity=ex.severity, alert_type=ex.alert_type)
            self._emit(ex, "evaluation.completed", f"Outcome: {evaluation.outcome.value.replace('_', ' ')} (risk score {evaluation.risk_score}).",
                       step="evaluation", data=evaluation.out())  # fmt: skip
            if evaluation.human_approval_required:
                self._emit(ex, "human_review.required", " ".join(evaluation.reasons)[:255] or "A human decision is required.", step="evaluation",
                           data={"questions": evaluation.questions})  # fmt: skip

            self._step(ex, "finalize")
            self.finalize(ex, evaluation, outcomes, citations, ev)
        except _Stop as stop:
            if stop.kind == "cancelled":
                self._finish_cancelled(ex)
            elif stop.kind != "lost":
                self.fail(ex.id, stop.kind)
        except Exception as exc:  # noqa: BLE001 - recorded as a safe failure; the next item / retry continues
            log.warning("investigation %s failed (%s)", execution_id, type(exc).__name__)
            self.fail(ex.id, "internal_error")
        if ex.batch_id:
            self._ex.advance_batch(ex.batch_id)

    # ------------------------------------------------------------------ evidence and knowledge

    def load_evidence(self, principal: Principal, alert_id: int) -> rules.Evidence:
        ev = rules.Evidence()
        p = self._protected
        try:
            alert = p.get(principal, "fraud_alerts", alert_id)
            ev.alert, ev.alert_fields = alert.item, alert.fields
            ev.refs.append(f"fraud_alerts#{alert_id}")
        except DataAccessError as exc:
            ev.missing.append(f"alert:{exc.reason}")
            return ev
        txn_id = ev.alert.get("transaction_id") if ev.alert_fields.get("transaction_id") == "none" else None
        cust_id = ev.alert.get("customer_id") if ev.alert_fields.get("customer_id") == "none" else None
        if txn_id is None:
            ev.missing.append("transaction:not_linked_or_masked")
        else:
            try:
                txn = p.get(principal, "transactions", int(txn_id))
                ev.transaction, ev.transaction_fields = txn.item, txn.fields
                ev.refs.append(f"transactions#{txn_id}")
            except DataAccessError as exc:
                ev.missing.append(f"transaction:{exc.reason}")
        if cust_id is None:
            ev.missing.append("customer:masked")
            return ev
        try:
            c = p.get(principal, "customers", int(cust_id))
            ev.customer, ev.customer_fields = c.item, c.fields
            ev.refs.append(f"customers#{cust_id}")
        except DataAccessError as exc:
            ev.missing.append(f"customer:{exc.reason}")
        try:
            acc = p.search(principal, "accounts", field="customer_id", value=int(cust_id), limit=50)
            ev.accounts, ev.account_fields = acc.items, acc.fields
            ev.refs += [f"accounts#{a['id']}" for a in acc.items if "id" in a]
        except DataAccessError:
            pass  # the account check reports the evidence as unavailable
        try:
            for page in range(HISTORY_PAGES):
                h = p.search(principal, "transactions", field="customer_id", value=int(cust_id), sort="occurred_at", descending=True,
                             limit=100, offset=page * 100)  # fmt: skip
                ev.history += h.items
                ev.history_fields = h.fields
                if not h.has_more:
                    break
        except DataAccessError:
            ev.history, ev.history_fields = [], {}
        try:
            oa = p.search(principal, "fraud_alerts", field="customer_id", value=int(cust_id), limit=100)
            ev.other_alerts, ev.other_alert_fields = oa.items, oa.fields
        except DataAccessError:
            pass
        return ev

    def retrieve(self, principal: Principal, alert_type: str, severity: str) -> tuple[list[dict[str, Any]], str | None]:
        query = f"{alert_type.replace('_', ' ')} fraud alert {severity} severity investigation escalation resolution policy {CATEGORY_QUERY.get(alert_type, '')}"
        try:
            res = self._knowledge.retrieve(principal, query, k=4, audit=True)
        except AdminError:
            return [], "Knowledge Base not available to your role: no approved knowledge source was retrieved."
        cites = [{k: h[k] for k in ("chunk_id", "document_id", "title", "version", "category", "ordinal", "page", "section", "score", "flagged")}
                 for h in res["hits"]]  # fmt: skip
        if not cites:
            return [], "No relevant approved knowledge source was retrieved."
        return cites, None

    # ------------------------------------------------------------------ finishing

    def finalize(self, ex: Any, evaluation: rules.Evaluation, outcomes: list[rules.CheckOutcome], citations: list[dict[str, Any]], ev: rules.Evidence) -> None:
        target = rules.OUTCOME_STATUS[evaluation.outcome]
        summary = rules.summary_text(ex.case_ref, evaluation, outcomes, citations)
        now = self._clock.now()
        with self.engine.begin() as conn:
            cur = conn.execute(select(X.status, X.cancel_requested).where(X.id == ex.id).with_for_update()).first()
            if cur is None or cur.status != ExecutionStatus.RUNNING.value:
                return  # already finalised (e.g. marked interrupted by recovery)
            case_status = conn.execute(select(F.status, F.assigned_to_user_id).where(F.id == ex.case_id).with_for_update()).first()
            if not rules.can_transition(case_status.status, target.value):
                raise RuntimeError("invalid transition")
            conn.execute(update(FraudCase.__table__).where(F.id == ex.case_id).values(status=target.value, updated_at=now))
            result = {"evaluation": evaluation.out(), "citations": citations, "evidence_refs": ev.refs[:100], "evidence_missing": ev.missing,
                      "summary": summary, "checks": [o.out() for o in outcomes]}  # fmt: skip
            conn.execute(update(InvestigationExecution.__table__).where(X.id == ex.id).values(
                status=ExecutionStatus.COMPLETED.value, outcome=evaluation.outcome.value, active_case_id=None, finished_at=now,
                current_step="done", heartbeat_at=now, result=result,
            ))  # fmt: skip
            conn.execute(insert(FraudCaseResolution.__table__).values(
                case_id=ex.case_id, execution_id=ex.id, kind="agent", outcome=evaluation.outcome.value, summary=summary,
                policy_refs=[{"document_id": c["document_id"], "title": c["title"], "version": c["version"], "ordinal": c["ordinal"], "page": c["page"]}
                             for c in citations],
                decided_by_user_id=None, created_at=now,
            ))  # fmt: skip
            self._cases.add_event(conn, ex.case_id, "execution_completed", actor=None, from_status=case_status.status, to_status=target.value,
                                  execution_id=ex.id, detail=f"outcome {evaluation.outcome.value}, risk score {evaluation.risk_score}")  # fmt: skip
            self._ex.emit(conn, ex.id, ex.case_id, "ticket.updated", f"{ex.case_ref} is now '{target.value.replace('_', ' ')}'.", step="finalize",
                          data={"status": target.value})  # fmt: skip
            self._ex.emit(conn, ex.id, ex.case_id, "execution.completed", summary[:255], step="finalize", data={"outcome": evaluation.outcome.value})
            if ex.batch_id:
                conn.execute(update(InvestigationBatchItem.__table__).where(BI.execution_id == ex.id).values(status=BatchItemStatus.DONE.value))
            text = {
                ExecutionOutcome.AGENT_RESOLVED: f"{ex.case_ref} was resolved by the investigation workflow (no risk indicator found).",
                ExecutionOutcome.HUMAN_REVIEW: f"{ex.case_ref} needs your review: risk indicators, a contradiction or a policy condition require a human.",
                ExecutionOutcome.AWAITING_EVIDENCE: f"{ex.case_ref} is awaiting evidence: required fields are missing or masked for your role.",
                ExecutionOutcome.ESCALATED: f"{ex.case_ref} was escalated: risk score {evaluation.risk_score} reached the escalation threshold.",
            }[evaluation.outcome]
            if case_status.assigned_to_user_id:
                self._ex._notifications.notify(conn, case_status.assigned_to_user_id, NotificationCategory.INVESTIGATION, text,
                                               NotificationLink.EXECUTION, ex.id)  # fmt: skip
            self._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.SUCCESS, actor_user_id=ex.requested_by_user_id,
                                  resource="fraud_cases", operation="complete", record_id=str(ex.id),
                                  reason=f"{evaluation.outcome.value}:risk:{evaluation.risk_score}")  # fmt: skip

    def _finish_cancelled(self, ex: Any) -> None:
        with self.engine.begin() as conn:
            row = conn.execute(select(X.id, X.case_id, X.batch_id, X.prior_status, X.status).where(X.id == ex.id).with_for_update()).first()
            if row is None or row.status != ExecutionStatus.RUNNING.value:
                return
            self._ex.finish_cancelled(conn, row, actor=None)
            self._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.SUCCESS, actor_user_id=ex.requested_by_user_id,
                                  resource="fraud_cases", operation="cancel", record_id=str(ex.id), reason="cancelled:running")  # fmt: skip

    def fail(self, execution_id: int, code: str) -> bool:
        """Record a failure: the case moves to ``failed`` (retry allowed up to INVESTIGATION_MAX_RETRIES)."""
        now = self._clock.now()
        with self.engine.begin() as conn:
            row = conn.execute(select(X.id, X.case_id, X.batch_id, X.status, X.requested_by_user_id).where(X.id == execution_id).with_for_update()).first()
            if row is None or row.status not in (ExecutionStatus.RUNNING.value, ExecutionStatus.QUEUED.value):
                return False
            case_row = conn.execute(select(F.status, F.case_ref, F.retry_count, F.assigned_to_user_id).where(F.id == row.case_id).with_for_update()).first()
            conn.execute(update(InvestigationExecution.__table__).where(X.id == row.id).values(
                status=ExecutionStatus.FAILED.value, outcome=ExecutionOutcome.FAILED.value, active_case_id=None, finished_at=now, error_code=code[:64],
                result={"error": code},
            ))  # fmt: skip
            target = FraudCaseStatus.FAILED.value
            if case_row.status in (FraudCaseStatus.RUNNING.value, FraudCaseStatus.QUEUED.value):
                conn.execute(update(FraudCase.__table__).where(F.id == row.case_id).values(
                    status=target, retry_count=min(case_row.retry_count + 1, 100), updated_at=now))  # fmt: skip
            self._cases.add_event(conn, row.case_id, "execution_failed", actor=None, from_status=case_row.status, to_status=target,
                                  execution_id=row.id, detail=code)  # fmt: skip
            self._ex.emit(conn, row.id, row.case_id, "execution.failed", f"The investigation failed safely ({code}). No decision was recorded.",
                          step="finalize", data={"error": code})  # fmt: skip
            if row.batch_id:
                conn.execute(update(InvestigationBatchItem.__table__).where(BI.execution_id == row.id).values(status=BatchItemStatus.DONE.value))
            if case_row.assigned_to_user_id:
                self._ex._notifications.notify(conn, case_row.assigned_to_user_id, NotificationCategory.INVESTIGATION,
                                               f"The investigation of {case_row.case_ref} failed ({code}). You can retry it.",
                                               NotificationLink.EXECUTION, row.id)  # fmt: skip
            self._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.FAILURE, actor_user_id=row.requested_by_user_id,
                                  resource="fraud_cases", operation="fail", record_id=str(row.id), reason=f"failed:{code}")  # fmt: skip
        return True


class InvestigationWorker:
    def __init__(
        self, engine_provider: Callable[[], Engine], clock: Clock, settings: Settings, workflow: InvestigationWorkflow, executions: ExecutionService,
        knowledge: KnowledgeService, notifications: Any, *, worker_id: str | None = None,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._clock = clock
        self._settings = settings
        self.workflow = workflow
        self._ex = executions
        self._knowledge = knowledge
        self._notifications = notifications
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"[:64]
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_recovery = 0.0

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    def recover(self) -> dict[str, int]:
        """Mark stale running executions as interrupted, re-queue stuck documents, resume stalled batches."""
        cutoff = self._clock.now() - timedelta(seconds=self._settings.investigation_stale_seconds)
        with self.engine.connect() as conn:
            stale = [r.id for r in conn.execute(select(X.id).where(X.status == ExecutionStatus.RUNNING.value, X.heartbeat_at < cutoff))]
            running_batches = [r.id for r in conn.execute(select(BT.id).where(BT.status == BatchStatus.RUNNING.value))]
        interrupted = sum(1 for i in stale if self.workflow.fail(i, "interrupted"))
        for b in running_batches:
            self._ex.advance_batch(b)
        docs = self._knowledge.recover_stale()
        return {"executions": interrupted, "documents": docs, "batches": len(running_batches)}

    def claim(self) -> int | None:
        now = self._clock.now()
        with self.engine.begin() as conn:
            row = conn.execute(
                select(X.id, X.case_id, X.requested_by_user_id).join(FraudCase.__table__, F.id == X.case_id)
                .where(X.status == ExecutionStatus.QUEUED.value)
                .order_by(*[F.priority != p for p in sorted(PRIORITY_RANK, key=PRIORITY_RANK.get)], X.queued_at, X.id)
                .limit(1).with_for_update(skip_locked=True, of=InvestigationExecution.__table__)
            ).first()  # fmt: skip
            if row is None:
                return None
            conn.execute(update(InvestigationExecution.__table__).where(X.id == row.id).values(
                status=ExecutionStatus.RUNNING.value, started_at=now, heartbeat_at=now, worker_id=self.worker_id, current_step="start",
                deadline_at=now + timedelta(seconds=self._settings.investigation_timeout_seconds),
            ))  # fmt: skip
            case_row = conn.execute(select(F.status, F.case_ref, F.assigned_to_user_id).where(F.id == row.case_id).with_for_update()).first()
            conn.execute(update(FraudCase.__table__).where(F.id == row.case_id).values(status=FraudCaseStatus.RUNNING.value, updated_at=now))
            self.workflow._cases.add_event(conn, row.case_id, "execution_started", actor=None, from_status=case_row.status,
                                           to_status=FraudCaseStatus.RUNNING.value, execution_id=row.id)  # fmt: skip
            self._ex.emit(conn, row.id, row.case_id, "execution.started", f"Workflow {rules.WORKFLOW_VERSION} started on {case_row.case_ref}.",
                          data={"worker": "backend"})  # fmt: skip
            if case_row.assigned_to_user_id:
                self._notifications.notify(conn, case_row.assigned_to_user_id, NotificationCategory.INVESTIGATION,
                                           f"The investigation of {case_row.case_ref} started.", NotificationLink.EXECUTION, row.id)  # fmt: skip
            self.workflow._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.SUCCESS, actor_user_id=row.requested_by_user_id,
                                           resource="fraud_cases", operation="start", record_id=str(row.id), reason="started")  # fmt: skip
        return int(row.id)

    def run_once(self) -> bool:
        """Process one knowledge document and one execution if any are waiting. Returns whether anything was done."""
        did = self._knowledge.process_next(self.worker_id)
        ex_id = self.claim()
        if ex_id is not None:
            self.workflow.run(ex_id)
            did = True
        return did

    def drain(self, limit: int = 500) -> int:
        """Run until nothing is waiting (tests, CLI). Returns the number of iterations that did work."""
        n = 0
        while n < limit and self.run_once():
            n += 1
        return n

    # ------------------------------------------------------------------ background loop

    def _loop(self) -> None:
        try:
            self.recover()
        except Exception as exc:  # noqa: BLE001
            log.warning("worker recovery failed (%s)", type(exc).__name__)
        while not self._stop.is_set():
            try:
                if time.monotonic() - self._last_recovery > self._settings.investigation_stale_seconds:
                    self._last_recovery = time.monotonic()
                    self.recover()
                if not self.run_once():
                    self._stop.wait(self._settings.investigation_poll_seconds)
            except Exception as exc:  # noqa: BLE001 - keep the worker alive (the database may be briefly unavailable)
                log.warning("worker iteration failed (%s)", type(exc).__name__)
                self._stop.wait(min(5.0, self._settings.investigation_poll_seconds * 5))

    def start(self) -> None:
        if self._thread is None and not self._stop.is_set():
            self._last_recovery = time.monotonic()
            self._thread = threading.Thread(target=self._loop, name="investigation-worker", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None
