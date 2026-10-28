"""Single source of "now" (naive UTC, whole seconds). Injected into the app so tests can move time."""

from __future__ import annotations

from datetime import UTC, datetime


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC).replace(tzinfo=None, microsecond=0)
