"""Real MySQL: migration 0005 (dataset registry) upgrades cleanly and refuses to drop data by accident."""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import inspect, text

from tests.conftest import HEAD_REVISION, alembic_config, reset_schema


@pytest.fixture
def db(mysql_url, mysql_engine):
    reset_schema(mysql_url, mysql_engine)
    yield mysql_engine
    reset_schema(mysql_url, mysql_engine)


def _version(engine) -> str:  # noqa: ANN001
    with engine.connect() as c:
        return c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_head_creates_empty_registry_tables(db):
    assert _version(db) == HEAD_REVISION  # 0005 or later (Task 05 added 0006 on top)
    tables = set(inspect(db).get_table_names())
    assert {"datasets", "dataset_pii_findings", "dataset_staging_rows"} <= tables
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM datasets")).scalar_one() == 0
    uniques = {u["name"] for u in inspect(db).get_unique_constraints("datasets")}
    assert "uq_datasets_dedupe_key" in uniques


def test_check_constraints_guard_the_registry(db):
    base = ("INSERT INTO datasets (display_name, resource, content_sha256, size_bytes, row_count, column_count, status, "
            "validation_status, error_count, pii_scan_status, import_attempts) VALUES ('x', '{r}', REPEAT('a', 64), 1, 1, 1, "
            "'{s}', 'passed', 0, 'completed', 0)")  # fmt: skip
    for resource, status in (("users", "validated"), ("customers", "hacked")):
        with pytest.raises(Exception, match="(?i)check"):
            with db.begin() as c:
                c.exec_driver_sql(base.format(r=resource, s=status))
    with pytest.raises(Exception, match="(?i)check"):
        with db.begin() as c:
            c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'made_up', 'success')")


def test_downgrade_refuses_while_the_registry_holds_data(mysql_url, db):
    with db.begin() as c:
        c.exec_driver_sql(
            "INSERT INTO datasets (display_name, resource, content_sha256, size_bytes, row_count, column_count, status, "
            "validation_status, error_count, pii_scan_status, import_attempts) VALUES ('x', 'customers', REPEAT('a', 64), "
            "1, 1, 1, 'rejected', 'failed', 1, 'not_run', 0)"
        )
    with pytest.raises(RuntimeError, match="Refusing to downgrade: datasets contains uploads"):
        command.downgrade(alembic_config(mysql_url), "0004")
    assert _version(db) == "0005"  # nothing changed (the check runs before any DDL)
    with db.begin() as c:
        c.exec_driver_sql("DELETE FROM datasets")
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'policy_changed', 'success')")
    with pytest.raises(RuntimeError, match="Task 04 admin events"):
        command.downgrade(alembic_config(mysql_url), "0004")
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0004")
    assert _version(db) == "0004" and "datasets" not in inspect(db).get_table_names()
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM audit_events WHERE event_type = 'policy_changed'")).scalar_one() == 0
    command.upgrade(alembic_config(mysql_url), "head")
    assert _version(db) == HEAD_REVISION


def test_upgrade_from_0004_keeps_existing_rows(mysql_url, db):
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0004")
    with db.begin() as c:
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'login_failed', 'failure')")
        c.exec_driver_sql(
            "INSERT INTO privacy_policy_rules (role_code, resource, field_name, operation, effect, strategy) "
            "VALUES ('support', 'customers', 'email', 'read', 'allow', 'sanitize')"
        )
    command.upgrade(alembic_config(mysql_url), "head")
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM audit_events WHERE event_type = 'login_failed'")).scalar_one() == 1
        assert c.execute(text("SELECT COUNT(*) FROM privacy_policy_rules")).scalar_one() == 1
