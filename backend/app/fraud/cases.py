"""Investigation tickets (fraud cases): visibility, listing with eligibility, detail and timeline, claim, human
decisions, administration and the investigator overview (Task 08).

Visibility: an investigator (``fraud:work``) sees the cases assigned to them and the UNASSIGNED team queue; anyone
else's case looks like a missing one (404). An administrator (``fraud_cases:manage``) sees every case, read-only, and
can create cases from alerts, assign them and change their priority; administrators never execute or decide cases.

Values shown about alerts, customers and transactions are read through ``ProtectedDataService`` with the caller's
policy (masked, audited); the raw alert columns are used only on the server, to filter and to compute eligibility.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import datetime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, case, func, insert, or_, select, update

from app.auth.audit import AuditWriter
from app.auth.permissions import Permission, permissions_for
from app.core.clock import Clock
from app.core.config import Settings
from app.fraud import rules
from app.models.bfsi import FraudAlert
from app.models.enums import (
    AuditEventType,
    AuditOutcome,
    CaseDecision,
    ExecutionStatus,
    FraudCaseStatus,
    FraudSeverity,
    MaskingStrategy,
    NotificationCategory,
    NotificationLink,
    PrivacyOperation,
    RoleCode,
)
from app.models.fraud import FraudCase, FraudCaseEvent, FraudCaseResolution, InvestigationExecution
from app.models.identity import Role, User
from app.privacy import AccessRequest, PrivacyEngine, Principal
from app.services.notifications import NotificationService
from app.services.protected_data import DataAccessError, ProtectedDataService
from app.services.support import _clean_text
from app.services.workspace_errors import Conflict, Forbidden, InvalidInput, NotFound

F = FraudCase.__table__.c
AL = FraudAlert.__table__.c
EV = FraudCaseEvent.__table__.c
X = InvestigationExecution.__table__.c
RS = FraudCaseResolution.__table__.c
U = User.__table__.c
PRIORITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
MAX_SCAN = 2000  # cases considered when filtering on the computed eligibility label
ALERT_TYPE_LABEL = {
    "high_value": "High-value", "velocity": "Velocity", "geo_anomaly": "Geo-anomaly", "new_device": "New-device",
    "merchant_risk": "Merchant-risk", "card_testing": "Card-testing",
}  # fmt: skip


def priority_order() -> Any:
    return case({k: v for k, v in PRIORITY_RANK.items()}, value=F.priority, else_=9)


class CaseService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings, privacy: PrivacyEngine,
        protected: ProtectedDataService, notifications: NotificationService,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._settings = settings
        self._privacy = privacy
        self._protected = protected
        self._notifications = notifications

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ access helpers

    @staticmethod
    def is_admin(principal: Principal) -> bool:
        return Permission.FRAUD_CASES_MANAGE in permissions_for(principal.role)

    def visible(self, principal: Principal) -> Any:
        if self.is_admin(principal):
            return F.id.is_not(None)
        if Permission.FRAUD_WORK not in permissions_for(principal.role):
            return F.id.is_(None)  # nothing
        return or_(F.assigned_to_user_id == principal.user_id, F.assigned_to_user_id.is_(None))

    def masked_required_fields(self, role: str) -> list[str]:
        """Evidence fields the role cannot see UNMASKED (each blocks the deterministic checks)."""
        principal = Principal(0, role)
        out = []
        for resource, fields in rules.REQUIRED_FIELDS.items():
            try:
                decision = self._privacy.evaluate(principal, AccessRequest(resource=resource, operation=PrivacyOperation.READ.value))
            except Exception:  # noqa: BLE001 - fail closed: everything counts as masked
                out += [f"{resource}.{f}" for f in fields]
                continue
            for f in fields:
                fd = decision.field(f)
                if not (fd and fd.allowed and fd.strategy is MaskingStrategy.NONE):
                    out.append(f"{resource}.{f}")
        return out

    def eligibility_of(self, row: Any, principal: Principal, masked: Sequence[str]) -> rules.Eligibility:
        viewer = None if self.is_admin(principal) else principal.user_id
        return rules.eligibility(
            status=row.status, retry_count=row.retry_count, max_retries=self._settings.investigation_max_retries,
            severity=row.severity, alert_type=row.alert_type, has_transaction=row.transaction_id is not None, masked_fields=masked,
            assigned_to=row.assigned_to_user_id, viewer_id=viewer,
            can_execute=Permission.FRAUD_EXECUTE in permissions_for(principal.role),
        )  # fmt: skip

    def _base(self) -> Any:
        return (
            select(F.id, F.case_ref, F.title, F.priority, F.status, F.assigned_to_user_id, F.retry_count, F.created_at, F.updated_at,
                   F.fraud_alert_id, AL.alert_type, AL.severity, AL.transaction_id, AL.customer_id, AL.detected_at,
                   U.full_name.label("assignee_name"))
            .join(FraudAlert.__table__, AL.id == F.fraud_alert_id)
            .outerjoin(User.__table__, U.id == F.assigned_to_user_id)
        )  # fmt: skip

    def _row(self, conn: Connection, principal: Principal, case_id: int, *, lock: bool = False) -> Any:
        q = self._base().where(F.id == case_id, self.visible(principal))
        row = conn.execute(q.with_for_update(of=FraudCase.__table__) if lock else q).first()
        if row is None:
            raise NotFound("case_not_found", detail="Case not found.")
        return row

    # ------------------------------------------------------------------ display values through the policy

    def _display(self, principal: Principal, rows: Sequence[Any], request: Request | None) -> dict[str, dict[int, dict[str, Any]]]:
        """Alert, customer and transaction references for ``rows``, masked by the caller's policy."""
        out: dict[str, dict[int, dict[str, Any]]] = {"alerts": {}, "customers": {}, "transactions": {}}
        specs = (
            ("alerts", "fraud_alerts", [r.fraud_alert_id for r in rows], ["alert_ref", "alert_type", "severity", "risk_score", "status", "detected_at"]),
            ("customers", "customers", [r.customer_id for r in rows], ["customer_ref"]),
            ("transactions", "transactions", [r.transaction_id for r in rows if r.transaction_id], ["txn_ref", "amount", "occurred_at"]),
        )  # fmt: skip
        for key, resource, ids, fields in specs:
            ids = sorted(set(ids))
            if not ids:
                continue
            try:
                page = self._protected.get_many(principal, resource, ids[:100], fields=fields, http_request=request)
            except DataAccessError:
                continue
            for item in page.items:
                out[key][item["id"]] = {k: v for k, v in item.items() if k != "id"} | {"_strategies": page.fields}
        return out

    @staticmethod
    def _shape(row: Any, eligibility: rules.Eligibility, display: dict[str, dict[int, dict[str, Any]]], latest: dict[int, Any]) -> dict[str, Any]:
        alert = display["alerts"].get(row.fraud_alert_id)
        cust = display["customers"].get(row.customer_id)
        txn = display["transactions"].get(row.transaction_id) if row.transaction_id else None
        ex = latest.get(row.id)
        return {
            "id": row.id, "case_ref": row.case_ref, "title": row.title, "priority": row.priority, "status": row.status,
            "assigned_to_user_id": row.assigned_to_user_id, "assignee_name": row.assignee_name, "retry_count": row.retry_count,
            "created_at": row.created_at, "updated_at": row.updated_at, "fraud_alert_id": row.fraud_alert_id,
            "customer_id": row.customer_id, "transaction_id": row.transaction_id,
            "alert_ref": alert.get("alert_ref") if alert else None, "category": alert.get("alert_type") if alert else None,
            "customer_ref": cust.get("customer_ref") if cust else None, "txn_ref": txn.get("txn_ref") if txn else None,
            "evidence_restricted": alert is None or cust is None,
            "eligibility": eligibility.out(),
            "latest_execution": None if ex is None else {"id": ex.id, "status": ex.status, "outcome": ex.outcome, "current_step": ex.current_step,
                                                         "finished_at": ex.finished_at},
        }  # fmt: skip

    def _latest(self, conn: Connection, case_ids: Iterable[int]) -> dict[int, Any]:
        ids = list(case_ids)
        if not ids:
            return {}
        sub = select(func.max(X.id).label("id")).where(X.case_id.in_(ids)).group_by(X.case_id).subquery()
        rows = conn.execute(select(X.id, X.case_id, X.status, X.outcome, X.current_step, X.finished_at).join(sub, sub.c.id == X.id)).all()
        return {r.case_id: r for r in rows}

    # ------------------------------------------------------------------ listing

    def list(
        self, principal: Principal, *, q: str | None = None, priority: str | None = None, status: str | None = None,
        eligibility: str | None = None, assigned: str | None = None, category: str | None = None, since: datetime | None = None,
        until: datetime | None = None, limit: int = 25, offset: int = 0, request: Request | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        query = self._base().where(self.visible(principal))
        if q:
            like = "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.where(or_(func.lower(F.case_ref).like(like, escape="\\"), func.lower(F.title).like(like, escape="\\")))
        if priority:
            query = query.where(F.priority == priority)
        if status:
            query = query.where(F.status == status)
        if category:
            query = query.where(AL.alert_type == category)
        if assigned == "me":
            query = query.where(F.assigned_to_user_id == principal.user_id)
        elif assigned == "unassigned":
            query = query.where(F.assigned_to_user_id.is_(None))
        elif assigned and assigned.isdigit():
            query = query.where(F.assigned_to_user_id == int(assigned))
        if since:
            query = query.where(F.created_at >= since)
        if until:
            query = query.where(F.created_at <= until)
        query = query.order_by(priority_order(), F.updated_at.desc(), F.id.desc())
        masked = self.masked_required_fields(RoleCode.FRAUD.value if self.is_admin(principal) else principal.role)
        with self.engine.connect() as conn:
            rows = conn.execute(query.limit(MAX_SCAN)).all()
            labelled = [(r, self.eligibility_of(r, principal, masked)) for r in rows]
            counts = Counter(e.label for _, e in labelled)
            if eligibility:
                labelled = [(r, e) for r, e in labelled if e.label == eligibility]
            page = labelled[offset : offset + limit]
            latest = self._latest(conn, (r.id for r, _ in page))
        display = self._display(principal, [r for r, _ in page], request)
        return {"items": [self._shape(r, e, display, latest) for r, e in page], "limit": limit, "offset": offset,
                "has_more": offset + limit < len(labelled), "total": len(labelled), "eligibility_counts": dict(counts),
                "masked_evidence_fields": masked}  # fmt: skip

    # ------------------------------------------------------------------ detail

    def detail(self, principal: Principal, case_id: int, request: Request | None = None) -> dict[str, Any]:
        masked = self.masked_required_fields(RoleCode.FRAUD.value if self.is_admin(principal) else principal.role)
        with self.engine.connect() as conn:
            row = self._row(conn, principal, case_id)
            latest = self._latest(conn, [case_id])
            timeline = [dict(r._mapping) for r in conn.execute(
                select(EV.id, EV.occurred_at, EV.actor_user_id, EV.kind, EV.from_status, EV.to_status, EV.execution_id, EV.detail,
                       U.full_name.label("actor_name"))
                .outerjoin(User.__table__, U.id == EV.actor_user_id).where(EV.case_id == case_id).order_by(EV.id.desc()).limit(100))]  # fmt: skip
            executions = [dict(r._mapping) for r in conn.execute(
                select(X.id, X.status, X.outcome, X.workflow_version, X.attempt, X.batch_id, X.queued_at, X.started_at, X.finished_at,
                       X.error_code, X.requested_by_user_id)
                .where(X.case_id == case_id).order_by(X.id.desc()).limit(20))]  # fmt: skip
            resolutions = [dict(r._mapping) for r in conn.execute(
                select(RS.id, RS.kind, RS.outcome, RS.summary, RS.policy_refs, RS.execution_id, RS.decided_by_user_id, RS.created_at)
                .where(RS.case_id == case_id).order_by(RS.id.desc()).limit(20))]  # fmt: skip
        eligibility = self.eligibility_of(row, principal, masked)
        display = self._display(principal, [row], request)
        alert = display["alerts"].get(row.fraud_alert_id)
        txn = display["transactions"].get(row.transaction_id) if row.transaction_id else None
        out = self._shape(row, eligibility, display, latest)
        return out | {
            "alert": alert, "transaction": txn, "timeline": timeline, "executions": executions, "resolutions": resolutions,
            "masked_evidence_fields": masked,
            "can_execute": eligibility.label == rules.AGENT_EXECUTABLE,
            "can_decide": (not self.is_admin(principal) and row.assigned_to_user_id == principal.user_id
                           and row.status in (FraudCaseStatus.HUMAN_REVIEW.value, FraudCaseStatus.ESCALATED.value)
                           and Permission.FRAUD_RESOLVE in permissions_for(principal.role)),
            "can_claim": not self.is_admin(principal) and row.assigned_to_user_id is None,
        }  # fmt: skip

    # ------------------------------------------------------------------ timeline helper

    def add_event(
        self, conn: Connection, case_id: int, kind: str, *, actor: int | None, from_status: str | None = None,
        to_status: str | None = None, execution_id: int | None = None, detail: str | None = None,
    ) -> None:  # fmt: skip
        conn.execute(insert(FraudCaseEvent.__table__).values(
            case_id=case_id, occurred_at=self._clock.now(), actor_user_id=actor, kind=kind, from_status=from_status,
            to_status=to_status, execution_id=execution_id, detail=detail[:255] if detail else None,
        ))  # fmt: skip

    # ------------------------------------------------------------------ investigator actions

    def claim(self, principal: Principal, case_id: int, request: Request | None) -> dict[str, Any]:
        if self.is_admin(principal) or Permission.FRAUD_WORK not in permissions_for(principal.role):
            raise Forbidden("forbidden")
        with self.engine.begin() as conn:
            row = self._row(conn, principal, case_id, lock=True)
            if row.assigned_to_user_id is not None:
                raise Conflict("already_assigned", detail="The case is already assigned.")
            conn.execute(update(FraudCase.__table__).where(F.id == case_id).values(assigned_to_user_id=principal.user_id, updated_at=self._clock.now()))
            self.add_event(conn, case_id, "claimed", actor=principal.user_id, detail="claimed from the unassigned queue")
            self._audit.record_in(conn, AuditEventType.CASE_UPDATED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource="fraud_cases", operation="claim", record_id=str(case_id), reason="claimed")  # fmt: skip
        return self.detail(principal, case_id, request)

    def decide(self, principal: Principal, case_id: int, decision: str, note: str, request: Request | None) -> dict[str, Any]:
        if Permission.FRAUD_RESOLVE not in permissions_for(principal.role) or self.is_admin(principal):
            raise Forbidden("forbidden")
        try:
            d = CaseDecision(decision)
        except ValueError:
            raise InvalidInput("invalid_decision") from None
        clean = _clean_text(note, 500)
        if len(clean) < 10:
            raise InvalidInput("invalid_note", errors=[{"loc": ["note"], "code": "length", "message": "10-500 characters"}])
        with self.engine.begin() as conn:
            row = self._row(conn, principal, case_id, lock=True)
            if row.assigned_to_user_id != principal.user_id:
                raise Forbidden("not_assigned_to_you", detail="Only the investigator the case is assigned to can decide it.")
            if not rules.can_transition(row.status, FraudCaseStatus.CLOSED.value):
                raise Conflict("invalid_transition", detail=f"A {row.status.replace('_', ' ')} case cannot be decided.")
            now = self._clock.now()
            conn.execute(update(FraudCase.__table__).where(F.id == case_id).values(status=FraudCaseStatus.CLOSED.value, updated_at=now))
            conn.execute(insert(FraudCaseResolution.__table__).values(
                case_id=case_id, execution_id=None, kind="human", outcome=d.value, summary=f"Investigator decision: {d.value.replace('_', ' ')}. {clean}"[:1000],
                policy_refs=[], decided_by_user_id=principal.user_id, created_at=now))  # fmt: skip
            self.add_event(conn, case_id, "decision", actor=principal.user_id, from_status=row.status, to_status=FraudCaseStatus.CLOSED.value,
                           detail=d.value)  # fmt: skip
            self._audit.record_in(conn, AuditEventType.CASE_UPDATED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource="fraud_cases", operation="decide", record_id=str(case_id), reason=f"decision:{d.value}")  # fmt: skip
        return self.detail(principal, case_id, request)

    # ------------------------------------------------------------------ administration

    @staticmethod
    def _investigators(conn: Connection) -> list[int]:
        roles = [r.value for r in RoleCode if Permission.FRAUD_EXECUTE in permissions_for(r.value)]
        return [r.id for r in conn.execute(
            select(U.id).join(Role.__table__, Role.__table__.c.id == U.role_id).where(Role.__table__.c.code.in_(roles), U.is_active.is_(True)).order_by(U.id))]  # fmt: skip

    def investigators(self) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            ids = self._investigators(conn)
            return [dict(r._mapping) for r in conn.execute(select(U.id, U.full_name, U.email).where(U.id.in_(ids)).order_by(U.id))] if ids else []

    def create_from_alerts(
        self, principal: Principal, *, alert_ids: Sequence[int] | None, assign: str, confirm: bool, request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        """Create one case per alert that has none (alerts that are closed are skipped). ``assign``: "none" or
        "round_robin" (active investigators). Without ``confirm`` this only previews."""
        if not self.is_admin(principal):
            raise Forbidden("forbidden")
        with self.engine.begin() as conn:
            q = select(AL.id, AL.alert_ref, AL.alert_type, AL.severity).outerjoin(FraudCase.__table__, F.fraud_alert_id == AL.id).where(
                F.id.is_(None), AL.status != "closed")
            if alert_ids is not None:
                q = q.where(AL.id.in_(list(alert_ids)))
            alerts = conn.execute(q.order_by(AL.id).with_for_update(of=FraudAlert.__table__)).all()
            people = self._investigators(conn) if assign == "round_robin" else []
            if assign == "round_robin" and not people:
                raise InvalidInput("no_investigators", detail="No active fraud investigator exists to assign cases to.")
            if not confirm:
                return {"would_create": len(alerts), "created": 0, "investigators": len(people), "case_ids": []}
            now = self._clock.now()
            start = conn.execute(select(func.count()).select_from(FraudCase.__table__)).scalar_one()
            ids = []
            for n, a in enumerate(alerts):
                assignee = people[n % len(people)] if people else None
                cid = conn.execute(insert(FraudCase.__table__).values(
                    case_ref=f"FC-{start + n + 1:05d}", fraud_alert_id=a.id,
                    title=f"{ALERT_TYPE_LABEL.get(a.alert_type, a.alert_type)} alert {a.alert_ref}",
                    priority=a.severity, status=FraudCaseStatus.OPEN.value, assigned_to_user_id=assignee,
                    created_by_user_id=principal.user_id, retry_count=0, created_at=now, updated_at=now,
                )).inserted_primary_key[0]  # fmt: skip
                ids.append(int(cid))
                self.add_event(conn, int(cid), "created", actor=principal.user_id, to_status="open", detail=f"from alert {a.alert_ref}")
                if assignee:
                    self.add_event(conn, int(cid), "assigned", actor=principal.user_id, detail=f"assigned to user #{assignee}")
                    self._notifications.notify(conn, assignee, NotificationCategory.FRAUD_CASE,
                                               f"Fraud case FC-{start + n + 1:05d} ({a.severity}) was assigned to you.", NotificationLink.FRAUD_CASE, int(cid))  # fmt: skip
            self._audit.record_in(conn, AuditEventType.CASE_UPDATED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource="fraud_cases", operation="create", reason=f"created:{len(ids)}")  # fmt: skip
        return {"would_create": len(alerts), "created": len(ids), "investigators": len(people), "case_ids": ids}

    def administer(
        self, principal: Principal, case_id: int, *, assignee: int | None | str = "keep", priority: str | None = None, request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        if not self.is_admin(principal):
            raise Forbidden("forbidden")
        with self.engine.begin() as conn:
            row = self._row(conn, principal, case_id, lock=True)
            values: dict[str, Any] = {}
            if assignee != "keep":
                if assignee is not None and assignee not in self._investigators(conn):
                    raise InvalidInput("invalid_assignee", detail="The assignee must be an active fraud investigator.")
                if row.status in (FraudCaseStatus.QUEUED.value, FraudCaseStatus.RUNNING.value):
                    raise Conflict("case_running", detail="A case cannot be reassigned while an execution is queued or running.")
                values["assigned_to_user_id"] = assignee
            if priority is not None:
                values["priority"] = FraudSeverity(priority).value
            if not values:
                raise InvalidInput("nothing_to_change")
            values["updated_at"] = self._clock.now()
            conn.execute(update(FraudCase.__table__).where(F.id == case_id).values(**values))
            if "assigned_to_user_id" in values:
                self.add_event(conn, case_id, "assigned", actor=principal.user_id,
                               detail=f"assigned to user #{assignee}" if assignee else "returned to the unassigned queue")  # fmt: skip
                if assignee:
                    self._notifications.notify(conn, int(assignee), NotificationCategory.FRAUD_CASE,
                                               f"Fraud case {row.case_ref} ({values.get('priority', row.priority)}) was assigned to you.",
                                               NotificationLink.FRAUD_CASE, case_id)  # fmt: skip
            if "priority" in values and values["priority"] != row.priority:
                self.add_event(conn, case_id, "priority", actor=principal.user_id, detail=f"{row.priority} -> {values['priority']}")
                owner = values.get("assigned_to_user_id", row.assigned_to_user_id)
                if owner:
                    self._notifications.notify(conn, int(owner), NotificationCategory.FRAUD_CASE,
                                               f"Priority of fraud case {row.case_ref} changed from {row.priority} to {values['priority']}.",
                                               NotificationLink.FRAUD_CASE, case_id)  # fmt: skip
            self._audit.record_in(conn, AuditEventType.CASE_UPDATED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                                  actor_role=principal.role, resource="fraud_cases", operation="update", record_id=str(case_id),
                                  reason=",".join(k for k in values if k != "updated_at"))  # fmt: skip
        return self.detail(principal, case_id, request)

    # ------------------------------------------------------------------ overview

    def overview(self, principal: Principal, *, days: int = 180) -> dict[str, Any]:
        now = self._clock.now()
        k = self._settings.analyst_min_group_size
        vis = self.visible(principal)
        with self.engine.connect() as conn:
            by_status = {r.status: int(r.n) for r in conn.execute(select(F.status, func.count().label("n")).where(vis).group_by(F.status))}
            critical = conn.execute(select(func.count()).select_from(FraudCase.__table__).where(
                vis, F.priority == "critical", F.status.not_in(["agent_resolved", "closed"]))).scalar_one()  # fmt: skip
            by_priority = {r.priority: int(r.n) for r in conn.execute(
                select(F.priority, func.count().label("n")).where(vis, F.status.not_in(["agent_resolved", "closed"])).group_by(F.priority))}  # fmt: skip
            by_category = {r.alert_type: int(r.n) for r in conn.execute(
                select(AL.alert_type, func.count().label("n")).join(FraudCase.__table__, F.fraud_alert_id == AL.id).where(vis).group_by(AL.alert_type))}  # fmt: skip
            month = func.date_format(AL.detected_at, "%Y-%m")
            trend = [(r.m, int(r.n)) for r in conn.execute(
                select(month.label("m"), func.count().label("n")).join(FraudCase.__table__, F.fraud_alert_id == AL.id)
                .where(vis, AL.detected_at >= now - timedelta(days=days)).group_by(month).order_by(month))]  # fmt: skip
            outcomes = {r.outcome: int(r.n) for r in conn.execute(
                select(RS.outcome, func.count().label("n")).join(FraudCase.__table__, F.id == RS.case_id).where(vis).group_by(RS.outcome))}  # fmt: skip
            day = func.date(X.finished_at)
            exec_rows = conn.execute(
                select(day.label("d"), X.status, X.outcome, func.count().label("n")).join(FraudCase.__table__, F.id == X.case_id)
                .where(vis, X.finished_at >= now - timedelta(days=14)).group_by(day, X.status, X.outcome).order_by(day)).all()  # fmt: skip
            recent = conn.execute(self._base().where(vis).order_by(F.updated_at.desc(), F.id.desc()).limit(8)).all()
            latest = self._latest(conn, (r.id for r in recent))
        open_statuses = ("open", "queued", "running", "awaiting_evidence", "human_review", "escalated", "failed")
        executions: dict[str, dict[str, int]] = {}
        for r in exec_rows:
            bucket = executions.setdefault(str(r.d), {"succeeded": 0, "failed": 0, "human_review": 0})
            if r.status == ExecutionStatus.FAILED.value:
                bucket["failed"] += int(r.n)
            elif r.outcome in ("human_review", "escalated", "awaiting_evidence"):
                bucket["human_review"] += int(r.n)
            elif r.status == ExecutionStatus.COMPLETED.value:
                bucket["succeeded"] += int(r.n)

        def protect(points: Iterable[tuple[str, int]]) -> list[dict[str, Any]]:
            # Small-group protection: counts derived from alert data below k are withheld (shown as "< k").
            return [{"label": lbl, "value": n if n >= k else None, "suppressed": n < k} for lbl, n in points]

        masked = self.masked_required_fields(RoleCode.FRAUD.value if self.is_admin(principal) else principal.role)
        display = self._display(principal, recent, None)
        return {
            "kpis": {
                "open_cases": sum(by_status.get(s, 0) for s in open_statuses), "critical_alerts": int(critical),
                "in_progress": by_status.get("queued", 0) + by_status.get("running", 0),
                "awaiting_review": by_status.get("human_review", 0), "agent_resolved": by_status.get("agent_resolved", 0),
                "escalated": by_status.get("escalated", 0), "awaiting_evidence": by_status.get("awaiting_evidence", 0),
                "closed": by_status.get("closed", 0),
            },
            "min_group_size": k,
            "alert_trend": protect(trend),
            "by_severity": protect((p, by_priority.get(p, 0)) for p in ("critical", "high", "medium", "low")),
            "by_category": protect(sorted(by_category.items())),
            "outcomes": [{"label": o, "value": n} for o, n in sorted(outcomes.items())],
            "executions": [{"date": d} | v for d, v in sorted(executions.items())],
            "recent": [self._shape(r, self.eligibility_of(r, principal, masked), display, latest) for r in recent],
        }


__all__ = ["CaseService", "priority_order"]
