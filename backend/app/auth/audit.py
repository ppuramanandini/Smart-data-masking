"""Security audit writer.

``record`` writes each event in its OWN short transaction, so it persists even when the request that
caused it fails or is rolled back. ``record_in`` (Task 04) writes inside the caller's transaction, for
administrative changes that must not commit without their audit row. Only fixed, non-secret columns
exist, so passwords, tokens, cookies or request bodies cannot be written here.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, insert

from app.core.clock import Clock
from app.models.enums import AuditEventType, AuditOutcome
from app.models.security import AuditEvent

log = logging.getLogger("nishjay.audit")


class AuditWriter:
    def __init__(self, engine_provider, clock: Clock) -> None:  # noqa: ANN001
        self._engine_provider = engine_provider
        self._clock = clock

    @property
    def _engine(self) -> Engine:
        return self._engine_provider()

    def record(self, event_type: AuditEventType, outcome: AuditOutcome, **fields: Any) -> None:
        """Write one event in its own transaction (keyword fields as in ``_row``)."""
        with self._engine.begin() as conn:
            self.record_in(conn, event_type, outcome, **fields)

    def record_in(self, conn: Connection, event_type: AuditEventType, outcome: AuditOutcome, **fields: Any) -> int:
        """Write one event inside the caller's transaction: the change and its audit row commit together,
        and a failed audit write rolls the change back (fail closed). Returns the event id."""
        row = self._row(event_type, outcome, **fields)
        event_id = conn.execute(insert(AuditEvent.__table__).values(**row)).inserted_primary_key[0]
        log.info("audit %s %s actor=%s reason=%s", event_type.value, outcome.value, row["actor_user_id"], row["reason"])
        return int(event_id)

    def _row(
        self,
        event_type: AuditEventType,
        outcome: AuditOutcome,
        *,
        request: Request | None = None,
        actor_user_id: int | None = None,
        actor_role: str | None = None,
        target_user_id: int | None = None,
        reason: str | None = None,
        permission: str | None = None,
        resource: str | None = None,
        operation: str | None = None,
        record_id: str | None = None,
    ) -> dict[str, Any]:
        return {
            "occurred_at": self._clock.now(),
            "event_type": event_type.value,
            "outcome": outcome.value,
            "actor_user_id": actor_user_id,
            "actor_role": actor_role,
            "target_user_id": target_user_id,
            "reason": reason[:64] if reason else None,
            "permission": permission,
            "request_id": getattr(request.state, "request_id", None) if request else None,
            "http_method": request.method if request else None,
            "path": request.url.path[:255] if request else None,  # path only, never the query string
            "resource": resource[:64] if resource else None,
            "operation": operation[:16] if operation else None,
            "record_id": record_id[:64] if record_id else None,
        }
