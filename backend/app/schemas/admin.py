"""Request and response schemas of the Admin API (Task 04).

Every query and body model forbids unknown members (``extra="forbid"``): a ``role``, ``user_id`` or
``unmask`` parameter that is not part of the contract is rejected (422), never silently ignored. Every
response model is an explicit allowlist: no ORM object, password hash, session token or cell value of
an uploaded file is ever serialised. Validation errors on ``/api/v1/admin`` paths list locations and
messages only, never the submitted input (``app.core.errors``), so a rejected password is not echoed.
"""

from __future__ import annotations

import enum
import unicodedata
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, StringConstraints, field_validator, model_validator

from app.auth.passwords import MAX_PASSWORD_LENGTH
from app.models.datasets import DATASET_RESOURCES, IMPORT_RESOURCES
from app.models.enums import (
    AuditEventType,
    AuditOutcome,
    DatasetStatus,
    MaskingStrategy,
    PiiScanStatus,
    PolicyEffect,
    PrivacyOperation,
    RoleCode,
    ValidationStatus,
)
from app.models.privacy import MAX_REVEAL
from app.privacy.policy import IDENTIFIER_PATTERN
from app.schemas.auth import AuditEventOut
from app.services.csv_import import PROBLEM_MESSAGES

ImportResource = enum.StrEnum("ImportResource", {r.upper(): r for r in IMPORT_RESOURCES})  # type: ignore[misc]
# Task 10: an upload (and a dataset filter) may also name the PII-review target, which is never imported.
DatasetResource = enum.StrEnum("DatasetResource", {r.upper(): r for r in DATASET_RESOURCES})  # type: ignore[misc]
# An upload may also ask for the target to be detected from the file's header row ("auto").
UploadResource = enum.StrEnum("UploadResource", {r.upper(): r for r in (*DATASET_RESOURCES, "auto")})  # type: ignore[misc]
Identifier = Annotated[str, StringConstraints(pattern=IDENTIFIER_PATTERN, max_length=64)]
MAX_ID = 2**63 - 1
Id = Annotated[int, Field(ge=1, le=MAX_ID)]
MAX_OFFSET = 10_000
MAX_AUDIT_RANGE = timedelta(days=366)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class _Page(_Strict):
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=MAX_OFFSET)


def _utc_naive(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


# ======================================================================== datasets


class DatasetQuery(_Page):
    q: str | None = Field(None, min_length=1, max_length=100, description="substring of the display name or file name")
    status: DatasetStatus | None = None
    resource: DatasetResource | None = None
    pii_scan_status: PiiScanStatus | None = None


class PiiFindingQuery(_Page):
    limit: int = Field(50, ge=1, le=200)
    resource: DatasetResource | None = None
    dataset_id: Id | None = None
    category: str | None = Field(None, max_length=32, pattern=r"^[a-z_]+$")
    requires_review: bool | None = None


class PiiFindingRowOut(BaseModel):
    """One scan-summary row with its dataset. Counts and categories only, never matched values."""

    dataset_id: int
    dataset_name: str
    resource: str
    dataset_status: DatasetStatus
    pii_scan_status: PiiScanStatus
    pii_scanned_at: datetime | None
    column: str
    category: str
    match_type: str
    sensitivity: str | None
    rows_affected: int
    occurrences: int
    requires_review: bool


class PiiFindingPage(BaseModel):
    items: list[PiiFindingRowOut]
    limit: int
    offset: int
    has_more: bool


class UploadQuery(_Strict):
    resource: UploadResource
    display_name: str = Field(min_length=1, max_length=100)
    filename: str | None = Field(
        None, max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,114}\.([Cc][Ss][Vv]|[Xx][Ll][Ss][Xx])$"
    )

    @field_validator("display_name")
    @classmethod
    def _plain(cls, v: str) -> str:
        v = unicodedata.normalize("NFC", v).strip()
        if not v or any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn") for ch in v):
            raise ValueError("display_name must be plain text")  # Cf covers zero-width and bidi controls
        return v


class ProblemOut(BaseModel):
    row: int | None
    column: str | None
    code: str
    message: str

    @classmethod
    def from_stored(cls, p: dict[str, Any]) -> ProblemOut:
        code = str(p.get("code", "import_failed"))
        return cls(row=p.get("row"), column=p.get("column"), code=code, message=PROBLEM_MESSAGES.get(code, "Invalid value."))


class PiiFindingOut(BaseModel):
    column: str
    category: str
    match_type: str
    sensitivity: str | None
    rows_affected: int
    occurrences: int
    requires_review: bool


class DatasetOut(BaseModel):
    id: int
    display_name: str
    resource: str
    original_filename: str | None
    content_sha256: str
    size_bytes: int
    row_count: int
    column_count: int
    columns: list[str]
    status: DatasetStatus
    validation_status: ValidationStatus
    error_count: int
    errors: list[ProblemOut]
    pii_scan_status: PiiScanStatus
    pii_scanned_at: datetime | None
    pii_findings: list[PiiFindingOut] = Field(default_factory=list)
    created_by_user_id: int | None
    import_attempts: int
    imported_rows: int | None
    imported_at: datetime | None
    imported_by_user_id: int | None
    discarded_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_row(cls, d: dict[str, Any]) -> DatasetOut:
        data = dict(d)
        data["columns"] = data.get("columns") or []
        data["errors"] = [ProblemOut.from_stored(p) for p in data.get("errors") or []]
        data["pii_findings"] = [
            PiiFindingOut(column=f["column_name"], **{k: v for k, v in f.items() if k != "column_name"})
            for f in data.get("pii_findings", [])
        ]
        return cls.model_validate(data)


class DatasetPage(BaseModel):
    items: list[DatasetOut]
    limit: int
    offset: int
    has_more: bool


class PreviewOut(BaseModel):
    """Masked sample: personal-data columns shown as a mask, text sanitised (``csv_import.preview_value``)."""

    columns: list[str]
    rows: list[dict[str, Any]]


class UploadOut(BaseModel):
    dataset: DatasetOut
    preview: PreviewOut


class ImportOut(BaseModel):
    dataset: DatasetOut
    replayed: bool = Field(description="true when the dataset had already been imported: nothing was written")


class ImportColumnOut(BaseModel):
    name: str
    type: str
    required: bool
    max_length: int | None
    choices: list[str]
    references: str | None
    unique: bool
    sensitivity: str | None
    allowed_roles: list[str] = Field(default_factory=list, description="staff columns: the referenced user must be active with one of these roles")


class ImportResourceOut(BaseModel):
    resource: str
    columns: list[ImportColumnOut]


class SourceFormatOut(BaseModel):
    """Task 10: an imported source dataset a file may be stored as (never imported into its table)."""

    resource: str
    table: str
    label: str
    columns: list[str]


class ImportFormatOut(BaseModel):
    max_upload_bytes: int
    max_rows: int
    media_types: list[str]
    resources: list[ImportResourceOut]
    sources: list[SourceFormatOut] = Field(default_factory=list)


# ======================================================================== policies


class PolicyQuery(_Page):
    limit: int = Field(100, ge=1, le=500)
    role: RoleCode | None = None
    resource: Identifier | None = None
    field: Identifier | None = None
    operation: PrivacyOperation | None = None
    effect: PolicyEffect | None = None
    is_active: bool | None = None


Reveal = Annotated[StrictInt, Field(ge=0, le=MAX_REVEAL)]


class PolicyCreate(_Strict):
    role: RoleCode
    resource: Identifier
    field: Identifier
    operation: PrivacyOperation
    effect: PolicyEffect
    strategy: MaskingStrategy | None = None
    reveal_first: Reveal | None = None
    reveal_last: Reveal | None = None
    description: str | None = Field(None, max_length=255)
    is_active: StrictBool = True


class PolicyUpdate(_Strict):
    """Only the decision can change. Send ``strategy: null`` (and null reveal counts) when switching to deny."""

    effect: PolicyEffect | None = None
    strategy: MaskingStrategy | None = None
    reveal_first: Reveal | None = None
    reveal_last: Reveal | None = None
    description: str | None = Field(None, max_length=255)

    @model_validator(mode="after")
    def _not_empty(self) -> PolicyUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one field must be given")
        if "effect" in self.model_fields_set and self.effect is None:
            raise ValueError("effect cannot be null")
        return self


class PolicyOut(BaseModel):
    id: int
    role: str
    resource: str
    field: str
    operation: str
    effect: str
    strategy: str | None
    reveal_first: int | None
    reveal_last: int | None
    is_active: bool
    description: str | None
    created_at: datetime
    updated_at: datetime


class PolicyPage(BaseModel):
    items: list[PolicyOut]
    limit: int
    offset: int
    has_more: bool


class StrategyOut(BaseModel):
    strategy: str
    max_reveal_first: int | None
    max_reveal_last: int | None
    min_reveal_total: int
    max_reveal_total: int


class CatalogFieldOut(BaseModel):
    field: str
    kind: str
    sensitivity: str | None
    strategies: list[str]


class CatalogResourceOut(BaseModel):
    resource: str
    roles_with_access: list[str]
    fields: list[CatalogFieldOut]


class PolicyCatalogOut(BaseModel):
    roles: list[str]
    operations: list[str]
    effects: list[str]
    strategies: list[StrategyOut]
    resources: list[CatalogResourceOut]


# ======================================================================== users


class UserQuery(_Page):
    q: str | None = Field(None, min_length=1, max_length=100, description="substring of email or full name")
    role: RoleCode | None = None
    is_active: bool | None = None


class UserCreate(_Strict):
    email: str = Field(min_length=3, max_length=254)
    full_name: str = Field(min_length=1, max_length=150)
    role: RoleCode
    password: str | None = Field(
        None, min_length=1, max_length=MAX_PASSWORD_LENGTH,
        description="optional initial password (policy-checked, stored only as an Argon2id hash); omit to create an account that cannot sign in yet",
    )  # fmt: skip


class UserUpdate(_Strict):
    role: RoleCode | None = None
    is_active: StrictBool | None = None
    full_name: str | None = Field(None, min_length=1, max_length=150)

    @model_validator(mode="after")
    def _not_empty(self) -> UserUpdate:
        if not self.model_fields_set:
            raise ValueError("at least one field must be given")
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class UserAdminOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    role_label: str
    is_active: bool
    has_password: bool
    last_login_at: datetime | None
    active_sessions: int
    created_at: datetime
    updated_at: datetime


class UserPage(BaseModel):
    items: list[UserAdminOut]
    limit: int
    offset: int
    has_more: bool


# ======================================================================== audit and monitoring


class AccessRequestQuery(_Strict):
    limit: int = Field(50, ge=1, le=200)
    before_id: Id | None = None
    outcome: AuditOutcome | None = None
    actor_user_id: Id | None = None
    actor_role: RoleCode | None = None
    resource: Identifier | None = None
    record_id: str | None = Field(None, max_length=64, pattern=r"^[A-Za-z0-9_:-]+$")
    since: datetime | None = Field(None, description="inclusive, ISO 8601 (UTC if no offset)")
    until: datetime | None = Field(None, description="exclusive, ISO 8601 (UTC if no offset)")

    @model_validator(mode="after")
    def _range(self) -> AccessRequestQuery:
        self.since, self.until = _utc_naive(self.since), _utc_naive(self.until)
        if self.since is not None and self.until is not None:
            if self.since >= self.until:
                raise ValueError("since must be earlier than until")
            if self.until - self.since > MAX_AUDIT_RANGE:
                raise ValueError("the date range may span at most 366 days")
        return self


class AuditQuery(AccessRequestQuery):
    event_type: AuditEventType | None = None
    target_user_id: Id | None = None
    user_id: Id | None = Field(None, description="events where this user is the actor or the target")


class ActivityQuery(_Strict):
    days: int = Field(14, ge=1, le=90)


class ActivityDayOut(BaseModel):
    date: date
    access_requests: int
    allowed: int
    denied: int
    failed: int
    uploads: int
    imports: int
    policy_changes: int


class ActivityOut(BaseModel):
    days: list[ActivityDayOut]


class HealthOut(BaseModel):
    status: str = Field(description="ok when every check passes, otherwise degraded")
    checks: dict[str, dict[str, Any]]


class UnavailableMetricOut(BaseModel):
    metric: str
    reason: str
    detail: str


class OverviewOut(BaseModel):
    """Computed from persisted records and live checks only. See ``app.services.monitoring``."""

    generated_at: datetime
    datasets: dict[str, Any]
    uploads: dict[str, dict[str, int]]
    imports: dict[str, dict[str, int]]
    pii: dict[str, Any]
    access_requests: dict[str, dict[str, int]]
    policies: dict[str, Any]
    users: dict[str, Any]
    business_tables: list[dict[str, Any]]
    recent_events: list[AuditEventOut]
    health: HealthOut
    unavailable: list[UnavailableMetricOut]
