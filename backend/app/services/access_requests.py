"""Temporary access with dual approval (Task 05).

A support agent asks to see specific fields of ONE record for at most 30 minutes. The request grants
nothing until two DIFFERENT approvers (users holding ``access_requests:approve``, i.e. administrators), neither
of them the requester, have both approved it. Any rejection ends the request.

Enforcement, all on the server:

* Decisions run in one transaction that locks the request row (``SELECT ... FOR UPDATE``), so concurrent
  approvals are serialised: the second approver is recorded exactly once, and a duplicate or late decision
  gets 409. MySQL CHECK constraints (migration 0006) back the invariants up: distinct approvers, no
  self-approval, no grant without two approvals, grant length 1 s .. 30 min.
* A grant is usable only by its requester, for its resource, record and fields, while ``status='approved'``
  and ``now < expires_at`` (``active_grants``, evaluated with the server clock on every read). Expiry does
  not depend on any background job or on the browser; ``status`` is moved to ``expired`` (with a
  notification and an audit event) whenever the server next sees such a row.
* Revocation (by an approver, or by the requester) ends a grant immediately.

Stored text (the requester's reason, an approver's comment) is sanitised before it is stored.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, and_, insert, or_, select, update

from app.auth.audit import AuditWriter
from app.auth.permissions import Permission, permissions_for
from app.core.clock import Clock
from app.models.banking import CrmNote, Customer, Loan, SupportTicket, Transaction
from app.models.bfsi import Account, FraudAlert
from app.models.fraud import FraudCase
from app.models.enums import (
    AccessRequestStatus,
    ApprovalDecision,
    AuditEventType,
    AuditOutcome,
    NotificationCategory,
    NotificationLink,
    RoleCode,
)
from app.models.identity import Role, User
from app.models.support import ACCESS_RESOURCES, MAX_GRANT_MINUTES, TemporaryAccessRequest
from app.privacy import Principal
from app.privacy.catalog import CATALOG
from app.services.notifications import NotificationService
from app.services.protected_data import RESOURCES
from app.services.support import _clean_text, customer_in_scope
from app.services.workspace_errors import Conflict, Forbidden, InvalidInput, NotFound

R = TemporaryAccessRequest.__table__.c
MAX_FIELDS = 10
MIN_REASON = 10
MAX_REASON = 500
# Columns that are never worth a grant (internal keys); everything else in the catalog may be requested.
NOT_REQUESTABLE = frozenset({"id"})
_CUSTOMER_OF: dict[str, Any] = {
    "customers": Customer.__table__.c.id,
    "transactions": Transaction.__table__.c.customer_id,
    "support_tickets": SupportTicket.__table__.c.customer_id,
    "crm_notes": CrmNote.__table__.c.customer_id,
    "loans": Loan.__table__.c.customer_id,  # Task 06 (analyst)
    "accounts": Account.__table__.c.customer_id,  # Task 08 (these two were allowed by Task 07 but missing here)
    "fraud_alerts": FraudAlert.__table__.c.customer_id,
}
_TABLE_OF = {"customers": Customer.__table__, "transactions": Transaction.__table__,
             "support_tickets": SupportTicket.__table__, "crm_notes": CrmNote.__table__, "loans": Loan.__table__,
             "accounts": Account.__table__, "fraud_alerts": FraudAlert.__table__}  # fmt: skip
OUT_COLUMNS = (
    R.id, R.requester_user_id, R.resource, R.record_id, R.fields, R.reason, R.ticket_id, R.requested_minutes, R.status,
    R.requested_at, R.approver1_user_id, R.approver1_decision, R.approver1_at, R.approver2_user_id, R.approver2_decision,
    R.approver2_at, R.decision_reason, R.granted_at, R.expires_at, R.revoked_at, R.revoked_by_user_id, R.fraud_case_id,
)  # fmt: skip


def _fields_text(fields: Sequence[str]) -> str:
    text = ", ".join(fields)
    return text if len(text) <= 80 else text[:77] + "..."


class AccessRequestService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, notifications: NotificationService
    ) -> None:
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._notifications = notifications

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ requester

    def requestable(self, principal: Principal) -> list[dict[str, Any]]:
        """Datasets and fields this role may ask temporary access to (dataset permission required)."""
        perms = permissions_for(principal.role)
        out = []
        for resource in ACCESS_RESOURCES:
            if RESOURCES[resource].read_permission in perms:
                out.append({"resource": resource, "fields": [f for f in CATALOG[resource] if f not in NOT_REQUESTABLE]})
        return out

    def create(
        self, principal: Principal, *, resource: str, record_id: int, fields: Sequence[str], reason: str, minutes: int,
        ticket_id: int | None, request: Request | None, fraud_case_id: int | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        errors = []
        if resource not in ACCESS_RESOURCES or RESOURCES[resource].read_permission not in permissions_for(principal.role):
            raise Forbidden("resource_not_permitted", detail="You cannot request access to that dataset.")
        wanted = list(dict.fromkeys(fields))
        if not 1 <= len(wanted) <= MAX_FIELDS or len(wanted) != len(fields):
            errors.append({"loc": ["fields"], "code": "count", "message": f"1-{MAX_FIELDS} distinct fields"})
        elif any(f not in CATALOG[resource] or f in NOT_REQUESTABLE for f in wanted):
            errors.append({"loc": ["fields"], "code": "unknown_field", "message": "not a requestable field of this dataset"})
        clean_reason = _clean_text(reason, MAX_REASON)
        if len(clean_reason) < MIN_REASON:
            errors.append({"loc": ["reason"], "code": "length", "message": f"{MIN_REASON}-{MAX_REASON} characters"})
        if not 1 <= minutes <= MAX_GRANT_MINUTES:
            errors.append({"loc": ["minutes"], "code": "range", "message": f"1-{MAX_GRANT_MINUTES} minutes"})
        if errors:
            raise InvalidInput("invalid_access_request", errors=errors)
        now = self._clock.now()
        with self.engine.begin() as conn:
            customer_id = self._record_customer(conn, principal, resource, record_id)
            # Support agents (Task 05): the record must belong to a customer they work on (task or ticket).
            # Analysts (Task 06): the record must be inside their dataset's record scope (no assignments exist).
            needs_assignment = principal.role == RoleCode.SUPPORT.value
            if customer_id is None or (needs_assignment and not customer_in_scope(conn, principal.user_id, customer_id)):
                # Not found, outside the dataset scope, or not a customer this agent works on: all look the same.
                raise NotFound("record_not_in_scope", detail=(
                    "Record not found among the customers assigned to you." if needs_assignment else "Record not found in your data scope."))
            if ticket_id is not None:
                t = conn.execute(select(SupportTicket.__table__.c.customer_id).where(SupportTicket.__table__.c.id == ticket_id)).first()
                if t is None or t.customer_id != customer_id:
                    raise InvalidInput("invalid_ticket", detail="The related case must exist and belong to the same customer.")
            if fraud_case_id is not None:
                # Task 08: the investigator's OWN fraud case, for the same customer as the record.
                fc = conn.execute(
                    select(FraudCase.__table__.c.assigned_to_user_id, FraudAlert.__table__.c.customer_id)
                    .join(FraudAlert.__table__, FraudAlert.__table__.c.id == FraudCase.__table__.c.fraud_alert_id)
                    .where(FraudCase.__table__.c.id == fraud_case_id)
                ).first()
                if fc is None or fc.assigned_to_user_id != principal.user_id or fc.customer_id != customer_id:
                    raise InvalidInput("invalid_fraud_case", detail="The investigation case must be assigned to you and concern the same customer.")
            self._sweep(conn, now, requester_id=principal.user_id)
            open_ = conn.execute(
                select(R.id, R.fields).where(
                    R.requester_user_id == principal.user_id, R.resource == resource, R.record_id == record_id,
                    or_(R.status == AccessRequestStatus.PENDING.value,
                        and_(R.status == AccessRequestStatus.APPROVED.value, R.expires_at > now)),
                ).with_for_update()
            ).all()  # fmt: skip
            for row in open_:
                if set(row.fields) & set(wanted):
                    raise Conflict("duplicate_request", detail="You already have an open request or grant for these fields.", ref_id=row.id)
            req_id = conn.execute(
                insert(TemporaryAccessRequest.__table__).values(
                    requester_user_id=principal.user_id, resource=resource, record_id=record_id, fields=wanted,
                    reason=clean_reason, ticket_id=ticket_id, fraud_case_id=fraud_case_id, requested_minutes=minutes,
                    status=AccessRequestStatus.PENDING.value, requested_at=now, created_at=now, updated_at=now,
                )  # fmt: skip
            ).inserted_primary_key[0]
            self._audit.record_in(
                conn, AuditEventType.ACCESS_REQUESTED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                actor_role=principal.role, resource=resource, operation="request", record_id=str(req_id),
                reason=f"record:{record_id}:{len(wanted)}f:{minutes}m",
            )  # fmt: skip
            approvers = self._approver_ids(conn, exclude=principal.user_id)
            self._notifications.notify(
                conn, approvers, NotificationCategory.ACCESS_REQUEST,
                f"Temporary access request #{req_id} needs two approvals: {resource} #{record_id} ({_fields_text(wanted)}), {minutes} min.",
                NotificationLink.ACCESS_REQUEST, int(req_id),
            )  # fmt: skip
        return self.get_for_requester(principal, int(req_id))

    def _record_customer(self, conn: Connection, principal: Principal, resource: str, record_id: int) -> int | None:
        table = _TABLE_OF[resource]
        q = select(_CUSTOMER_OF[resource]).where(table.c.id == record_id)
        scope = RESOURCES[resource].scopes.get(RoleCode(principal.role))
        if scope is None:
            return None
        q = q.where(*scope(principal, table))
        return conn.execute(q).scalar()

    @staticmethod
    def _approver_ids(conn: Connection, *, exclude: int) -> list[int]:
        roles = [r.value for r in RoleCode if Permission.ACCESS_APPROVE in permissions_for(r.value)]
        rows = conn.execute(
            select(User.id).join(Role, Role.id == User.role_id).where(Role.code.in_(roles), User.is_active.is_(True), User.id != exclude)
        ).all()
        return [r.id for r in rows]

    def list_for_requester(self, principal: Principal, *, status: str | None, limit: int, offset: int) -> tuple[list[dict[str, Any]], bool]:
        now = self._clock.now()
        with self.engine.begin() as conn:
            self._sweep(conn, now, requester_id=principal.user_id)
            q = select(*OUT_COLUMNS).where(R.requester_user_id == principal.user_id)
            if status:
                q = q.where(R.status == status)
            rows = [self._out(dict(r._mapping), now) for r in conn.execute(q.order_by(R.id.desc()).limit(limit + 1).offset(offset))]
        return rows[:limit], len(rows) > limit

    def get_for_requester(self, principal: Principal, request_id: int) -> dict[str, Any]:
        now = self._clock.now()
        with self.engine.begin() as conn:
            self._sweep(conn, now, requester_id=principal.user_id)
            row = conn.execute(select(*OUT_COLUMNS).where(R.id == request_id, R.requester_user_id == principal.user_id)).first()
        if row is None:
            raise NotFound("request_not_found", detail="Access request not found.")
        return self._out(dict(row._mapping), now)

    # ------------------------------------------------------------------ grants (checked on every read)

    def active_grants(self, principal: Principal, resource: str, record_id: int) -> list[dict[str, Any]]:
        now = self._clock.now()
        with self.engine.begin() as conn:
            self._sweep(conn, now, requester_id=principal.user_id)
            rows = conn.execute(
                select(R.id, R.fields, R.granted_at, R.expires_at).where(
                    R.requester_user_id == principal.user_id, R.resource == resource, R.record_id == record_id,
                    R.status == AccessRequestStatus.APPROVED.value, R.revoked_at.is_(None), R.expires_at > now,
                )  # fmt: skip
            ).all()
        return [dict(r._mapping) for r in rows]

    # ------------------------------------------------------------------ approvers

    def list_for_approvers(self, *, status: str | None, limit: int, offset: int) -> tuple[list[dict[str, Any]], bool]:
        now = self._clock.now()
        U = User.__table__.c
        with self.engine.begin() as conn:
            self._sweep(conn, now)
            q = select(*OUT_COLUMNS, U.email.label("requester_email"), U.full_name.label("requester_name")).join(
                User.__table__, U.id == R.requester_user_id
            )
            if status:
                q = q.where(R.status == status)
            rows = [self._out(dict(r._mapping), now) for r in conn.execute(q.order_by(R.id.desc()).limit(limit + 1).offset(offset))]
        return rows[:limit], len(rows) > limit

    def decide(
        self, approver: Principal, request_id: int, decision: ApprovalDecision, comment: str | None, request: Request | None
    ) -> dict[str, Any]:
        now = self._clock.now()
        clean_comment = _clean_text(comment, 255) if comment else None
        with self.engine.begin() as conn:
            self._sweep(conn, now)
            row = conn.execute(select(*OUT_COLUMNS).where(R.id == request_id).with_for_update()).first()
            if row is None:
                raise NotFound("request_not_found", detail="Access request not found.")

            def deny(reason: str, exc: Exception) -> Exception:
                self._audit.record(
                    AuditEventType.ACCESS_DECIDED, AuditOutcome.DENIED, request=request, actor_user_id=approver.user_id,
                    actor_role=approver.role, target_user_id=row.requester_user_id, resource=row.resource, operation="decide",
                    record_id=str(request_id), reason=reason,
                )  # fmt: skip
                return exc

            if row.requester_user_id == approver.user_id:
                raise deny("self_approval", Forbidden("self_approval", detail="You cannot decide on your own request."))
            if row.status != AccessRequestStatus.PENDING.value:
                raise deny(f"not_pending:{row.status}", Conflict("not_pending", detail=f"This request is already {row.status}."))
            if row.approver1_user_id == approver.user_id:
                raise deny("duplicate_approver", Conflict("duplicate_approver", detail="You have already decided on this request. A second, different approver is required."))

            slot = "approver1" if row.approver1_user_id is None else "approver2"
            values: dict[str, Any] = {
                f"{slot}_user_id": approver.user_id, f"{slot}_decision": decision.value, f"{slot}_at": now, "updated_at": now,
            }
            if clean_comment:
                values["decision_reason"] = clean_comment
            if decision is ApprovalDecision.REJECT:
                values["status"] = AccessRequestStatus.REJECTED.value
                message = f"Access request #{request_id} was rejected. No access was granted."
                reason = f"reject:{slot}"
            elif slot == "approver1":
                message = f"Access request #{request_id}: first approval recorded. A second, different approver is still required."
                reason = "approve:1of2"
            else:
                expires = now + timedelta(minutes=min(row.requested_minutes, MAX_GRANT_MINUTES))
                values |= {"status": AccessRequestStatus.APPROVED.value, "granted_at": now, "expires_at": expires}
                message = (f"Access request #{request_id} approved by two approvers: {row.resource} #{row.record_id} "
                           f"until {expires:%H:%M} UTC.")  # fmt: skip
                reason = "approve:2of2:granted"
            result = conn.execute(
                update(TemporaryAccessRequest.__table__)
                .where(R.id == request_id, R.status == AccessRequestStatus.PENDING.value)
                .values(**values)
            )
            if result.rowcount != 1:  # defensive: the row lock makes this unreachable
                raise Conflict("not_pending", detail="This request changed while you were deciding.")
            self._audit.record_in(
                conn, AuditEventType.ACCESS_DECIDED, AuditOutcome.SUCCESS, request=request, actor_user_id=approver.user_id,
                actor_role=approver.role, target_user_id=row.requester_user_id, resource=row.resource, operation="decide",
                record_id=str(request_id), reason=reason,
            )  # fmt: skip
            self._notifications.notify(
                conn, row.requester_user_id, NotificationCategory.ACCESS_DECISION, message,
                NotificationLink.ACCESS_REQUEST, request_id,
            )  # fmt: skip
            out = conn.execute(select(*OUT_COLUMNS).where(R.id == request_id)).first()
        return self._out(dict(out._mapping), now)

    def revoke(self, actor: Principal, request_id: int, *, as_approver: bool, request: Request | None) -> dict[str, Any]:
        now = self._clock.now()
        with self.engine.begin() as conn:
            self._sweep(conn, now)
            row = conn.execute(select(*OUT_COLUMNS).where(R.id == request_id).with_for_update()).first()
            if row is None or (not as_approver and row.requester_user_id != actor.user_id):
                raise NotFound("request_not_found", detail="Access request not found.")
            active = row.status == AccessRequestStatus.PENDING.value or (
                row.status == AccessRequestStatus.APPROVED.value and row.expires_at is not None and row.expires_at > now
            )
            if not active:
                raise Conflict("not_active", detail=f"This request is already {row.status}.")
            conn.execute(
                update(TemporaryAccessRequest.__table__).where(R.id == request_id).values(
                    status=AccessRequestStatus.REVOKED.value, revoked_at=now, revoked_by_user_id=actor.user_id, updated_at=now
                )
            )
            self._audit.record_in(
                conn, AuditEventType.ACCESS_REVOKED, AuditOutcome.SUCCESS, request=request, actor_user_id=actor.user_id,
                actor_role=actor.role, target_user_id=row.requester_user_id, resource=row.resource, operation="revoke",
                record_id=str(request_id), reason="by_approver" if as_approver else "by_requester",
            )  # fmt: skip
            if as_approver:
                self._notifications.notify(
                    conn, row.requester_user_id, NotificationCategory.ACCESS_EXPIRED,
                    f"Access request #{request_id} was revoked by an approver. Access has ended.",
                    NotificationLink.ACCESS_REQUEST, request_id,
                )  # fmt: skip
            out = conn.execute(select(*OUT_COLUMNS).where(R.id == request_id)).first()
        return self._out(dict(out._mapping), now)

    # ------------------------------------------------------------------ internals

    def _sweep(self, conn: Connection, now: datetime, *, requester_id: int | None = None) -> None:
        """Mark grants past ``expires_at`` as expired (notify + audit once). Enforcement never waits for this."""
        q = select(R.id, R.requester_user_id, R.resource, R.record_id).where(
            R.status == AccessRequestStatus.APPROVED.value, R.expires_at <= now
        )
        if requester_id is not None:
            q = q.where(R.requester_user_id == requester_id)
        for row in conn.execute(q.with_for_update()).all():
            conn.execute(
                update(TemporaryAccessRequest.__table__)
                .where(R.id == row.id, R.status == AccessRequestStatus.APPROVED.value)
                .values(status=AccessRequestStatus.EXPIRED.value, updated_at=now)
            )
            self._audit.record_in(
                conn, AuditEventType.ACCESS_EXPIRED, AuditOutcome.SUCCESS, target_user_id=row.requester_user_id,
                resource=row.resource, operation="expire", record_id=str(row.id), reason="expired",
            )  # fmt: skip
            self._notifications.notify(
                conn, row.requester_user_id, NotificationCategory.ACCESS_EXPIRED,
                f"Temporary access #{row.id} to {row.resource} #{row.record_id} has expired.",
                NotificationLink.ACCESS_REQUEST, row.id,
            )  # fmt: skip

    @staticmethod
    def _out(row: dict[str, Any], now: datetime) -> dict[str, Any]:
        approvals = sum(1 for k in ("approver1_decision", "approver2_decision") if row.get(k) == ApprovalDecision.APPROVE.value)
        active = row["status"] == AccessRequestStatus.APPROVED.value and row["expires_at"] is not None and row["expires_at"] > now
        row["approvals"] = approvals
        row["active"] = active
        row["seconds_remaining"] = int((row["expires_at"] - now).total_seconds()) if active else 0
        return row
