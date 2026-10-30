"""Real MySQL: migration 0006 (Customer Support workspace) upgrades cleanly, its CHECK constraints enforce the
dual-approval invariants, and its downgrade refuses to drop data by accident."""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import inspect, text

from tests.conftest import HEAD_REVISION, alembic_config, reset_schema

NEW_TABLES = {"support_tasks", "support_task_notes", "notifications", "temporary_access_requests"}


@pytest.fixture
def db(mysql_url, mysql_engine):
    reset_schema(mysql_url, mysql_engine)
    yield mysql_engine
    reset_schema(mysql_url, mysql_engine)


def _version(engine) -> str:  # noqa: ANN001
    with engine.connect() as c:
        return c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def _users(db, n: int) -> list[int]:  # noqa: ANN001
    ids = []
    with db.begin() as c:
        role = c.execute(text("SELECT id FROM roles WHERE code = 'admin'")).scalar_one()
        for i in range(n):
            ids.append(c.execute(text("INSERT INTO users (email, full_name, role_id) VALUES (:e, 'T', :r)"),
                                 {"e": f"m6.{i}@nishjay.test", "r": role}).lastrowid)  # fmt: skip
    return ids


def _request_sql(**cols: object) -> str:
    base = {"requester_user_id": None, "resource": "'customers'", "record_id": 1, "fields": "'[\"phone\"]'", "reason": "'r'",
            "requested_minutes": 30, "status": "'pending'", "requested_at": "NOW()"} | cols  # fmt: skip
    return f"INSERT INTO temporary_access_requests ({', '.join(base)}) VALUES ({', '.join(str(v) for v in base.values())})"


def test_head_creates_the_empty_support_tables(db):
    assert _version(db) == HEAD_REVISION  # 0006 or later (Task 06 added 0007 on top)
    assert NEW_TABLES <= set(inspect(db).get_table_names())
    with db.connect() as c:
        for t in NEW_TABLES:
            assert c.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar_one() == 0


def test_database_enforces_the_dual_approval_invariants(db):
    req, a1, a2 = _users(db, 3)
    bad = [
        _request_sql(requester_user_id=req, requested_minutes=31),  # over the 30-minute maximum
        _request_sql(requester_user_id=req, resource="'users'"),  # not an allowed dataset
        _request_sql(requester_user_id=req, approver1_user_id=req, approver1_decision="'approve'"),  # self-approval
        _request_sql(requester_user_id=req, approver1_user_id=a1, approver1_decision="'approve'",
                     approver2_user_id=a1, approver2_decision="'approve'"),  # same approver twice
        _request_sql(requester_user_id=req, approver1_user_id=a1, approver1_decision="'approve'", status="'approved'",
                     granted_at="NOW()", expires_at="NOW() + INTERVAL 30 MINUTE"),  # granted after one approval
        _request_sql(requester_user_id=req, approver1_user_id=a1, approver1_decision="'approve'", approver2_user_id=a2,
                     approver2_decision="'approve'", status="'approved'", granted_at="NOW()",
                     expires_at="NOW() + INTERVAL 31 MINUTE"),  # grant longer than 30 minutes
        _request_sql(requester_user_id=req, status="'approved'"),  # approved without a grant
        _request_sql(requester_user_id=req, approver2_user_id=a2, approver2_decision="'approve'"),  # second slot first
    ]  # fmt: skip
    for sql in bad:
        with pytest.raises(Exception, match="(?i)check"):
            with db.begin() as c:
                c.exec_driver_sql(sql)
    with db.begin() as c:  # the valid shape is accepted
        c.exec_driver_sql(_request_sql(
            requester_user_id=req, approver1_user_id=a1, approver1_decision="'approve'", approver2_user_id=a2,
            approver2_decision="'approve'", status="'approved'", granted_at="NOW()", expires_at="NOW() + INTERVAL 30 MINUTE",
        ))  # fmt: skip
        c.exec_driver_sql("DELETE FROM temporary_access_requests")
        c.exec_driver_sql("DELETE FROM users")


def test_downgrade_refuses_while_support_tables_hold_data(mysql_url, db):
    (uid,) = _users(db, 1)
    with db.begin() as c:
        c.exec_driver_sql(
            f"INSERT INTO notifications (user_id, category, message, link_type, created_at) VALUES ({uid}, 'assignment', 'm', 'none', NOW())"
        )
    with pytest.raises(RuntimeError, match="notifications contains rows"):
        command.downgrade(alembic_config(mysql_url), "0005")
    assert _version(db) == "0006"  # nothing changed (the check runs before any DDL)
    with db.begin() as c:
        c.exec_driver_sql("DELETE FROM notifications")
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'blind_check', 'success')")
    with pytest.raises(RuntimeError, match="Task 05 support events"):
        command.downgrade(alembic_config(mysql_url), "0005")
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0005")
    assert _version(db) == "0005" and not NEW_TABLES & set(inspect(db).get_table_names())
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM audit_events WHERE event_type = 'blind_check'")).scalar_one() == 0
        assert c.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1  # other data untouched
    command.upgrade(alembic_config(mysql_url), "head")
    assert _version(db) == HEAD_REVISION
    with db.begin() as c:
        c.exec_driver_sql("DELETE FROM users")


def test_upgrade_from_0005_keeps_existing_rows_and_crm_notes(mysql_url, db):
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0005")
    with db.begin() as c:
        c.exec_driver_sql("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES (NOW(), 'policy_changed', 'success')")
    cols_before = [col["name"] for col in inspect(db).get_columns("crm_notes")]
    command.upgrade(alembic_config(mysql_url), "head")
    assert [col["name"] for col in inspect(db).get_columns("crm_notes")] == cols_before
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM audit_events WHERE event_type = 'policy_changed'")).scalar_one() == 1


def test_models_match_the_migrated_schema(mysql_url, db):
    command.check(alembic_config(mysql_url))  # raises if autogenerate finds any difference
