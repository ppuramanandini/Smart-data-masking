"""Investigation executions and sequential batches: requests, idempotency, locking, cancellation, events (Task 08).

The API only RECORDS what should happen; the worker (``app.fraud.worker``) does it. A request creates an execution in
status ``queued`` inside one transaction that locks the case row, re-checks eligibility on the server, moves the case to
``queued`` and writes the first event. Guarantees:

* **One active run per case**: ``investigation_executions.active_case_id`` is UNIQUE and equals ``case_id`` only while
  the run is queued or running (CHECK constraint), so a second concurrent request fails in the database itself.
* **Idempotency**: ``(requested_by_user_id, idempotency_key)`` is UNIQUE; repeating a request with the same key returns
  the original execution (or batch) instead of starting another one.
* **Safe cancellation**: a queued run is cancelled at once; a running run is only *flagged*; the worker stops at the
  next step boundary and never in the middle of the final transaction. The case returns to its previous status.
* **Sequential batches**: a batch holds items; the worker runs exactly one item at a time and, after each one, calls
  :meth:`ExecutionService.advance_batch`, which RE-VALIDATES the next case before queueing it. Pause stops after the
  current item; cancel skips every pending item; one failed item never stops the batch.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from app.auth.audit import AuditWriter
from app.auth.permissions import Permission, permissions_for
from app.core.clock import Clock
from app.core.config import Settings
from app.fraud import rules
from app.fraud.cases import PRIORITY_RANK, CaseService
from app.models.enums import (
    AuditEventType,
    AuditOutcome,
    BatchItemStatus,
    BatchStatus,
    ExecutionStatus,
    FraudCaseStatus,
    NotificationCategory,
    NotificationLink,
)
from app.models.fraud import (
    FraudCase,
    FraudCaseResolution,
    InvestigationBatch,
    InvestigationBatchItem,
    InvestigationCheck,
    InvestigationEvent,
    InvestigationExecution,
)
from app.models.identity import Role, User
from app.privacy import Principal
from app.services.notifications import NotificationService
from app.services.workspace_errors import Conflict, Forbidden, InvalidInput, NotFound

F = FraudCase.__table__.c
X = InvestigationExecution.__table__.c
E = InvestigationEvent.__table__.c
K = InvestigationCheck.__table__.c
BT = InvestigationBatch.__table__.c
BI = InvestigationBatchItem.__table__.c
RS = FraudCaseResolution.__table__.c
KEY = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
TERMINAL_EVENTS = frozenset({"execution.completed", "execution.failed", "execution.cancelled"})
EXEC_COLUMNS = (
    X.id, X.case_id, X.batch_id, X.requested_by_user_id, X.workflow_version, X.status, X.outcome, X.prior_status, X.current_step,
    X.attempt, X.cancel_requested, X.queued_at, X.started_at, X.heartbeat_at, X.deadline_at, X.finished_at, X.error_code, X.result,
)  # fmt: skip


class ExecutionService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings, cases: CaseService,
        notifications: NotificationService,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._settings = settings
        self._cases = cases
        self._notifications = notifications

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ events

    def emit(self, conn: Connection, execution_id: int, case_id: int, event_type: str, message: str, *, step: str | None = None,
             data: dict[str, Any] | None = None) -> int:  # fmt: skip
        """Append one event (``seq`` 1, 2, ...). Callers hold the execution row lock or are its only writer (the worker)."""
        seq = int(conn.execute(select(func.coalesce(func.max(E.seq), 0)).where(E.execution_id == execution_id)).scalar_one()) + 1
        conn.execute(insert(InvestigationEvent.__table__).values(
            execution_id=execution_id, case_id=case_id, seq=seq, event_type=event_type, step=step, message=message[:255], data=data,
            created_at=self._clock.now(),
        ))  # fmt: skip
        return seq

    # ------------------------------------------------------------------ visibility

    def _exec_row(self, conn: Connection, principal: Principal, execution_id: int, *, lock: bool = False) -> Any:
        q = (select(*EXEC_COLUMNS, F.case_ref, F.title, F.assigned_to_user_id, F.status.label("case_status"))
             .join(FraudCase.__table__, F.id == X.case_id).where(X.id == execution_id, self._cases.visible(principal)))  # fmt: skip
        if not self._cases.is_admin(principal):
            # another investigator's run (even on a case later returned to the queue) is not visible
            q = q.where((X.requested_by_user_id == principal.user_id) | (F.assigned_to_user_id == principal.user_id))
        row = conn.execute(q.with_for_update(of=InvestigationExecution.__table__) if lock else q).first()
        if row is None:
            raise NotFound("execution_not_found", detail="Execution not found.")
        return row

    # ------------------------------------------------------------------ individual execution

    def _enqueue(self, conn: Connection, principal: Principal, case_row: Any, *, key: str | None, batch_id: int | None,
                 request: Request | None) -> int:  # fmt: skip
        now = self._clock.now()
        attempt = int(conn.execute(select(func.count()).where(X.case_id == case_row.id)).scalar_one()) + 1
        try:
            with conn.begin_nested():
                ex_id = int(conn.execute(insert(InvestigationExecution.__table__).values(
                    case_id=case_row.id, active_case_id=case_row.id, batch_id=batch_id, requested_by_user_id=principal.user_id,
                    idempotency_key=key, workflow_version=rules.WORKFLOW_VERSION, status=ExecutionStatus.QUEUED.value,
                    prior_status=case_row.status, attempt=min(attempt, 100), cancel_requested=False, queued_at=now,
                )).inserted_primary_key[0])  # fmt: skip
        except IntegrityError:
            raise Conflict("already_running", detail="An execution is already queued or running for this case.") from None
        conn.execute(update(FraudCase.__table__).where(F.id == case_row.id).values(status=FraudCaseStatus.QUEUED.value, updated_at=now))
        self._cases.add_event(conn, case_row.id, "execution_requested", actor=principal.user_id, from_status=case_row.status,
                              to_status=FraudCaseStatus.QUEUED.value, execution_id=ex_id, detail=f"batch #{batch_id}" if batch_id else None)  # fmt: skip
        self.emit(conn, ex_id, case_row.id, "execution.queued", f"{case_row.case_ref} queued for workflow {rules.WORKFLOW_VERSION}.",
                  data={"batch_id": batch_id, "attempt": attempt})  # fmt: skip
        self._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                              actor_role=principal.role, resource="fraud_cases", operation="execute", record_id=str(ex_id),
                              reason=f"requested:case:{case_row.id}" + (f":batch:{batch_id}" if batch_id else ""))  # fmt: skip
        return ex_id

    def request(self, principal: Principal, case_id: int, key: str, request: Request | None) -> dict[str, Any]:
        if Permission.FRAUD_EXECUTE not in permissions_for(principal.role) or self._cases.is_admin(principal):
            raise Forbidden("forbidden")
        if not KEY.match(key):
            raise InvalidInput("invalid_idempotency_key", errors=[{"loc": ["idempotency_key"], "code": "format", "message": "8-64 of A-Z a-z 0-9 _ -"}])
        refused: rules.Eligibility | None = None
        with self.engine.begin() as conn:
            existing = conn.execute(select(X.id, X.case_id).where(X.requested_by_user_id == principal.user_id, X.idempotency_key == key)).first()
            if existing is not None:
                if existing.case_id != case_id:
                    raise Conflict("idempotency_key_reused", detail="This idempotency key was already used for another case.")
                ex_id = int(existing.id)
            else:
                row = self._cases._row(conn, principal, case_id, lock=True)
                elig = self._cases.eligibility_of(row, principal, self._cases.masked_required_fields(principal.role))
                if elig.label != rules.AGENT_EXECUTABLE:
                    refused = elig
                else:
                    ex_id = self._enqueue(conn, principal, row, key=key, batch_id=None, request=request)
        if refused is not None:  # audited in its own transaction (the request's transaction changed nothing)
            self._audit.record(AuditEventType.INVESTIGATION_RUN, AuditOutcome.DENIED, request=request, actor_user_id=principal.user_id,
                               actor_role=principal.role, resource="fraud_cases", operation="execute", record_id=str(case_id),
                               reason=f"not_eligible:{refused.reason}")  # fmt: skip
            raise Conflict("not_eligible", detail=refused.explanation, errors=[{"loc": ["case"], "code": refused.reason, "message": refused.label}])
        return self.get(principal, ex_id) | {"replayed": existing is not None}

    def cancel(self, principal: Principal, execution_id: int, request: Request | None) -> dict[str, Any]:
        if Permission.FRAUD_EXECUTE not in permissions_for(principal.role) or self._cases.is_admin(principal):
            raise Forbidden("forbidden")
        with self.engine.begin() as conn:
            row = self._exec_row(conn, principal, execution_id, lock=True)
            if row.status == ExecutionStatus.QUEUED.value:
                self.finish_cancelled(conn, row, actor=principal.user_id)
                self._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                      actor_role=principal.role, resource="fraud_cases", operation="cancel", record_id=str(execution_id), reason="cancelled:queued")  # fmt: skip
            elif row.status == ExecutionStatus.RUNNING.value:
                if not row.cancel_requested:
                    conn.execute(update(InvestigationExecution.__table__).where(X.id == execution_id).values(cancel_requested=True))
                    self.emit(conn, execution_id, row.case_id, "execution.cancel_requested", "Cancellation requested; the run stops at the next safe step.")
                    self._audit.record_in(conn, AuditEventType.INVESTIGATION_RUN, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                          actor_role=principal.role, resource="fraud_cases", operation="cancel", record_id=str(execution_id), reason="cancel_requested")  # fmt: skip
            else:
                raise Conflict("not_active", detail=f"The execution is already {row.status}.")
        out = self.get(principal, execution_id)
        if out["batch_id"] and out["status"] == ExecutionStatus.CANCELLED.value:
            self.advance_batch(out["batch_id"])
        return out

    def finish_cancelled(self, conn: Connection, row: Any, *, actor: int | None) -> None:
        """Cancel a queued (or, from the worker, a running) execution and restore the case's previous status."""
        now = self._clock.now()
        conn.execute(update(InvestigationExecution.__table__).where(X.id == row.id).values(
            status=ExecutionStatus.CANCELLED.value, active_case_id=None, finished_at=now, current_step=None))  # fmt: skip
        current = conn.execute(select(F.status).where(F.id == row.case_id).with_for_update()).scalar_one()
        target = row.prior_status if rules.can_transition(current, row.prior_status) else FraudCaseStatus.OPEN.value
        conn.execute(update(FraudCase.__table__).where(F.id == row.case_id).values(status=target, updated_at=now))
        self._cases.add_event(conn, row.case_id, "execution_cancelled", actor=actor, from_status=current, to_status=target, execution_id=row.id)
        self.emit(conn, row.id, row.case_id, "execution.cancelled", f"Execution #{row.id} was cancelled; the case returned to '{target}'.")
        if row.batch_id:
            conn.execute(update(InvestigationBatchItem.__table__).where(BI.execution_id == row.id).values(status=BatchItemStatus.CANCELLED.value))

    # ------------------------------------------------------------------ reading

    def get(self, principal: Principal, execution_id: int) -> dict[str, Any]:
        with self.engine.connect() as conn:
            row = self._exec_row(conn, principal, execution_id)
            checks = [dict(r._mapping) for r in conn.execute(
                select(K.check_key, K.name, K.rule_version, K.mandatory, K.result, K.severity, K.explanation, K.evidence_refs, K.created_at)
                .where(K.execution_id == execution_id).order_by(K.id))]  # fmt: skip
            events = [dict(r._mapping) for r in conn.execute(
                select(E.id, E.seq, E.event_type, E.step, E.message, E.data, E.created_at).where(E.execution_id == execution_id).order_by(E.seq))]  # fmt: skip
            resolution = conn.execute(select(RS.id, RS.kind, RS.outcome, RS.summary, RS.policy_refs, RS.created_at)
                                      .where(RS.execution_id == execution_id).order_by(RS.id.desc()).limit(1)).first()  # fmt: skip
        out = {c.key: getattr(row, c.key) for c in EXEC_COLUMNS}
        start, end = row.started_at, row.finished_at or (self._clock.now() if row.started_at else None)
        return out | {
            "case_ref": row.case_ref, "case_title": row.title, "case_status": row.case_status, "checks": checks, "events": events,
            "resolution": dict(resolution._mapping) if resolution else None,
            "duration_ms": int((end - start).total_seconds() * 1000) if start and end else None,
            "retry_permitted": row.status == ExecutionStatus.FAILED.value and row.case_status == FraudCaseStatus.FAILED.value,
        }  # fmt: skip

    def events_after(self, principal: Principal, execution_id: int, after: int) -> tuple[list[dict[str, Any]], bool]:
        """Events with ``seq > after`` (visibility re-checked on every call) and whether the run has ended."""
        with self.engine.connect() as conn:
            row = self._exec_row(conn, principal, execution_id)
            events = [dict(r._mapping) for r in conn.execute(
                select(E.id, E.seq, E.event_type, E.step, E.message, E.data, E.created_at)
                .where(E.execution_id == execution_id, E.seq > after).order_by(E.seq).limit(200))]  # fmt: skip
        ended = row.status in (ExecutionStatus.COMPLETED.value, ExecutionStatus.FAILED.value, ExecutionStatus.CANCELLED.value)
        return events, ended and (not events or any(e["event_type"] in TERMINAL_EVENTS for e in events) or len(events) < 200)

    # ------------------------------------------------------------------ batches

    def validate(self, principal: Principal, case_ids: Sequence[int]) -> dict[str, Any]:
        if Permission.FRAUD_BATCH_EXECUTE not in permissions_for(principal.role) or self._cases.is_admin(principal):
            raise Forbidden("forbidden")
        ids = list(dict.fromkeys(case_ids))
        if not 1 <= len(ids) <= self._settings.investigation_max_batch or len(ids) != len(case_ids):
            raise InvalidInput("invalid_selection", errors=[{"loc": ["case_ids"], "code": "count",
                                                             "message": f"1-{self._settings.investigation_max_batch} distinct cases"}])  # fmt: skip
        masked = self._cases.masked_required_fields(principal.role)
        with self.engine.connect() as conn:
            rows = {r.id: r for r in conn.execute(self._cases._base().where(F.id.in_(ids), self._cases.visible(principal)))}
        eligible, skipped = [], []
        for cid in ids:
            row = rows.get(cid)
            if row is None:
                skipped.append({"case_id": cid, "case_ref": None, "label": rules.BLOCKED, "reason": "not_found", "explanation": "Case not found."})
                continue
            e = self._cases.eligibility_of(row, principal, masked)
            if e.label == rules.AGENT_EXECUTABLE:
                eligible.append(row)
            else:
                skipped.append({"case_id": cid, "case_ref": row.case_ref, "priority": row.priority} | e.out())
        eligible.sort(key=lambda r: (PRIORITY_RANK.get(r.priority, 9), r.id))
        order = [{"position": n, "case_id": r.id, "case_ref": r.case_ref, "priority": r.priority} for n, r in enumerate(eligible, start=1)]
        labels = Counter(s["label"] for s in skipped)
        return {"selected": len(ids), "eligible": len(eligible), "skipped": len(skipped), "blocked": labels.get(rules.BLOCKED, 0),
                "human_required": labels.get(rules.HUMAN_REQUIRED, 0), "awaiting_evidence": labels.get(rules.AWAITING_EVIDENCE, 0),
                "order": order, "excluded": skipped}  # fmt: skip

    def start_batch(self, principal: Principal, case_ids: Sequence[int], key: str, request: Request | None) -> dict[str, Any]:
        if not KEY.match(key):
            raise InvalidInput("invalid_idempotency_key")
        plan = self.validate(principal, case_ids)
        with self.engine.begin() as conn:
            existing = conn.execute(select(BT.id).where(BT.requested_by_user_id == principal.user_id, BT.idempotency_key == key)).first()
            if existing is not None:
                return self.get_batch(principal, int(existing.id)) | {"replayed": True}
            # serialise this user's batch starts, then refuse a second concurrent batch
            conn.execute(select(User.__table__.c.id).where(User.__table__.c.id == principal.user_id).with_for_update())
            active = conn.execute(select(BT.id).where(BT.requested_by_user_id == principal.user_id,
                                                      BT.status.in_([BatchStatus.RUNNING.value, BatchStatus.PAUSED.value]))).first()  # fmt: skip
            if active is not None:
                raise Conflict("batch_in_progress", detail="You already have a batch in progress. Wait for it, or cancel it first.", ref_id=active.id)
            if not plan["eligible"]:
                raise InvalidInput("nothing_eligible", detail="None of the selected cases can be executed by the agent.")
            now = self._clock.now()
            batch_id = int(conn.execute(insert(InvestigationBatch.__table__).values(
                requested_by_user_id=principal.user_id, idempotency_key=key, status=BatchStatus.RUNNING.value,
                total_selected=plan["selected"], eligible_count=plan["eligible"], skipped_count=plan["skipped"], pause_requested=False,
                cancel_requested=False, created_at=now, updated_at=now,
            )).inserted_primary_key[0])  # fmt: skip
            items = [{"batch_id": batch_id, "case_id": o["case_id"], "position": o["position"], "status": BatchItemStatus.PENDING.value,
                      "skip_reason": None} for o in plan["order"]]  # fmt: skip
            pos = len(items)
            for s in plan["excluded"]:
                if s["case_ref"] is None:
                    continue  # never record a case the user cannot see
                pos += 1
                items.append({"batch_id": batch_id, "case_id": s["case_id"], "position": pos, "status": BatchItemStatus.SKIPPED.value,
                              "skip_reason": s["reason"]})  # fmt: skip
            conn.execute(insert(InvestigationBatchItem.__table__), items)
            self._audit.record_in(conn, AuditEventType.BATCH_RUN, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource="investigation_batches", operation="start", record_id=str(batch_id),
                                  reason=f"started:{plan['eligible']}e:{plan['skipped']}s")  # fmt: skip
            self._notifications.notify(conn, principal.user_id, NotificationCategory.BATCH,
                                       f"Batch #{batch_id} started: {plan['eligible']} case(s) will run one at a time, {plan['skipped']} skipped.",
                                       NotificationLink.BATCH, batch_id)  # fmt: skip
        self.advance_batch(batch_id)
        return self.get_batch(principal, batch_id) | {"replayed": False}

    def _requester(self, conn: Connection, user_id: int) -> Principal | None:
        row = conn.execute(select(User.__table__.c.is_active, Role.__table__.c.code).join(Role.__table__, Role.__table__.c.id == User.__table__.c.role_id)
                           .where(User.__table__.c.id == user_id)).first()  # fmt: skip
        if row is None or not row.is_active:
            return None
        return Principal(user_id, row.code)

    def advance_batch(self, batch_id: int) -> None:
        """Queue the next pending item of a running batch (re-validated now), or finish / pause / cancel the batch."""
        with self.engine.begin() as conn:
            b = conn.execute(select(BT.id, BT.status, BT.requested_by_user_id, BT.pause_requested, BT.cancel_requested)
                             .where(BT.id == batch_id).with_for_update()).first()  # fmt: skip
            if b is None or b.status != BatchStatus.RUNNING.value:
                return
            if conn.execute(select(BI.id).where(BI.batch_id == batch_id, BI.status == BatchItemStatus.RUNNING.value)).first():
                return  # strictly sequential: the current item is still running
            now = self._clock.now()
            if b.cancel_requested:
                conn.execute(update(InvestigationBatchItem.__table__).where(BI.batch_id == batch_id, BI.status == BatchItemStatus.PENDING.value)
                             .values(status=BatchItemStatus.CANCELLED.value))  # fmt: skip
                self._close_batch(conn, b, BatchStatus.CANCELLED)
                return
            if b.pause_requested:
                conn.execute(update(InvestigationBatch.__table__).where(BT.id == batch_id).values(status=BatchStatus.PAUSED.value, updated_at=now))
                self._audit.record_in(conn, AuditEventType.BATCH_RUN, AuditOutcome.SUCCESS, actor_user_id=b.requested_by_user_id,
                                      resource="investigation_batches", operation="pause", record_id=str(batch_id), reason="paused")  # fmt: skip
                return
            principal = self._requester(conn, b.requested_by_user_id)
            masked = self._cases.masked_required_fields(principal.role) if principal else []
            for item in conn.execute(select(BI.id, BI.case_id).where(BI.batch_id == batch_id, BI.status == BatchItemStatus.PENDING.value)
                                     .order_by(BI.position)).all():  # fmt: skip
                if principal is None:
                    reason = "requester_inactive"
                else:
                    row = conn.execute(self._cases._base().where(F.id == item.case_id, self._cases.visible(principal))
                                       .with_for_update(of=FraudCase.__table__)).first()  # fmt: skip
                    e = self._cases.eligibility_of(row, principal, masked) if row is not None else None
                    reason = "not_found" if e is None else (None if e.label == rules.AGENT_EXECUTABLE else e.reason)
                    if reason is None:
                        try:
                            ex_id = self._enqueue(conn, principal, row, key=None, batch_id=batch_id, request=None)
                        except Conflict:
                            reason = "already_running"
                        else:
                            conn.execute(update(InvestigationBatchItem.__table__).where(BI.id == item.id).values(
                                status=BatchItemStatus.RUNNING.value, execution_id=ex_id))  # fmt: skip
                            conn.execute(update(InvestigationBatch.__table__).where(BT.id == batch_id).values(updated_at=now))
                            return
                conn.execute(update(InvestigationBatchItem.__table__).where(BI.id == item.id).values(
                    status=BatchItemStatus.SKIPPED.value, skip_reason=f"revalidated:{reason}"[:64]))  # fmt: skip
            self._close_batch(conn, b, BatchStatus.COMPLETED)

    def _close_batch(self, conn: Connection, b: Any, status: BatchStatus) -> None:
        now = self._clock.now()
        conn.execute(update(InvestigationBatch.__table__).where(BT.id == b.id).values(status=status.value, finished_at=now, updated_at=now))
        s = self._summary(conn, b.id)
        partial = s["failed"] > 0
        self._audit.record_in(conn, AuditEventType.BATCH_RUN, AuditOutcome.FAILURE if partial else AuditOutcome.SUCCESS,
                              actor_user_id=b.requested_by_user_id, resource="investigation_batches", operation="finish", record_id=str(b.id),
                              reason=f"{status.value}:{s['executed']}x:{s['failed']}f:{s['skipped']}s")  # fmt: skip
        verb = "was cancelled" if status is BatchStatus.CANCELLED else ("completed with failures" if partial else "completed")
        self._notifications.notify(conn, b.requested_by_user_id, NotificationCategory.BATCH,
                                   f"Batch #{b.id} {verb}: {s['executed']} executed, {s['agent_resolved']} resolved, {s['human_review']} for review, "
                                   f"{s['failed']} failed, {s['skipped']} skipped.", NotificationLink.BATCH, b.id)  # fmt: skip

    def _summary(self, conn: Connection, batch_id: int) -> dict[str, int]:
        rows = conn.execute(select(BI.status, BI.skip_reason, X.status.label("x_status"), X.outcome)
                            .outerjoin(InvestigationExecution.__table__, X.id == BI.execution_id).where(BI.batch_id == batch_id)).all()  # fmt: skip
        out = Counter()
        for r in rows:
            out["selected"] += 1
            if r.status == BatchItemStatus.SKIPPED.value:
                out["skipped"] += 1
                if r.skip_reason and r.skip_reason.split(":")[-1] in ("already_running", "terminal_status", "retry_limit", "not_assigned_to_you",
                                                                      "unassigned", "not_found", "not_permitted", "requester_inactive"):  # fmt: skip
                    out["blocked"] += 1
            elif r.status == BatchItemStatus.CANCELLED.value:
                out["cancelled"] += 1
            if r.x_status in (ExecutionStatus.COMPLETED.value, ExecutionStatus.FAILED.value):
                out["executed"] += 1
            if r.x_status == ExecutionStatus.FAILED.value:
                out["failed"] += 1
            elif r.outcome in ("agent_resolved", "human_review", "awaiting_evidence", "escalated"):
                out[r.outcome] += 1
        keys = ("selected", "executed", "agent_resolved", "human_review", "awaiting_evidence", "escalated", "failed", "blocked", "skipped", "cancelled")
        return {k: int(out.get(k, 0)) for k in keys}

    def _own_batch(self, conn: Connection, principal: Principal, batch_id: int, *, lock: bool = False) -> Any:
        q = select(BT.id, BT.status, BT.requested_by_user_id, BT.total_selected, BT.eligible_count, BT.skipped_count, BT.pause_requested,
                   BT.cancel_requested, BT.created_at, BT.updated_at, BT.finished_at).where(BT.id == batch_id)  # fmt: skip
        if not self._cases.is_admin(principal):
            q = q.where(BT.requested_by_user_id == principal.user_id)
        row = conn.execute(q.with_for_update() if lock else q).first()
        if row is None:
            raise NotFound("batch_not_found", detail="Batch not found.")
        return row

    def get_batch(self, principal: Principal, batch_id: int) -> dict[str, Any]:
        with self.engine.connect() as conn:
            b = self._own_batch(conn, principal, batch_id)
            items = [dict(r._mapping) for r in conn.execute(
                select(BI.id, BI.case_id, BI.position, BI.status, BI.skip_reason, BI.execution_id, F.case_ref, F.priority,
                       F.status.label("case_status"), X.status.label("execution_status"), X.outcome, X.current_step, X.started_at,
                       X.finished_at, X.result)
                .join(FraudCase.__table__, F.id == BI.case_id).outerjoin(InvestigationExecution.__table__, X.id == BI.execution_id)
                .where(BI.batch_id == batch_id).order_by(BI.position))]  # fmt: skip
            summary = self._summary(conn, batch_id)
        now = self._clock.now()
        for i in items:
            res = i.pop("result") or {}
            ev = res.get("evaluation") or {}
            i["duration_ms"] = int(((i["finished_at"] or now) - i["started_at"]).total_seconds() * 1000) if i["started_at"] else None
            i["risk_score"] = ev.get("risk_score")
            cov = ev.get("coverage")
            i["coverage"] = f"{cov['determined']}/{cov['total']}" if cov else None
        current = next((i for i in items if i["status"] == BatchItemStatus.RUNNING.value), None)
        done = sum(1 for i in items if i["status"] == BatchItemStatus.DONE.value)
        return dict(b._mapping) | {
            "items": items, "summary": summary, "completed": done,
            "remaining": sum(1 for i in items if i["status"] in (BatchItemStatus.PENDING.value, BatchItemStatus.RUNNING.value)),
            "current": current, "elapsed_ms": int(((b.finished_at or now) - b.created_at).total_seconds() * 1000),
            "progress": round(100 * (done + sum(1 for i in items if i["status"] in ("skipped", "cancelled"))) / max(len(items), 1)),
        }  # fmt: skip

    def batches(self, principal: Principal, limit: int = 10) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            q = select(BT.id, BT.status, BT.total_selected, BT.eligible_count, BT.skipped_count, BT.created_at, BT.finished_at)
            if not self._cases.is_admin(principal):
                q = q.where(BT.requested_by_user_id == principal.user_id)
            return [dict(r._mapping) for r in conn.execute(q.order_by(BT.id.desc()).limit(limit))]

    def control_batch(self, principal: Principal, batch_id: int, action: str, request: Request | None) -> dict[str, Any]:
        if Permission.FRAUD_BATCH_EXECUTE not in permissions_for(principal.role) or self._cases.is_admin(principal):
            raise Forbidden("forbidden")
        with self.engine.begin() as conn:
            b = self._own_batch(conn, principal, batch_id, lock=True)
            now = self._clock.now()
            if action == "cancel":
                if b.status not in (BatchStatus.RUNNING.value, BatchStatus.PAUSED.value):
                    raise Conflict("not_active", detail=f"The batch is already {b.status}.")
                conn.execute(update(InvestigationBatch.__table__).where(BT.id == batch_id).values(
                    cancel_requested=True, status=BatchStatus.RUNNING.value, updated_at=now))  # fmt: skip
            elif action == "pause":
                if b.status != BatchStatus.RUNNING.value:
                    raise Conflict("not_running", detail="Only a running batch can be paused.")
                conn.execute(update(InvestigationBatch.__table__).where(BT.id == batch_id).values(pause_requested=True, updated_at=now))
            elif action == "resume":
                if b.status != BatchStatus.PAUSED.value:
                    raise Conflict("not_paused", detail="Only a paused batch can be resumed.")
                conn.execute(update(InvestigationBatch.__table__).where(BT.id == batch_id).values(
                    pause_requested=False, status=BatchStatus.RUNNING.value, updated_at=now))  # fmt: skip
            else:
                raise InvalidInput("invalid_action")
            self._audit.record_in(conn, AuditEventType.BATCH_RUN, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource="investigation_batches", operation=action, record_id=str(batch_id),
                                  reason=f"{action}_requested")  # fmt: skip
        self.advance_batch(batch_id)  # applies at once when no item is running; otherwise after the current item
        return self.get_batch(principal, batch_id)
