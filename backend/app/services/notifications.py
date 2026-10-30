"""Persisted per-user notifications (Task 05).

Messages are built by the server from references only (task / customer / request ids, table names, reason
codes); they never contain personal data, so they are safe to show after the underlying access has ended.
A notification is only a pointer: opening its target goes through that target's own authorization.

``notify`` writes inside the caller's transaction, so a notification exists exactly when the change it
reports was committed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import Connection, Engine, func, insert, select, update

from app.core.clock import Clock
from app.models.enums import NotificationCategory, NotificationLink
from app.models.support import Notification
from app.services.workspace_errors import NotFound

MAX_PAGE = 100
N = Notification.__table__.c


class NotificationService:
    def __init__(self, engine_provider: Callable[[], Engine], clock: Clock) -> None:
        self._engine_provider = engine_provider
        self._clock = clock

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    def notify(
        self, conn: Connection, user_ids: int | Iterable[int], category: NotificationCategory, message: str,
        link_type: NotificationLink = NotificationLink.NONE, link_id: int | None = None,
    ) -> None:  # fmt: skip
        ids = [user_ids] if isinstance(user_ids, int) else list(dict.fromkeys(user_ids))
        if not ids:
            return
        now = self._clock.now()
        conn.execute(
            insert(Notification.__table__),
            [{"user_id": u, "category": category.value, "message": message[:255], "link_type": link_type.value,
              "link_id": link_id, "created_at": now} for u in ids],  # fmt: skip
        )

    def recently_notified(self, conn: Connection, user_id: int, category: NotificationCategory, message: str, minutes: int) -> bool:
        """For de-duplicating repetitive notifications (e.g. the same denial several times a minute)."""
        from datetime import timedelta

        since = self._clock.now() - timedelta(minutes=minutes)
        q = select(N.id).where(N.user_id == user_id, N.category == category.value, N.message == message[:255], N.created_at >= since)
        return conn.execute(q.limit(1)).first() is not None

    def list(self, user_id: int, *, unread_only: bool, limit: int, before_id: int | None) -> dict[str, Any]:
        q = select(N.id, N.category, N.message, N.link_type, N.link_id, N.created_at, N.read_at).where(N.user_id == user_id)
        if unread_only:
            q = q.where(N.read_at.is_(None))
        if before_id is not None:
            q = q.where(N.id < before_id)
        q = q.order_by(N.id.desc()).limit(min(limit, MAX_PAGE) + 1)
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(q)]
            unread = conn.execute(select(func.count()).where(N.user_id == user_id, N.read_at.is_(None))).scalar_one()
        more = len(rows) > limit
        return {"items": rows[:limit], "unread_count": int(unread), "has_more": more}

    def unread_count(self, user_id: int) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(select(func.count()).where(N.user_id == user_id, N.read_at.is_(None))).scalar_one())

    def mark_read(self, user_id: int, notification_id: int) -> None:
        with self.engine.begin() as conn:
            row = conn.execute(select(N.id, N.read_at).where(N.id == notification_id, N.user_id == user_id)).first()
            if row is None:  # someone else's notification looks exactly like a missing one
                raise NotFound("notification_not_found", detail="Notification not found.")
            if row.read_at is None:
                conn.execute(update(Notification.__table__).where(N.id == notification_id).values(read_at=self._clock.now()))

    def mark_all_read(self, user_id: int) -> int:
        with self.engine.begin() as conn:
            return conn.execute(
                update(Notification.__table__).where(N.user_id == user_id, N.read_at.is_(None)).values(read_at=self._clock.now())
            ).rowcount
