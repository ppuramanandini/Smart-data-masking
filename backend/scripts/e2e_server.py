"""Live end-to-end backend for the Admin dashboard: FastAPI on the dedicated *_test database.

    E2E_PASSWORD=<any 12+ char password> python scripts/e2e_server.py prepare   # reset the TEST database, create accounts
    python scripts/e2e_server.py serve                                          # uvicorn on 127.0.0.1:8010 (E2E_PORT) against it

``prepare`` refuses to run unless TEST_DATABASE_URL names a database ending in ``_test`` that differs from
DATABASE_URL, and resets it with the guarded test-suite reset (``tests.conftest.reset_schema``, which also
refuses foreign tables). ``nishjay_dev`` is never touched. ``serve`` runs the project's normal command,
``python -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port <E2E_PORT> --reload``, with DATABASE_URL
pointed at the test database for that process only. No URL or password is printed.

Accounts (all with E2E_PASSWORD; synthetic, test database only): e2e.admin@, e2e.admin2@ (second approver),
e2e.support@, e2e.analyst@, e2e.fraud@, e2e.support2@ (deactivated) at nishjay.test. Their ids are printed as JSON for the e2e test.
"""

from __future__ import annotations

import json
import socket
import os
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from app.cli import create_user  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.db.session import build_engine  # noqa: E402
from app.models.enums import RoleCode  # noqa: E402

ACCOUNTS = [
    ("e2e.admin@nishjay.test", "E2E Admin", RoleCode.ADMIN, True),
    ("e2e.admin2@nishjay.test", "E2E Second Approver", RoleCode.ADMIN, True),  # Task 05: dual approval needs two admins
    ("e2e.support@nishjay.test", "E2E Support", RoleCode.SUPPORT, True),
    ("e2e.analyst@nishjay.test", "E2E Analyst", RoleCode.ANALYST, True),
    ("e2e.fraud@nishjay.test", "E2E Fraud Investigator", RoleCode.FRAUD, True),  # Task 08
    ("e2e.support2@nishjay.test", "E2E Former Support", RoleCode.SUPPORT, False),
]


def _test_url() -> str:
    s = Settings()
    if s.test_database_url is None:
        raise SystemExit("TEST_DATABASE_URL is not set: refusing to run the e2e backend.")
    url = s.test_database_url.get_secret_value()
    db = make_url(url).database or ""
    if not db.endswith("_test"):
        raise SystemExit("TEST_DATABASE_URL must name a *_test database: refusing.")
    if s.database_url is not None and make_url(s.database_url.get_secret_value()).database == db:
        raise SystemExit("TEST_DATABASE_URL equals DATABASE_URL: refusing.")
    return url


def prepare() -> None:
    password = os.environ.get("E2E_PASSWORD", "")
    if len(password) < 12:
        raise SystemExit("Set E2E_PASSWORD (12+ characters) for the synthetic e2e accounts.")
    url = _test_url()
    from tests.conftest import reset_schema  # the guarded reset used by the test suite (refuses non-_test names)

    settings = Settings(_env_file=None, app_env="test", database_url=None, test_database_url=None)
    engine = build_engine(url, settings, null_pool=True)
    try:
        reset_schema(url, engine)
        ids = {}
        for email, name, role, active in ACCOUNTS:
            ids[email] = create_user(engine, Settings(), email=email, name=name, role=role, password=password)
            if not active:
                with engine.begin() as c:
                    c.execute(text("UPDATE users SET is_active = 0 WHERE id = :i"), {"i": ids[email]})
    finally:
        engine.dispose()
    print(json.dumps({"database": make_url(url).database, "users": ids}))


def serve() -> int:
    port = int(os.environ.get("E2E_PORT", "8010"))  # never 8000: a developer's own backend (on nishjay_dev) may run there
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            raise SystemExit(f"Port {port} is already in use: refusing to start (the e2e test could reach the wrong server).")
    # DATABASE_URL -> the test database for this process only. TEST_DATABASE_URL is blanked so the settings
    # cross-check (the two must differ) passes; APP_ENV=test lets the e2e test verify which server it reached.
    # Task 08: the in-process investigation worker runs here too (tests under pytest drive it explicitly instead).
    env = dict(os.environ, DATABASE_URL=_test_url(), TEST_DATABASE_URL="", APP_ENV="test", APP_TABLE_OVERRIDES="", INVESTIGATION_WORKER="embedded", INVESTIGATION_POLL_SECONDS="0.5")
    cmd = [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1", "--port", str(port), "--reload"]
    print("starting:", " ".join(cmd[1:]), "(DATABASE_URL -> the *_test database, APP_ENV=test)", flush=True)
    return subprocess.call(cmd, cwd=BACKEND, env=env)


if __name__ == "__main__":
    {"prepare": prepare, "serve": serve}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
