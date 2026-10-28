"""Security audit writer.

Each event is written in its OWN short transaction, so it persists even when the request that caused
it fails or is rolled back. Only fixed, non-secret columns exist, so passwords, tokens, cookies or
request bodies cannot be written here.
"""

from __future__ import annotations

import logging

from fastapi import Request
from sqlalchemy import Engine, insert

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

    def record(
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
    ) -> None:
        row = {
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
        with self._engine.begin() as conn:
            conn.execute(insert(AuditEvent.__table__).values(**row))
        log.info("audit %s %s actor=%s reason=%s", event_type.value, outcome.value, actor_user_id, reason)
