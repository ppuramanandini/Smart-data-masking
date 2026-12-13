"""Standalone investigation worker:  ``python -m app.fraud``.

Set ``INVESTIGATION_WORKER=external`` for the API so only this process executes investigations and processes knowledge
documents. Several workers may run at once (work is claimed with SKIP LOCKED). Stop with Ctrl+C: the current step
finishes or, if the process is killed, the run is marked ``interrupted`` by the next worker's recovery.
"""

from __future__ import annotations

import logging
import signal
import sys

from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.core.config import get_settings
from app.db.session import Database
from app.fraud.runtime import build
from app.privacy import PrivacyEngine, SqlPolicyRepository
from app.services.notifications import NotificationService
from app.services.protected_data import ProtectedDataService


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    from app.db import relocation

    relocation.apply(settings)
    clock = Clock()
    database = Database(settings)
    audit = AuditWriter(lambda: database.engine, clock)
    privacy = PrivacyEngine(SqlPolicyRepository(lambda: database.engine), audit)
    protected = ProtectedDataService(lambda: database.engine, privacy, audit)
    notifications = NotificationService(lambda: database.engine, clock)
    services = build(lambda: database.engine, audit, clock, settings, privacy, protected, notifications)
    worker = services.worker
    print(f"investigation worker {worker.worker_id} started (database '{database.engine.url.database}'); Ctrl+C to stop", flush=True)
    stop = {"now": False}

    def _halt(*_: object) -> None:
        stop["now"] = True
        worker.stop(timeout=0)

    signal.signal(signal.SIGINT, _halt)
    worker.start()
    try:
        while not stop["now"] and worker._thread is not None and worker._thread.is_alive():
            worker._thread.join(0.5)
    finally:
        worker.stop()
        database.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
