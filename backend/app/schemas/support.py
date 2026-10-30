"""Request and response models for the Customer Support workspace, notifications and approvals (Task 05).

Requests forbid unknown fields (``extra="forbid"``): a client cannot send a role, user id, permission or
policy. Responses are explicit allowlists; customer values in them have already been masked by the privacy
engine (``Any`` typed fields carry those masked values unchanged).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.enums import AccessRequestStatus, ApprovalDecision, SupportTaskStatus, SupportTaskType, TicketPriority
from app.models.support import MAX_GRANT_MINUTES
from app.privacy.policy import IDENTIFIER_PATTERN

MAX_ID = 2**63 - 1
Id = Annotated[int, Field(ge=1, le=MAX_ID)]
Ident = Annotated[str, StringConstraints(pattern=IDENTIFIER_PATTERN, max_length=64)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


# ---------------------------------------------------------------- tasks


class CustomerCard(BaseModel):
    ref: Any = None
    name: Any = None
    phone: Any = None
    email: Any = None
    strategies: dict[str, str] = {}


class TaskOut(BaseModel):
    id: int
    customer_id: int
    customer: CustomerCard | None
    customer_restricted_reason: str | None
    ticket_id: int | None
    parent_task_id: int | None
    task_type: str
    status: str
    priority: str
    title: str
    due_at: datetime
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    note_count: int


class TaskPage(BaseModel):
    items: list[TaskOut]
    limit: int
    offset: int
    has_more: bool


class NoteOut(BaseModel):
    id: int
    created_at: datetime
    task_id: int | None
    by_me: bool
    author_user_id: int | None
    text: Any = None
    text_restricted_reason: str | None


class TaskDetailOut(TaskOut):
    ticket: dict[str, Any] | None
    ticket_restricted_reason: str | None
    notes: list[NoteOut]


class TaskQuery(_In):
    day: date | None = None
    q: Annotated[str, StringConstraints(max_length=64)] | None = None
    filter: Literal["all", "call", "email", "follow_up", "new", "completed"] = "all"
    sort: Literal["due", "priority", "updated"] = "due"
    limit: int = Field(25, ge=1, le=50)
    offset: int = Field(0, ge=0, le=10_000)


class NoteIn(_In):
    text: str = Field(min_length=1, max_length=2000)


class NoteCreated(BaseModel):
    id: int
    task_id: int
    created_at: datetime


class StatusIn(_In):
    status: Literal["pending", "in_progress"]


class FollowUpIn(_In):
    due_at: datetime
    title: Annotated[str, StringConstraints(max_length=200)] | None = None
    priority: TicketPriority | None = None


class FollowUpOut(BaseModel):
    id: int
    due_at: datetime
    parent_task_id: int


class Metrics(BaseModel):
    assigned_today: int
    follow_ups_pending: int
    new_cases: int
    open_tasks: int
    overdue: int
    access_requests: int


class NotificationOut(BaseModel):
    id: int
    category: str
    message: str
    link_type: str
    link_id: int | None
    created_at: datetime
    read_at: datetime | None


class OverviewOut(BaseModel):
    metrics: Metrics
    queue: list[TaskOut]
    notifications: list[NotificationOut]
    unread_count: int
    as_of: datetime
    day_start: datetime


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    unread_count: int
    has_more: bool


class ActivityOut(BaseModel):
    id: int
    occurred_at: datetime
    event_type: str
    outcome: str
    resource: str | None
    operation: str | None
    record_id: str | None
    reason: str | None
    request_id: str | None


class ActivityPage(BaseModel):
    items: list[ActivityOut]
    next_before_id: int | None


class ActivityQuery(_In):
    q: Annotated[str, StringConstraints(max_length=64)] | None = None
    outcome: Literal["success", "denied", "failure"] | None = None
    limit: int = Field(50, ge=1, le=200)
    before_id: Id | None = None


# ---------------------------------------------------------------- records


class ColumnOut(BaseModel):
    field: str
    kind: str
    sensitivity: str | None
    allowed: bool
    strategy: str | None
    searchable: bool


class TableOut(BaseModel):
    name: str
    label: str
    columns: list[ColumnOut]
    visible_columns: int


class SourceOut(BaseModel):
    id: str
    label: str
    description: str
    synthetic: bool
    tables: list[TableOut]


class RecordQuery(_In):
    source: Ident
    table: Ident
    field: Ident | None = None
    value: Annotated[str, StringConstraints(max_length=255)] | None = None
    sort: Ident | None = None
    order: Literal["asc", "desc"] = "asc"
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)


class RecordPage(BaseModel):
    source: str
    table: str
    columns: list[str]
    strategies: dict[str, str]
    items: list[dict[str, Any]]
    limit: int
    offset: int
    has_more: bool


class FieldExplanation(BaseModel):
    field: str
    kind: str
    sensitivity: str | None
    allowed: bool
    strategy: str | None
    reveal_first: int | None
    reveal_last: int | None
    reason: str
    rule_id: int | None
    explanation: str
    classification: str
    searchable: bool


class GrantOut(BaseModel):
    id: int
    fields: list[str]
    expires_at: datetime


class RecordDetailOut(BaseModel):
    source: str
    table: str
    record_id: int
    item: dict[str, Any]
    strategies: dict[str, str]
    fields: list[FieldExplanation]
    granted: dict[str, Any]
    grants: list[GrantOut]
    related: dict[str, Any]
    customer_id: int | None
    assigned_to_me: bool


class MaskingOut(BaseModel):
    table: str
    fields: list[FieldExplanation]


# ---------------------------------------------------------------- blind checks


class BlindRuleOut(BaseModel):
    id: str
    version: int
    name: str
    description: str
    resource: str
    input: str | None
    input_label: str | None


class BlindCheckIn(_In):
    rule_id: Ident
    customer_id: Id
    value: Annotated[str, StringConstraints(max_length=254)] | None = None


class BlindCheckOut(BaseModel):
    rule_id: str
    rule_name: str
    rule_version: int
    customer_id: int
    result: bool | None
    status: Literal["completed", "not_evaluable"]
    reason_code: str
    executed_at: datetime
    audit_event_id: int


# ---------------------------------------------------------------- temporary access


class AccessRequestIn(_In):
    source: Ident = "nishjay_business"
    table: Ident
    record_id: Id
    fields: list[Ident] = Field(min_length=1, max_length=10)
    reason: str = Field(min_length=10, max_length=500)
    minutes: int = Field(MAX_GRANT_MINUTES, ge=1, le=MAX_GRANT_MINUTES)
    ticket_id: Id | None = None


class AccessRequestOut(BaseModel):
    id: int
    requester_user_id: int
    resource: str
    record_id: int
    fields: list[str]
    reason: str
    ticket_id: int | None
    requested_minutes: int
    status: AccessRequestStatus
    requested_at: datetime
    approver1_user_id: int | None
    approver1_decision: ApprovalDecision | None
    approver1_at: datetime | None
    approver2_user_id: int | None
    approver2_decision: ApprovalDecision | None
    approver2_at: datetime | None
    decision_reason: str | None
    granted_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None
    revoked_by_user_id: int | None
    fraud_case_id: int | None = None  # Task 08
    approvals: int
    active: bool
    seconds_remaining: int
    requester_email: str | None = None
    requester_name: str | None = None


class AccessRequestPage(BaseModel):
    items: list[AccessRequestOut]
    limit: int
    offset: int
    has_more: bool


class AccessListQuery(_In):
    status: AccessRequestStatus | None = None
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)


class RequestableOut(BaseModel):
    resource: str
    fields: list[str]


class DecisionIn(_In):
    decision: ApprovalDecision
    comment: Annotated[str, StringConstraints(max_length=255)] | None = None


# ---------------------------------------------------------------- AI assistant


class AssistIn(_In):
    mode: Literal["explain", "analyze", "draft_email", "summarize"]  # summarize: Task 07
    prompt: str = Field(min_length=1, max_length=4000)
    table: Ident | None = None
    record_id: Id | None = None
    task_id: Id | None = None  # Task 07: the server adds this (own) task's case and notes, masked by policy


class StageOut(BaseModel):
    key: str
    label: str
    status: Literal["done", "skipped", "failed", "pending"]
    detail: str


class AssistOut(BaseModel):
    mode: str
    status: Literal["completed", "model_unavailable", "blocked", "failed"]
    stages: list[StageOut]
    sanitized_prompt: str | None
    output: str | None
    engine: str | None
    detections: dict[str, int]
    warnings: list[str]
    created_at: datetime
    sent: bool


class AssistantStatusOut(BaseModel):
    model_configured: bool
    model: str | None
    detector: str
    email_service: str | None


# ---------------------------------------------------------------- administrator: assignments


class AssignTaskIn(_In):
    assignee_user_id: Id
    customer_id: Id
    task_type: SupportTaskType
    priority: TicketPriority = TicketPriority.MEDIUM
    title: str = Field(min_length=1, max_length=200)
    due_at: datetime
    ticket_id: Id | None = None


class AdminTaskOut(BaseModel):
    id: int
    customer_id: int
    assigned_to_user_id: int
    ticket_id: int | None
    task_type: str
    status: str
    priority: str
    title: str
    due_at: datetime
    completed_at: datetime | None
    created_at: datetime


class AdminTaskPage(BaseModel):
    items: list[AdminTaskOut]
    limit: int
    offset: int
    has_more: bool


class AdminTaskQuery(_In):
    assignee_user_id: Id | None = None
    status: SupportTaskStatus | None = None
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)


class Created(BaseModel):
    id: int
