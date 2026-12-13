"""Shared fixtures.

Unit tests never read the developer's ``backend/.env`` (they build ``Settings(_env_file=None, ...)``).

MySQL integration tests (``tests/mysql/``, marker ``mysql``) need ``TEST_DATABASE_URL``, from the
environment or ``backend/.env``. Its database name must end in ``_test``. If it is missing the tests
are SKIPPED with an explicit reason and a banner at the end of the run. ``--require-mysql`` (or
``NISHJAY_REQUIRE_MYSQL=1``) turns that into a failure.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import Engine, inspect, text

from datetime import datetime, timedelta

from app.core.clock import Clock
from app.core.config import BACKEND_DIR, Settings
from app.db.session import build_engine

_TABLES_0001 = frozenset({"roles", "users", "customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes"})
_TABLES_0002 = _TABLES_0001 | {"auth_sessions", "login_attempts", "audit_events"}  # Task 01C
_TABLES_0003 = _TABLES_0002 | {"privacy_policy_rules"}  # Task 02
_TABLES_0005 = _TABLES_0003 | {"datasets", "dataset_pii_findings", "dataset_staging_rows"}  # Task 04
_TABLES_0006 = _TABLES_0005 | {"support_tasks", "support_task_notes", "notifications", "temporary_access_requests"}  # Task 05
_TABLES_0007 = _TABLES_0006 | {"analyst_saved_queries", "analyst_query_runs", "analyst_exports"}  # Task 06
_TABLES_0008 = _TABLES_0007 | {"accounts", "fraud_alerts"}  # Task 07
_TABLES_0009 = _TABLES_0008 | {"fraud_cases", "fraud_case_events", "investigation_batches", "investigation_executions", "investigation_events", "investigation_checks", "investigation_batch_items", "fraud_case_resolutions", "knowledge_documents", "knowledge_files", "knowledge_chunks"}  # Task 08
# Tables that exist when ``alembic_version`` records each revision (None = base, no tables).
REVISION_TABLES: dict[str | None, frozenset[str]] = {
    None: frozenset(), "0001": _TABLES_0001, "0002": _TABLES_0002, "0003": _TABLES_0003, "0004": _TABLES_0003,
    "0005": _TABLES_0005, "0006": _TABLES_0006, "0007": _TABLES_0007, "0008": _TABLES_0008, "0009": _TABLES_0009, "0010": _TABLES_0009, "0011": _TABLES_0009,  # 0010/0011: CHECK only
}  # fmt: skip
HEAD_REVISION = "0011"
KNOWN_TABLES = {"alembic_version"} | _TABLES_0009

_mysql_skipped: list[str] = []


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--require-mysql",
        action="store_true",
        default=False,
        help="fail (instead of skip) when the MySQL integration database is not configured",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    mysql_dir = Path(__file__).parent / "mysql"
    for item in items:
        if mysql_dir in Path(str(item.fspath)).parents:
            item.add_marker(pytest.mark.mysql)


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.skipped and "mysql" in report.keywords and report.when in ("setup", "call"):
        _mysql_skipped.append(report.nodeid)


def pytest_terminal_summary(terminalreporter, exitstatus, config) -> None:  # noqa: ANN001
    if _mysql_skipped:
        tr = terminalreporter
        tr.write_sep("!", "MySQL INTEGRATION TESTS NOT RUN", red=True, bold=True)
        tr.write_line(f"{len(_mysql_skipped)} MySQL test(s) were SKIPPED: database persistence was NOT verified.")
        tr.write_line("Set TEST_DATABASE_URL (see backend/.env.example) and re-run, or use --require-mysql.")


def _require_mysql(config: pytest.Config) -> bool:
    return bool(config.getoption("--require-mysql")) or os.environ.get("NISHJAY_REQUIRE_MYSQL") == "1"


SETTINGS_ENV_VARS = (
    "APP_ENV", "DATABASE_URL", "TEST_DATABASE_URL", "CORS_ORIGINS",
    "DB_POOL_SIZE", "DB_POOL_RECYCLE_SECONDS", "DB_CONNECT_TIMEOUT_SECONDS",
)  # fmt: skip


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Remove every NISHJAY setting from the process environment for one test."""
    for var in SETTINGS_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


@pytest.fixture
def make_settings(clean_env: pytest.MonkeyPatch):
    """Build Settings from explicit values only: ignores backend/.env AND the process environment,
    so a DATABASE_URL set in your shell can never change a unit test's outcome."""

    def _make(**overrides) -> Settings:
        return Settings(_env_file=None, **overrides)

    return _make


# ---------------------------------------------------------------------------- MySQL helpers


@pytest.fixture(scope="session")
def mysql_url(request: pytest.FixtureRequest) -> str:
    try:
        env_url = os.environ.get("TEST_DATABASE_URL")
        settings = Settings(_env_file=None, test_database_url=env_url) if env_url else Settings()
    except ValidationError as exc:
        pytest.fail(f"Invalid MySQL test configuration:\n{exc}", pytrace=False)
    if settings.test_database_url is None:
        msg = "MySQL integration test NOT RUN: TEST_DATABASE_URL is not set"
        if _require_mysql(request.config):
            pytest.fail(msg + " (and --require-mysql was given)", pytrace=False)
        pytest.skip(msg)
    return settings.test_database_url.get_secret_value()


def alembic_config(url: str, *, allow_data_loss: bool = False) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logger"] = False
    cfg.cmd_opts = argparse.Namespace(x=["allow_data_loss=true"] if allow_data_loss else [])
    return cfg


def _assert_only_our_tables(engine: Engine) -> None:
    db = engine.url.database or ""
    assert db.endswith("_test"), f"refusing to use database '{db}': name must end with _test"
    existing = set(inspect(engine).get_table_names())
    foreign = existing - KNOWN_TABLES
    if foreign:
        pytest.fail(
            f"Test database '{db}' contains tables this project did not create: {sorted(foreign)}. "
            "Refusing to touch it. Use an empty, dedicated *_test database.",
            pytrace=False,
        )


def _schema_matches_recorded_revision(engine: Engine) -> bool:
    with engine.connect() as c:
        tables = set(inspect(c).get_table_names())
        revision = None
        if "alembic_version" in tables:
            versions = c.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
            if len(versions) > 1:
                return False
            revision = versions[0] if versions else None
    expected = REVISION_TABLES.get(revision)
    return expected is not None and tables - {"alembic_version"} == expected


def _drop_project_tables(engine: Engine) -> None:
    """Drop this project's tables from the *_test database (never anything else)."""
    _assert_only_our_tables(engine)
    with engine.begin() as c:
        existing = set(inspect(c).get_table_names()) & KNOWN_TABLES
        c.exec_driver_sql("SET FOREIGN_KEY_CHECKS = 0")
        try:
            for table in sorted(existing):
                c.exec_driver_sql(f"DROP TABLE `{table}`")  # names come from KNOWN_TABLES, not from the database
        finally:
            c.exec_driver_sql("SET FOREIGN_KEY_CHECKS = 1")


def reset_schema(url: str, engine: Engine) -> None:
    """Bring the dedicated *_test database to a clean, migrated state.

    MySQL DDL is not transactional: a migration interrupted part-way (for example by the server stopping)
    leaves tables created or dropped while ``alembic_version`` still names the old revision, and replaying
    the downgrade then fails ("Unknown table"). Only in that case are this project's tables dropped
    directly; a consistent schema still goes through every downgrade, so downgrade bugs keep failing.
    """
    _assert_only_our_tables(engine)
    if not _schema_matches_recorded_revision(engine):
        _drop_project_tables(engine)
    command.downgrade(alembic_config(url, allow_data_loss=True), "base")
    command.upgrade(alembic_config(url), "head")


@pytest.fixture(scope="module")
def mysql_engine(mysql_url: str) -> Iterator[Engine]:
    engine = build_engine(
        mysql_url, Settings(_env_file=None, app_env="test", database_url=None, test_database_url=None), null_pool=True
    )
    try:
        reset_schema(mysql_url, engine)
        yield engine
        _assert_only_our_tables(engine)
        command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "base")
    finally:
        engine.dispose()


# ---------------------------------------------------------------------------- auth helpers


class FakeClock(Clock):
    """Deterministic, manually advanced clock (naive UTC)."""

    def __init__(self, start: datetime = datetime(2026, 10, 29, 9, 0, 0)) -> None:
        self.t = start

    def now(self) -> datetime:
        return self.t

    def advance(self, **kwargs: float) -> None:
        self.t = self.t + timedelta(**kwargs)


# Argon2 at its cheapest so the suite stays fast. Allowed only because app_env="test".
FAST_ARGON2 = {"argon2_time_cost": 1, "argon2_memory_kib": 1024, "argon2_parallelism": 1}


def test_settings(**overrides) -> Settings:
    base = {"app_env": "test", "database_url": None, "test_database_url": None, **FAST_ARGON2}
    return Settings(_env_file=None, **(base | overrides))


test_settings.__test__ = False  # not a test function
