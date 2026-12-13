"""Admin overview, activity, health and audit queries (Task 04).

Every number is computed from persisted rows (``audit_events``, ``datasets``, ``dataset_pii_findings``,
``privacy_policy_rules``, ``users``, the business tables) or from a live check. Metrics the system does
not produce yet are listed under ``unavailable`` with a reason; nothing is estimated or invented.

"Access requests" are the privacy engine's ``data_access`` audit events: one per business-data read
attempt, with outcome ``success`` (allowed, possibly partially masked), ``denied`` or ``failure``
(policy store, database or audit unavailable). There is no request/approval workflow yet.

Audit rows hold ids, roles, reason codes, the request id, method and path only. The listing returns them
as stored; no values, passwords, tokens or uploaded rows exist in them to leak.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, case, func, or_, select, text

from app.core.clock import Clock
from app.db.session import Database
from app.models.datasets import Dataset, DatasetPiiFinding
from app.models.enums import AuditEventType, AuditOutcome, DatasetStatus
from app.models.security import AuditEvent
from app.privacy.catalog import CATALOG
from app.seed.loader import alembic_head
from app.services.csv_import import IMPORT_SPECS
from app.services.policy_admin import T as RULES
from app.services.policy_admin import PolicyAdminService
from app.services.user_admin import UserAdminService

log = logging.getLogger("nishjay.monitoring")

A = AuditEvent.__table__.c
D = Dataset.__table__.c
F = DatasetPiiFinding.__table__.c
RECENT_EVENTS = 10

UNAVAILABLE = [
    {"metric": "security_incidents", "reason": "not_implemented", "detail": "No incident detection exists yet."},
    {"metric": "emergency_unmask_approvals", "reason": "not_implemented", "detail": "No unmask or approval workflow exists."},
    {"metric": "export_requests", "reason": "not_implemented", "detail": "No export endpoint exists; every export is denied."},
    {"metric": "agent_activity", "reason": "not_implemented", "detail": "The AI agent layer is simulated in the frontend."},
]


@lru_cache(maxsize=1)
def expected_revision() -> str | None:
    """The Alembic head of the code base (read from the migration scripts once)."""
    try:
        return alembic_head()
    except Exception:  # noqa: BLE001 - reported as unknown, never fatal
        return None


def _outcome_counts(rows: Any) -> dict[str, int]:
    out = {o.value: 0 for o in AuditOutcome}
    for outcome, n in rows:
        out[outcome] = n
    out["total"] = sum(v for k, v in out.items() if k != "total")
    return out


class MonitoringService:
    def __init__(
        self, engine_provider: Callable[[], Engine], database: Database, clock: Clock,
        policies: PolicyAdminService, users: UserAdminService,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._database = database
        self._clock = clock
        self._policies = policies
        self._users = users

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ overview

    def overview(self) -> dict[str, Any]:
        now = self._clock.now()
        day, week = now - timedelta(days=1), now - timedelta(days=7)
        with self.engine.connect() as conn:
            by_status = {s.value: 0 for s in DatasetStatus} | dict(conn.execute(select(D.status, func.count()).group_by(D.status)).all())
            imported_rows, last_upload = conn.execute(select(func.coalesce(func.sum(D.imported_rows), 0), func.max(D.created_at))).one()

            def outcomes(event: AuditEventType, since: datetime | None = None) -> dict[str, int]:
                q = select(A.outcome, func.count()).where(A.event_type == event.value)
                if since is not None:
                    q = q.where(A.occurred_at >= since)
                return _outcome_counts(conn.execute(q.group_by(A.outcome)).all())

            pii_rows = conn.execute(
                select(F.category, func.count(func.distinct(F.dataset_id)), func.sum(F.rows_affected), func.sum(case((F.requires_review, 1), else_=0)))
                .join(Dataset.__table__, D.id == F.dataset_id).where(D.status != DatasetStatus.DISCARDED.value)
                .group_by(F.category).order_by(F.category)
            ).all()  # fmt: skip
            scanned = conn.execute(select(func.count()).where(D.pii_scan_status == "completed", D.status != DatasetStatus.DISCARDED.value)).scalar_one()
            active_rules = dict(conn.execute(select(RULES.c.resource, func.count(func.distinct(RULES.c.field_name)))
                                             .where(RULES.c.is_active.is_(True)).group_by(RULES.c.resource)).all())  # fmt: skip
            tables = []
            for resource, fields in CATALOG.items():
                if resource not in IMPORT_SPECS:  # imported source datasets (src_*) are not application tables
                    continue
                table = IMPORT_SPECS[resource].table
                tables.append({
                    "resource": resource, "rows": conn.execute(select(func.count()).select_from(table)).scalar_one(),
                    "fields": len(fields), "pii_fields": sum(1 for f in fields.values() if f.sensitivity is not None),
                    "fields_with_active_rules": active_rules.get(resource, 0),
                })  # fmt: skip
            recent = [dict(r._mapping) for r in conn.execute(select(AuditEvent.__table__).order_by(A.id.desc()).limit(RECENT_EVENTS))]
            uploads = {"all_time": outcomes(AuditEventType.DATASET_UPLOADED), "last_7_days": outcomes(AuditEventType.DATASET_UPLOADED, week)}
            imports = {"all_time": outcomes(AuditEventType.DATASET_IMPORTED), "last_7_days": outcomes(AuditEventType.DATASET_IMPORTED, week)}
            access = {"all_time": outcomes(AuditEventType.DATA_ACCESS), "last_24_hours": outcomes(AuditEventType.DATA_ACCESS, day),
                      "last_7_days": outcomes(AuditEventType.DATA_ACCESS, week)}  # fmt: skip
        return {
            "generated_at": now,
            "datasets": {"total": sum(by_status.values()), "by_status": by_status, "imported_rows": int(imported_rows),
                         "last_upload_at": last_upload},  # fmt: skip
            "uploads": uploads,
            "imports": imports,
            "pii": {
                "datasets_scanned": scanned,
                "by_category": [{"category": c, "datasets": d, "rows_affected": int(r or 0), "requires_review": int(v or 0)} for c, d, r, v in pii_rows],
                "detector": "pattern-based (deterministic regular expressions and checksums); not trained NER",
            },
            "access_requests": access,
            "policies": self._policies.counts(),
            "users": self._users.counts(),
            "business_tables": tables,
            "recent_events": recent,
            "health": self.health(),
            "unavailable": UNAVAILABLE,
        }

    # ------------------------------------------------------------------ activity

    def activity(self, days: int) -> list[dict[str, Any]]:
        """One entry per UTC day (oldest first, today last), zero-filled."""
        today = self._clock.now().date()
        start = today - timedelta(days=days - 1)
        is_access = A.event_type == AuditEventType.DATA_ACCESS.value
        q = (
            select(
                func.date(A.occurred_at).label("day"),
                func.sum(case((is_access, 1), else_=0)),
                func.sum(case((is_access & (A.outcome == AuditOutcome.DENIED.value), 1), else_=0)),
                func.sum(case((is_access & (A.outcome == AuditOutcome.FAILURE.value), 1), else_=0)),
                func.sum(case((A.event_type == AuditEventType.DATASET_UPLOADED.value, 1), else_=0)),
                func.sum(case(((A.event_type == AuditEventType.DATASET_IMPORTED.value) & (A.outcome == "success"), 1), else_=0)),
                func.sum(case((A.event_type == AuditEventType.POLICY_CHANGED.value, 1), else_=0)),
            )
            .where(A.occurred_at >= datetime.combine(start, datetime.min.time()))
            .group_by(func.date(A.occurred_at))
        )
        with self.engine.connect() as conn:
            found = {(r[0] if isinstance(r[0], date) else date.fromisoformat(str(r[0]))): r[1:] for r in conn.execute(q)}
        out = []
        for i in range(days):
            d = start + timedelta(days=i)
            total, denied, failed, uploads, imports, policy = (int(v or 0) for v in found.get(d, (0, 0, 0, 0, 0, 0)))
            out.append({"date": d, "access_requests": total, "denied": denied, "failed": failed,
                        "allowed": total - denied - failed, "uploads": uploads, "imports": imports, "policy_changes": policy})  # fmt: skip
        return out

    # ------------------------------------------------------------------ health

    def health(self) -> dict[str, Any]:
        """Live checks only. ``status`` is ``ok`` when every check passes, otherwise ``degraded``."""
        db = self._database.check()
        checks: dict[str, Any] = {"database": {"status": db.status, "latency_ms": db.latency_ms}}
        expected = expected_revision()
        revision = None
        if db.status == "ok":
            try:
                with self.engine.connect() as conn:
                    revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
                    conn.execute(select(RULES.c.id).limit(1)).first()
                    checks["policy_store"] = {"status": "ok"}
                    conn.execute(select(A.id).limit(1)).first()
                    checks["audit_log"] = {"status": "ok"}
            except Exception as exc:  # noqa: BLE001 - reported, never raised
                log.warning("health check query failed (%s)", type(exc).__name__)
        checks.setdefault("policy_store", {"status": "unavailable"})
        checks.setdefault("audit_log", {"status": "unavailable"})
        schema_ok = revision is not None and revision == expected
        checks["schema"] = {"status": "ok" if schema_ok else "mismatch", "revision": revision, "expected_revision": expected}
        status = "ok" if all(c["status"] == "ok" for c in checks.values()) else "degraded"
        return {"status": status, "checks": checks}

    # ------------------------------------------------------------------ audit

    def audit_events(self, filters: Mapping[str, Any], *, limit: int, before_id: int | None) -> list[dict[str, Any]]:
        q = select(AuditEvent.__table__).order_by(A.id.desc()).limit(limit)
        if before_id is not None:
            q = q.where(A.id < before_id)
        simple = {"event_type": A.event_type, "outcome": A.outcome, "actor_user_id": A.actor_user_id,
                  "target_user_id": A.target_user_id, "actor_role": A.actor_role, "resource": A.resource,
                  "record_id": A.record_id}  # fmt: skip
        for key, column in simple.items():
            if filters.get(key) is not None:
                q = q.where(column == filters[key])
        if filters.get("user_id") is not None:
            q = q.where(or_(A.actor_user_id == filters["user_id"], A.target_user_id == filters["user_id"]))
        if filters.get("since") is not None:
            q = q.where(A.occurred_at >= filters["since"])
        if filters.get("until") is not None:
            q = q.where(A.occurred_at < filters["until"])
        with self.engine.connect() as conn:
            return [dict(r._mapping) for r in conn.execute(q)]
