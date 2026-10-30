"""Customer Support workspace: assignments, notes, follow-ups, overview and the agent's own activity (Task 05).

Ownership: every task operation is limited to tasks assigned to the calling agent. Another agent's task
looks exactly like a missing one (404), so ids cannot be probed.

Personal data: this service stores none of its own. Customer details shown next to a task (reference,
name, contact) are read through ``ProtectedDataService`` (dataset permission, record scope, field policy,
masking, audit), so a support agent sees exactly what the administrator's policy allows, or nothing. Notes
are rows of the existing ``crm_notes`` table, so their text is returned only through the policy for
``crm_notes.note_text`` (``sanitize`` / ``redact`` / ...). Task titles are sanitised before they are stored.

Assignment scope (``customer_in_scope``): the customers an agent is working on, i.e. those with a task
assigned to them or a support ticket assigned to them. Blind checks and temporary access requests are
limited to this scope (stricter than the dataset's read scope).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, String, case, exists, func, insert, or_, select, type_coerce, update

from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.models.banking import CrmNote, Customer, SupportTicket
from app.models.enums import (
    AccessRequestStatus,
    AuditEventType,
    AuditOutcome,
    MaskingStrategy,
    NotificationCategory,
    NotificationLink,
    PrivacyOperation,
    RoleCode,
    SupportTaskStatus,
    SupportTaskType,
    TicketPriority,
)
from app.models.identity import Role, User
from app.models.security import AuditEvent
from app.models.support import SupportTask, SupportTaskNote, TemporaryAccessRequest
from app.privacy import AccessRequest, PrivacyEngine, Principal
from app.privacy.detection import sanitize
from app.services.notifications import NotificationService
from app.services.protected_data import DataAccessError, ProtectedDataService
from app.services.workspace_errors import Conflict, InvalidInput, NotFound

T = SupportTask.__table__.c
TN = SupportTaskNote.__table__.c
NOTES = CrmNote.__table__.c
A = AuditEvent.__table__.c

CUSTOMER_FIELDS = ("customer_ref", "full_name", "phone", "email")
MAX_NOTE_LENGTH = 2000
MAX_FOLLOW_UP_DAYS = 180
QUEUE_SIZE = 8
PRIORITY_RANK = {"urgent": 0, "high": 1, "medium": 2, "low": 3}
OPEN = (SupportTaskStatus.NEW.value, SupportTaskStatus.PENDING.value, SupportTaskStatus.IN_PROGRESS.value)
FILTERS = ("all", "call", "email", "follow_up", "new", "completed")
SORTS = ("due", "priority", "updated")


def naive_utc(value: datetime) -> datetime:
    """The database stores naive UTC; accept aware datetimes (converted) and naive ones (taken as UTC)."""
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(microsecond=0)


def _clean_text(text: str, max_length: int) -> str:
    """Strip, bound and sanitise operator-written text before it is stored (identifiers -> placeholders)."""
    value = " ".join(text.split())[:max_length]
    return sanitize(value)[:max_length] if value else value


def customer_in_scope(conn: Connection, user_id: int, customer_id: int) -> bool:
    task = exists().where(T.assigned_to_user_id == user_id, T.customer_id == customer_id)
    ticket = exists().where(
        SupportTicket.__table__.c.assigned_to_user_id == user_id, SupportTicket.__table__.c.customer_id == customer_id
    )
    return bool(conn.execute(select(or_(task, ticket))).scalar())


class SupportService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, protected: ProtectedDataService,
        privacy: PrivacyEngine, notifications: NotificationService,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._protected = protected
        self._privacy = privacy
        self._notifications = notifications

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ customer labels (through the engine)

    def customer_cards(
        self, principal: Principal, customer_ids: Sequence[int], request: Request | None
    ) -> tuple[dict[int, dict[str, Any]], str | None]:
        """Masked customer reference/name/contact for each id, or ({}, reason) when the policy gives nothing."""
        ids = sorted(set(customer_ids))
        if not ids:
            return {}, None
        try:
            page = self._protected.get_many(principal, "customers", ids, fields=CUSTOMER_FIELDS, http_request=request)
        except DataAccessError as exc:
            return {}, exc.reason
        cards = {}
        for rec in page.items:
            if "id" in rec:
                cards[int(rec["id"])] = {
                    "ref": rec.get("customer_ref"), "name": rec.get("full_name"), "phone": rec.get("phone"),
                    "email": rec.get("email"), "strategies": {k: v for k, v in page.fields.items() if k in CUSTOMER_FIELDS},
                }  # fmt: skip
        return cards, None

    def _ref_searchable(self, principal: Principal) -> bool:
        """Searching tasks by customer reference is allowed only if the agent may see references unmasked."""
        decision = self._privacy.evaluate(
            principal, AccessRequest(resource="customers", operation=PrivacyOperation.READ.value, fields=("customer_ref",))
        )
        fd = decision.field("customer_ref")
        return bool(fd and fd.allowed and fd.strategy is MaskingStrategy.NONE)

    # ------------------------------------------------------------------ tasks

    def _task_rows(self, conn: Connection, query) -> list[dict[str, Any]]:  # noqa: ANN001
        note_count = select(func.count()).where(TN.task_id == T.id).scalar_subquery()
        rows = conn.execute(query.add_columns(note_count.label("note_count"))).all()
        return [dict(r._mapping) for r in rows]

    @staticmethod
    def _base_task_query():  # noqa: ANN205
        return select(
            T.id, T.customer_id, T.ticket_id, T.parent_task_id, T.task_type, T.status, T.priority, T.title, T.due_at,
            T.completed_at, T.created_at, T.updated_at,
        )  # fmt: skip

    def _attach_customers(self, principal: Principal, rows: list[dict[str, Any]], request: Request | None) -> None:
        cards, reason = self.customer_cards(principal, [r["customer_id"] for r in rows], request)
        for r in rows:
            r["customer"] = cards.get(r["customer_id"])
            r["customer_restricted_reason"] = None if r["customer"] else (reason or "not_visible")

    def list_tasks(
        self, principal: Principal, *, day: date | None, q: str | None, filter_: str, sort: str, limit: int, offset: int,
        request: Request | None,
    ) -> tuple[list[dict[str, Any]], bool]:  # fmt: skip
        if filter_ not in FILTERS or sort not in SORTS:
            raise InvalidInput("invalid_filter")
        query = self._base_task_query().where(T.assigned_to_user_id == principal.user_id)
        if filter_ == "completed":
            query = query.where(T.status == SupportTaskStatus.COMPLETED.value)
        elif filter_ == "new":
            query = query.where(T.status == SupportTaskStatus.NEW.value)
        else:
            query = query.where(T.status.in_(OPEN))
            if filter_ != "all":
                query = query.where(T.task_type == filter_)
        if day is not None:
            start = datetime.combine(day, time.min)
            query = query.where(T.due_at >= start, T.due_at < start + timedelta(days=1))
        if q:
            term = q.strip()
            like = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions = [T.title.like(like, escape="\\")]
            digits = term.upper().removeprefix("T-")
            if digits.isdigit() and len(digits) <= 18:
                conditions.append(T.id == int(digits))
            if self._ref_searchable(principal):
                ref = select(Customer.__table__.c.id).where(Customer.__table__.c.customer_ref == term)
                conditions.append(T.customer_id.in_(ref))
            query = query.where(or_(*conditions))
        if sort == "priority":
            rank = case(PRIORITY_RANK, value=T.priority, else_=9)
            query = query.order_by(rank, T.due_at, T.id)
        elif sort == "updated":
            query = query.order_by(T.updated_at.desc(), T.id.desc())
        else:
            query = query.order_by(T.due_at, T.id)
        with self.engine.connect() as conn:
            rows = self._task_rows(conn, query.limit(limit + 1).offset(offset))
        more = len(rows) > limit
        rows = rows[:limit]
        self._attach_customers(principal, rows, request)
        return rows, more

    def _own_task(self, conn: Connection, principal: Principal, task_id: int, *, lock: bool = False) -> Any:
        q = select(T.id, T.customer_id, T.status, T.priority, T.ticket_id).where(
            T.id == task_id, T.assigned_to_user_id == principal.user_id
        )
        row = conn.execute(q.with_for_update() if lock else q).first()
        if row is None:
            raise NotFound("task_not_found", detail="Task not found.")
        return row

    def task_detail(self, principal: Principal, task_id: int, request: Request | None) -> dict[str, Any]:
        with self.engine.connect() as conn:
            self._own_task(conn, principal, task_id)
            rows = self._task_rows(conn, self._base_task_query().where(T.id == task_id))
            task = rows[0]
            notes_meta = conn.execute(
                select(NOTES.id, NOTES.author_user_id, NOTES.created_at, TN.task_id)
                .select_from(CrmNote.__table__.outerjoin(SupportTaskNote.__table__, TN.note_id == NOTES.id))
                .where(NOTES.customer_id == task["customer_id"])
                .order_by(NOTES.id.desc())
                .limit(100)
            ).all()
        self._attach_customers(principal, [task], request)
        task["ticket"], task["ticket_restricted_reason"] = None, None
        if task["ticket_id"] is not None:
            try:
                rec = self._protected.get(principal, "support_tickets", task["ticket_id"], http_request=request)
                task["ticket"] = rec.item
            except DataAccessError as exc:
                task["ticket_restricted_reason"] = exc.reason
        texts, notes_reason = self._note_texts(principal, task["customer_id"], request) if notes_meta else ({}, None)
        task["notes"] = [
            {
                "id": n.id, "created_at": n.created_at, "task_id": n.task_id, "by_me": n.author_user_id == principal.user_id,
                "author_user_id": n.author_user_id, "text": texts.get(n.id),
                "text_restricted_reason": None if n.id in texts else (notes_reason or "not_visible"),
            }  # fmt: skip
            for n in notes_meta
        ]
        return task

    def _note_texts(self, principal: Principal, customer_id: int, request: Request | None) -> tuple[dict[int, str], str | None]:
        try:
            page = self._protected.search(
                principal, "crm_notes", field="customer_id", value=customer_id, limit=100, http_request=request
            )
        except DataAccessError as exc:
            return {}, exc.reason
        return {int(r["id"]): r["note_text"] for r in page.items if "id" in r and "note_text" in r}, None

    def add_note(self, principal: Principal, task_id: int, text: str, request: Request | None) -> dict[str, Any]:
        body = text.strip()
        if not body or len(body) > MAX_NOTE_LENGTH:
            raise InvalidInput("invalid_note", errors=[{"loc": ["text"], "code": "length", "message": f"1-{MAX_NOTE_LENGTH} characters"}])
        now = self._clock.now()
        with self.engine.begin() as conn:
            task = self._own_task(conn, principal, task_id, lock=True)
            # The note text is stored as written (crm_notes.note_text is classified HIGH and is only ever returned
            # through the privacy policy). Adding a note never changes the task's status.
            note_id = conn.execute(
                insert(CrmNote.__table__).values(
                    customer_id=task.customer_id, author_user_id=principal.user_id, note_text=body, created_at=now, updated_at=now
                )
            ).inserted_primary_key[0]
            conn.execute(insert(SupportTaskNote.__table__).values(task_id=task_id, note_id=note_id))
            conn.execute(update(SupportTask.__table__).where(T.id == task_id).values(updated_at=now))
            self._audit.record_in(
                conn, AuditEventType.NOTE_ADDED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                actor_role=principal.role, resource="crm_notes", operation="create", record_id=str(note_id), reason=f"task:{task_id}",
            )  # fmt: skip
        return {"id": int(note_id), "task_id": task_id, "created_at": now}

    def set_status(self, principal: Principal, task_id: int, status: SupportTaskStatus, request: Request | None) -> None:
        if status is SupportTaskStatus.NEW:
            raise InvalidInput("invalid_status")
        now = self._clock.now()
        with self.engine.begin() as conn:
            task = self._own_task(conn, principal, task_id, lock=True)
            if task.status == SupportTaskStatus.COMPLETED.value:
                raise Conflict("task_completed", detail="This task is already completed.")
            values: dict[str, Any] = {"status": status.value, "updated_at": now}
            if status is SupportTaskStatus.COMPLETED:
                values["completed_at"] = now
            conn.execute(update(SupportTask.__table__).where(T.id == task_id).values(**values))
            self._audit.record_in(
                conn, AuditEventType.TASK_UPDATED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                actor_role=principal.role, resource="support_tasks", operation="update", record_id=str(task_id), reason=status.value,
            )  # fmt: skip

    def schedule_follow_up(
        self, principal: Principal, task_id: int, *, due_at: datetime, title: str | None, priority: TicketPriority | None,
        request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        now = self._clock.now()
        due = naive_utc(due_at)
        if due <= now or due > now + timedelta(days=MAX_FOLLOW_UP_DAYS):
            raise InvalidInput("invalid_due_at", errors=[{"loc": ["due_at"], "code": "range", "message": f"must be in the next {MAX_FOLLOW_UP_DAYS} days"}])
        clean_title = _clean_text(title or "Follow-up", 200) or "Follow-up"
        with self.engine.begin() as conn:
            parent = self._own_task(conn, principal, task_id, lock=True)
            new_id = conn.execute(
                insert(SupportTask.__table__).values(
                    customer_id=parent.customer_id, assigned_to_user_id=principal.user_id, ticket_id=parent.ticket_id,
                    parent_task_id=task_id, task_type=SupportTaskType.FOLLOW_UP.value, status=SupportTaskStatus.NEW.value,
                    priority=(priority.value if priority else parent.priority), title=clean_title, due_at=due,
                    created_by_user_id=principal.user_id, created_at=now, updated_at=now,
                )  # fmt: skip
            ).inserted_primary_key[0]
            self._audit.record_in(
                conn, AuditEventType.FOLLOWUP_SCHEDULED, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                actor_role=principal.role, resource="support_tasks", operation="create", record_id=str(new_id), reason=f"from:{task_id}",
            )  # fmt: skip
        return {"id": int(new_id), "due_at": due, "parent_task_id": task_id}

    # ------------------------------------------------------------------ overview & activity

    def overview(self, principal: Principal, request: Request | None) -> dict[str, Any]:
        now = self._clock.now()
        start = datetime.combine(now.date(), time.min)
        end = start + timedelta(days=1)
        mine = T.assigned_to_user_id == principal.user_id
        R = TemporaryAccessRequest.__table__.c
        with self.engine.connect() as conn:
            count = lambda *cond: int(conn.execute(select(func.count()).select_from(SupportTask.__table__).where(mine, *cond)).scalar_one())  # noqa: E731
            metrics = {
                "assigned_today": count(T.due_at >= start, T.due_at < end),
                "follow_ups_pending": count(T.task_type == SupportTaskType.FOLLOW_UP.value, T.status.in_(OPEN)),
                "new_cases": count(T.status == SupportTaskStatus.NEW.value),
                "open_tasks": count(T.status.in_(OPEN)),
                "overdue": count(T.status.in_(OPEN), T.due_at < now),
                "access_requests": int(conn.execute(
                    select(func.count()).where(R.requester_user_id == principal.user_id, R.status == AccessRequestStatus.PENDING.value)
                ).scalar_one()),
            }  # fmt: skip
            queue = self._task_rows(
                conn, self._base_task_query().where(mine, T.status.in_(OPEN)).order_by(T.due_at, T.id).limit(QUEUE_SIZE)
            )
        self._attach_customers(principal, queue, request)
        recent = self._notifications.list(principal.user_id, unread_only=False, limit=5, before_id=None)
        return {"metrics": metrics, "queue": queue, "notifications": recent["items"], "unread_count": recent["unread_count"],
                "as_of": now, "day_start": start}  # fmt: skip

    def activity(
        self, principal: Principal, *, q: str | None, outcome: str | None, limit: int, before_id: int | None
    ) -> tuple[list[dict[str, Any]], int | None]:
        query = select(A.id, A.occurred_at, A.event_type, A.outcome, A.resource, A.operation, A.record_id, A.reason, A.request_id).where(
            A.actor_user_id == principal.user_id
        )
        if outcome:
            query = query.where(A.outcome == outcome)
        if q:
            term = q.strip().lower()
            like = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            # type_coerce: compare the stored text; the Enum type would reject a LIKE pattern as an unknown value.
            event_type = type_coerce(A.event_type, String)
            query = query.where(or_(event_type.like(like, escape="\\"), A.resource.like(like, escape="\\"), A.record_id == term))
        if before_id is not None:
            query = query.where(A.id < before_id)
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(query.order_by(A.id.desc()).limit(limit + 1))]
        more = len(rows) > limit
        rows = rows[:limit]
        return rows, (rows[-1]["id"] if more and rows else None)

    # ------------------------------------------------------------------ administrator: assign work

    def assign_task(
        self, admin: Principal, *, assignee_user_id: int, customer_id: int, task_type: SupportTaskType, priority: TicketPriority,
        title: str, due_at: datetime, ticket_id: int | None, request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        now = self._clock.now()
        due = naive_utc(due_at)
        if due < now - timedelta(days=1) or due > now + timedelta(days=365):
            raise InvalidInput("invalid_due_at", errors=[{"loc": ["due_at"], "code": "range", "message": "within the next year"}])
        clean_title = _clean_text(title, 200)
        if not clean_title:
            raise InvalidInput("invalid_title", errors=[{"loc": ["title"], "code": "required", "message": "required"}])
        with self.engine.begin() as conn:
            assignee = conn.execute(
                select(User.id, User.is_active, Role.code).join(Role, Role.id == User.role_id).where(User.id == assignee_user_id)
            ).first()
            if assignee is None or assignee.code != RoleCode.SUPPORT.value or not assignee.is_active:
                raise InvalidInput("invalid_assignee", detail="The assignee must be an active Customer Support Agent.")
            if conn.execute(select(Customer.__table__.c.id).where(Customer.__table__.c.id == customer_id)).first() is None:
                raise InvalidInput("unknown_customer", detail="No customer with that id.")
            if ticket_id is not None:
                ticket = conn.execute(
                    select(SupportTicket.__table__.c.customer_id).where(SupportTicket.__table__.c.id == ticket_id)
                ).first()
                if ticket is None or ticket.customer_id != customer_id:
                    raise InvalidInput("invalid_ticket", detail="The ticket must exist and belong to the same customer.")
            task_id = conn.execute(
                insert(SupportTask.__table__).values(
                    customer_id=customer_id, assigned_to_user_id=assignee_user_id, ticket_id=ticket_id, task_type=task_type.value,
                    status=SupportTaskStatus.NEW.value, priority=priority.value, title=clean_title, due_at=due,
                    created_by_user_id=admin.user_id, created_at=now, updated_at=now,
                )  # fmt: skip
            ).inserted_primary_key[0]
            self._audit.record_in(
                conn, AuditEventType.TASK_ASSIGNED, AuditOutcome.SUCCESS, request=request, actor_user_id=admin.user_id,
                actor_role=admin.role, target_user_id=assignee_user_id, resource="support_tasks", operation="create",
                record_id=str(task_id), reason=task_type.value,
            )  # fmt: skip
            self._notifications.notify(
                conn, assignee_user_id, NotificationCategory.ASSIGNMENT,
                f"New {task_type.value.replace('_', ' ')} task T-{task_id} assigned to you (customer #{customer_id}, {priority.value} priority).",
                NotificationLink.TASK, int(task_id),
            )  # fmt: skip
        return {"id": int(task_id)}

    def admin_list_tasks(
        self, *, assignee_user_id: int | None, status: str | None, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], bool]:
        query = select(
            T.id, T.customer_id, T.assigned_to_user_id, T.ticket_id, T.task_type, T.status, T.priority, T.title, T.due_at,
            T.completed_at, T.created_at,
        )  # fmt: skip
        if assignee_user_id is not None:
            query = query.where(T.assigned_to_user_id == assignee_user_id)
        if status is not None:
            query = query.where(T.status == status)
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(query.order_by(T.id.desc()).limit(limit + 1).offset(offset))]
        return rows[:limit], len(rows) > limit
