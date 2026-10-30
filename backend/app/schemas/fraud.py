"""Request and response models of the Fraud Investigator workspace (Task 08).

Inputs are strict (unknown fields rejected, bounded lengths, identifiers by pattern). Outputs are assembled by the
services from masked, policy-checked data; nested structures are passed through as built by the server.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.support import Id

Key = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{8,64}$")]
Priority = Literal["critical", "high", "medium", "low"]
CaseStatus = Literal["open", "queued", "running", "awaiting_evidence", "human_review", "escalated", "agent_resolved", "failed", "closed"]
EligibilityLabel = Literal["agent_executable", "human_required", "awaiting_evidence", "blocked"]
Category = Literal["high_value", "velocity", "geo_anomaly", "new_device", "merchant_risk", "card_testing"]
KbCategory = Literal["fraud_policy", "investigation_sop", "card_transaction_policy", "escalation_guideline", "risk_procedure", "other"]
KbStatus = Literal["uploaded", "validating", "processing", "indexed", "failed", "archived"]


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaseQuery(_In):
    q: Annotated[str, StringConstraints(max_length=64)] | None = None
    priority: Priority | None = None
    status: CaseStatus | None = None
    eligibility: EligibilityLabel | None = None
    assigned: Annotated[str, StringConstraints(pattern=r"^(me|unassigned|[0-9]{1,19})$")] | None = None
    category: Category | None = None
    since: datetime | None = None
    until: datetime | None = None
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)


class CasePage(BaseModel):
    items: list[dict[str, Any]]
    limit: int
    offset: int
    has_more: bool
    total: int
    eligibility_counts: dict[str, int]
    masked_evidence_fields: list[str]


class ExecuteIn(_In):
    idempotency_key: Key


class DecisionIn(_In):
    decision: Literal["confirmed_fraud", "false_positive"]
    note: str = Field(min_length=10, max_length=500)


class BatchSelectIn(_In):
    case_ids: list[Id] = Field(min_length=1, max_length=500)


class BatchStartIn(BatchSelectIn):
    idempotency_key: Key


class BatchActionIn(_In):
    action: Literal["pause", "resume", "cancel"]


class FraudAssistIn(_In):
    mode: Literal["explain_ticket", "summarize_evidence", "explain_check", "policy", "human_review", "summarize_history",
                  "explain_resolution", "next_step"]  # fmt: skip
    prompt: str = Field(min_length=1, max_length=4000)
    case_id: Id | None = None


class KnowledgeQuery(_In):
    q: Annotated[str, StringConstraints(max_length=100)] | None = None
    category: KbCategory | None = None
    status: KbStatus | None = None
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)


class KnowledgeSearchIn(_In):
    query: str = Field(min_length=2, max_length=500)
    k: int = Field(5, ge=1, le=10)
    categories: list[KbCategory] | None = None


class KnowledgePage(BaseModel):
    items: list[dict[str, Any]]
    limit: int
    offset: int
    has_more: bool
    status_counts: dict[str, int]


class AdminCreateCasesIn(_In):
    alert_ids: list[Id] | None = Field(None, max_length=1000)
    assign: Literal["none", "round_robin"] = "round_robin"
    confirm: bool = False


class AdminCaseUpdateIn(_In):
    assigned_to_user_id: Id | None = None
    unassign: bool = False
    priority: Priority | None = None


class FraudRecordQuery(_In):
    source: Annotated[str, StringConstraints(max_length=64)]
    table: Annotated[str, StringConstraints(max_length=64)]
    field: Annotated[str, StringConstraints(max_length=64)] | None = None
    value: Annotated[str, StringConstraints(max_length=255)] | None = None
    sort: Annotated[str, StringConstraints(max_length=64)] | None = None
    order: Literal["asc", "desc"] = "asc"
    limit: int = Field(25, ge=1, le=100)
    offset: int = Field(0, ge=0, le=10_000)
    case_id: Id | None = None
