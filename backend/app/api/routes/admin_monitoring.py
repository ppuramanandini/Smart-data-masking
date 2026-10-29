"""/api/v1/admin: overview, activity, health and access requests (Administrator only, read-only).

All figures come from persisted records and live checks (``app.services.monitoring``); metrics that do
not exist yet are listed under ``unavailable`` instead of being estimated.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_monitoring
from app.auth.dependencies import require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.models.enums import AuditEventType
from app.schemas.admin import AccessRequestQuery, ActivityOut, ActivityQuery, HealthOut, OverviewOut
from app.schemas.auth import AuditEventOut
from app.services.monitoring import MonitoringService

router = APIRouter(prefix="/api/v1/admin", tags=["admin: monitoring"])


@router.get("/overview", response_model=OverviewOut)
def overview(
    _: SessionContext = Depends(require_permission(Permission.OVERVIEW_VIEW)),
    monitoring: MonitoringService = Depends(get_monitoring),
) -> OverviewOut:
    """Datasets, uploads, imports, PII scan totals, access requests, policies, users, business-table sizes,
    the latest audit events, health, and the list of metrics not implemented yet."""
    return OverviewOut.model_validate(monitoring.overview())


@router.get("/activity", response_model=ActivityOut)
def activity(
    q: Annotated[ActivityQuery, Query()],
    _: SessionContext = Depends(require_permission(Permission.OVERVIEW_VIEW)),
    monitoring: MonitoringService = Depends(get_monitoring),
) -> ActivityOut:
    """Per UTC day for the last ``days`` days (today last): access requests (allowed / denied / failed),
    uploads, successful imports and policy changes. Days without events are zero."""
    return ActivityOut(days=monitoring.activity(q.days))


@router.get("/health", response_model=HealthOut)
def admin_health(
    _: SessionContext = Depends(require_permission(Permission.OVERVIEW_VIEW)),
    monitoring: MonitoringService = Depends(get_monitoring),
) -> HealthOut:
    """Database reachability and latency, schema revision against the code's migration head, and whether
    the policy store and audit log can be read. Always 200; ``status`` says ok or degraded."""
    return HealthOut.model_validate(monitoring.health())


@router.get("/access-requests", response_model=list[AuditEventOut])
def access_requests(
    q: Annotated[AccessRequestQuery, Query()],
    _: SessionContext = Depends(require_permission(Permission.AUDIT_READ)),
    monitoring: MonitoringService = Depends(get_monitoring),
) -> list[AuditEventOut]:
    """Business-data access decisions (``data_access`` audit events), newest first. Keyset pagination with
    ``before_id``; filters ``outcome``, ``actor_user_id``, ``actor_role``, ``resource``, ``record_id``,
    ``since`` / ``until``."""
    filters = {k: getattr(v, "value", v) for k, v in q.model_dump(exclude={"limit", "before_id"}).items()}
    filters["event_type"] = AuditEventType.DATA_ACCESS.value
    return [AuditEventOut(**row) for row in monitoring.audit_events(filters, limit=q.limit, before_id=q.before_id)]
