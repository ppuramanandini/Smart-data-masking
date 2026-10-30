"""Request / response models for the Data Analyst workspace (Task 06).

Requests forbid unknown fields. SQL text is accepted as an opaque string and is only ever PARSED by the server
(never executed as text). Result cells are typed ``Any``: they have already been masked by the policy.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.privacy.policy import IDENTIFIER_PATTERN
from app.schemas.support import Id

Ident = Annotated[str, StringConstraints(pattern=IDENTIFIER_PATTERN, max_length=64)]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class SqlIn(_In):
    sql: str = Field(min_length=1, max_length=5000)


class RunIn(SqlIn):
    mode: Literal["sql", "natural_language"] = "sql"


class NlIn(_In):
    source: Ident = "nishjay_business"
    table: Ident
    request: str = Field(min_length=1, max_length=1000)


class SavedIn(_In):
    name: str = Field(min_length=1, max_length=100)
    description: str | None = Field(None, max_length=500)
    sql: str = Field(min_length=1, max_length=5000)


class VisualizeIn(_In):
    chart_type: Literal["bar", "line", "pie"]
    dimension: Ident
    measure: Annotated[str, StringConstraints(pattern=r"^(__count__|[a-z][a-z0-9_]{0,63})$")]
    title: str | None = Field(None, max_length=120)


class ExportIn(_In):
    format: Literal["csv", "xlsx"]


class AnalystAssistIn(_In):
    mode: Literal["explain", "analyze", "explain_sql", "explain_result"]
    prompt: str = Field(min_length=1, max_length=4000)
    sql: str | None = Field(None, max_length=5000)
    run_id: Id | None = None


class HistoryQuery(_In):
    status: Literal["succeeded", "denied", "failed"] | None = None
    limit: int = Field(20, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)


class OverviewQuery(_In):
    days: int = Field(30, ge=1, le=90)  # the UI offers 7, 30 and 90


class DistributionQuery(_In):
    table: Ident
    field: Ident


class ActivityQuery(_In):
    q: Annotated[str, StringConstraints(max_length=64)] | None = None
    action: Ident | None = None
    source: Ident | None = None
    outcome: Literal["success", "denied", "failure"] | None = None
    since: datetime | None = None
    until: datetime | None = None
    limit: int = Field(50, ge=1, le=200)
    before_id: Id | None = None


# ---------------------------------------------------------------- responses


class ProblemOut(BaseModel):
    code: str
    message: str
    pos: int | None = None


class ColumnOut(BaseModel):
    name: str
    kind: str
    source: str | None
    strategy: str | None
    masked: bool
    role: Literal["dimension", "measure", "masked"]
    numeric: bool
    func: str | None


class ValidateOut(BaseModel):
    ok: bool
    errors: list[ProblemOut]
    sql: str | None
    columns: list[ColumnOut]
    tables: list[str]
    warnings: list[str]


class FormatOut(BaseModel):
    ok: bool
    sql: str | None
    errors: list[ProblemOut]


class RunOut(BaseModel):
    run_id: int | None
    status: Literal["succeeded", "denied", "failed"]
    sql: str | None
    columns: list[ColumnOut]
    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool
    duration_ms: int
    suppressed_groups: int
    warnings: list[str]
    errors: list[ProblemOut]
    tables: list[str]
    created_at: datetime


class HistoryItem(BaseModel):
    id: int
    saved_query_id: int | None
    mode: str
    source: str
    tables: list[str]
    sql_text: str
    status: str
    reason: str | None
    row_count: int
    duration_ms: int
    suppressed_groups: int
    created_at: datetime


class HistoryPage(BaseModel):
    items: list[HistoryItem]
    limit: int
    offset: int
    has_more: bool


class NlOut(BaseModel):
    sql: str | None
    engine: str | None
    explanation: str
    validation: ValidateOut | None
    stages: list[dict[str, Any]] | None
    model_configured: bool


class SavedOut(BaseModel):
    id: int
    name: str
    description: str | None
    source: str
    sql_text: str
    created_at: datetime
    updated_at: datetime
    last_run_at: datetime | None
    valid: bool
    invalid_reason: str | None


class ChartPoint(BaseModel):
    label: str
    value: float


class ChartOut(BaseModel):
    run_id: int
    chart_type: str
    title: str
    dimension: str
    measure: str
    points: list[ChartPoint]
    hidden_groups: int
    warnings: list[str]


class ExportOut(BaseModel):
    id: int
    run_id: int | None
    format: str
    status: str
    reason: str | None
    row_count: int
    created_at: datetime


class MaskingField(BaseModel):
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
    query_permitted: bool
    filter_permitted: bool
    aggregate_permitted: bool
    export_permitted: bool
    export_strategy: str | None
    example: str | None
    policy_updated_at: datetime | None


class MaskingOut(BaseModel):
    table: str
    fields: list[MaskingField]
    example_note: str


class ActivityPoint(BaseModel):
    date: str
    rows: int
    succeeded: int
    denied: int
    failed: int


class OverviewOut(BaseModel):
    kpis: dict[str, int]
    tables: list[dict[str, str]]
    activity: list[ActivityPoint]
    days: int
    recent: list[dict[str, Any]]
    distribution_options: list[dict[str, str]]
    source: dict[str, Any]
    as_of: datetime


class DistributionOut(BaseModel):
    table: str
    field: str
    sql: str
    k: int
    hidden_groups: int
    points: list[ChartPoint]
