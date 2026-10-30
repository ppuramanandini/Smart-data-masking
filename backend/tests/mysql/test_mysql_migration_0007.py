"""Real MySQL: migration 0007 (Data Analyst workspace) upgrades cleanly, keeps data, and refuses to drop data."""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import inspect, text

from tests.conftest import HEAD_REVISION, alembic_config, reset_schema

NEW_TABLES = {"analyst_saved_queries", "analyst_query_runs", "analyst_exports"}


@pytest.fixture
def db(mysql_url, mysql_engine):
    reset_schema(mysql_url, mysql_engine)
    yield mysql_engine
    reset_schema(mysql_url, mysql_engine)


def _version(engine) -> str:  # noqa: ANN001
    with engine.connect() as c:
        return c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _user(db) -> int:  # noqa: ANN001
    with db.begin() as c:
        role = c.execute(text("SELECT id FROM roles WHERE code = 'analyst'")).scalar_one()
        return c.execute(text("INSERT INTO users (email, full_name, role_id) VALUES ('m7@nishjay.test', 'T', :r)"), {"r": role}).lastrowid


def test_head_creates_empty_analyst_tables_and_widens_checks(db):
    assert _version(db) == HEAD_REVISION  # 0007 or later (Task 07 added 0008)
    assert NEW_TABLES <= set(inspect(db).get_table_names())
    uid = _user(db)
    with db.begin() as c:
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'query_run', 'success')")
        c.exec_driver_sql(f"INSERT INTO notifications (user_id, category, message, link_type, created_at) VALUES ({uid}, 'inference_risk', 'm', 'query_run', NOW())")
        c.exec_driver_sql(
            "INSERT INTO analyst_query_runs (user_id, mode, source, tables, sql_text, status, row_count, duration_ms, suppressed_groups, created_at)"
            f" VALUES ({uid}, 'sql', 'nishjay_business', '[\"loans\"]', 'SELECT 1', 'succeeded', 0, 1, 0, NOW())"
        )
    for bad in (
        "INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'made_up', 'success')",
        f"INSERT INTO analyst_query_runs (user_id, mode, source, tables, sql_text, status, row_count, duration_ms, suppressed_groups, created_at) VALUES ({uid}, 'sql', 's', '[]', 'x', 'hacked', 0, 0, 0, NOW())",
        f"INSERT INTO analyst_query_runs (user_id, mode, source, tables, sql_text, status, row_count, duration_ms, suppressed_groups, created_at) VALUES ({uid}, 'sql', 's', '[]', 'x', 'failed', -1, 0, 0, NOW())",
        f"INSERT INTO analyst_exports (user_id, format, status, row_count, created_at) VALUES ({uid}, 'pdf', 'completed', 0, NOW())",
    ):
        with pytest.raises(Exception, match="(?i)check"):
            with db.begin() as c:
                c.exec_driver_sql(bad)
    with db.begin() as c:
        for t in ("analyst_query_runs", "notifications", "audit_events", "users"):
            c.exec_driver_sql(f"DELETE FROM {t}")


def test_downgrade_refuses_while_analyst_data_exists(mysql_url, db):
    uid = _user(db)
    with db.begin() as c:
        c.exec_driver_sql(f"INSERT INTO analyst_saved_queries (owner_user_id, name, source, sql_text, created_at, updated_at) VALUES ({uid}, 'q', 's', 'SELECT 1', NOW(), NOW())")
    with pytest.raises(RuntimeError, match="analyst_saved_queries contains rows"):
        command.downgrade(alembic_config(mysql_url), "0006")
    assert _version(db) == "0007"
    with db.begin() as c:
        c.exec_driver_sql("DELETE FROM analyst_saved_queries")
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'data_export', 'success')")
    with pytest.raises(RuntimeError, match="Task 06 analyst events"):
        command.downgrade(alembic_config(mysql_url), "0006")
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0006")
    assert _version(db) == "0006" and not NEW_TABLES & set(inspect(db).get_table_names())
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
    command.upgrade(alembic_config(mysql_url), "head")
    with db.begin() as c:
        c.exec_driver_sql("DELETE FROM users")


def test_upgrade_from_0006_keeps_rows(mysql_url, db):
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0006")
    with db.begin() as c:
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'blind_check', 'success')")
    command.upgrade(alembic_config(mysql_url), "head")
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM audit_events WHERE event_type = 'blind_check'")).scalar_one() == 1


def test_models_match_the_migrated_schema(mysql_url, db):
    command.check(alembic_config(mysql_url))
