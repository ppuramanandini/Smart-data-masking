"""Real MySQL: migration 0002 retires the 'compliance'/'dba' roles safely."""

from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import inspect, text

from tests.conftest import alembic_config, reset_schema


@pytest.fixture
def at_0001(mysql_url, mysql_engine):
    """Schema at revision 0001 with the prototype's 7 roles and placeholder staff, as a 01B database had."""
    reset_schema(mysql_url, mysql_engine)
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0001")
    with mysql_engine.begin() as c:
        roles = {r.code: r.id for r in c.execute(text("SELECT code, id FROM roles"))}
        assert set(roles) == {"admin", "support", "analyst", "fraud", "loan", "compliance", "dba"}
        for email, code in [("compliance@nishjay.demo", "compliance"), ("dba@nishjay.demo", "dba"), ("admin@nishjay.demo", "admin")]:
            c.execute(text("INSERT INTO users (email, full_name, role_id) VALUES (:e, 'Placeholder', :r)"), {"e": email, "r": roles[code]})
        cid = c.execute(
            text("INSERT INTO customers (customer_ref, full_name, phone, email, account_number, balance, segment, risk_level) "
                 "VALUES ('CUS-M1', 'Mig Test', '+91 0', 'm@example.test', '1', :b, 'retail', 'low')"), {"b": Decimal("1")}
        ).lastrowid  # fmt: skip
        reviewer = c.execute(text("SELECT id FROM users WHERE email='compliance@nishjay.demo'")).scalar_one()
        c.execute(
            text("INSERT INTO kyc_documents (document_ref, customer_id, document_type, document_number, status, submitted_at, verified_by_user_id) "
                 "VALUES ('KYC-M1', :c, 'pan', 'ABCZE1234F', 'verified', '2026-10-01 10:00:00', :u)"), {"c": cid, "u": reviewer}
        )  # fmt: skip
    yield mysql_engine
    with mysql_engine.begin() as c:
        c.exec_driver_sql("DELETE FROM kyc_documents")
        c.exec_driver_sql("DELETE FROM customers")
        c.exec_driver_sql("DELETE FROM users")
    reset_schema(mysql_url, mysql_engine)


def _q(engine, sql):  # noqa: ANN001
    with engine.connect() as c:
        return c.execute(text(sql)).all()


def test_upgrade_retires_roles_and_keeps_business_data(mysql_url, at_0001):
    command.upgrade(alembic_config(mysql_url), "0002")
    assert sorted(r[0] for r in _q(at_0001, "SELECT code FROM roles")) == ["admin", "analyst", "fraud", "loan", "support"]
    assert [r[0] for r in _q(at_0001, "SELECT email FROM users")] == ["admin@nishjay.demo"]
    kyc = _q(at_0001, "SELECT document_ref, verified_by_user_id FROM kyc_documents")
    assert kyc == [("KYC-M1", None)]  # row kept; reference to the removed placeholder nulled (ON DELETE SET NULL)
    with at_0001.begin() as c, pytest.raises(Exception) as exc:
        c.execute(text("INSERT INTO roles (code, name) VALUES ('dba', 'x')"))
    assert exc.value.orig.args[0] == 3819  # CHECK now rejects retired codes


def test_upgrade_refuses_when_a_retired_role_user_has_a_password(mysql_url, at_0001):
    with at_0001.begin() as c:
        c.execute(text("UPDATE users SET password_hash='$argon2id$placeholder' WHERE email='dba@nishjay.demo'"))
    with pytest.raises(RuntimeError, match="Refusing to retire"):
        command.upgrade(alembic_config(mysql_url), "0002")
    # Nothing changed: still revision 0001, all 7 roles and all 3 users, no auth tables.
    assert _q(at_0001, "SELECT version_num FROM alembic_version") == [("0001",)]
    assert len(_q(at_0001, "SELECT id FROM roles")) == 7 and len(_q(at_0001, "SELECT id FROM users")) == 3
    assert "auth_sessions" not in inspect(at_0001).get_table_names()


def test_downgrade_of_0002_refuses_when_auth_tables_hold_data(mysql_url, at_0001):
    command.upgrade(alembic_config(mysql_url), "0002")
    with at_0001.begin() as c:
        c.execute(text("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES ('2026-10-29 09:00:00', 'logout', 'success')"))
    with pytest.raises(RuntimeError, match="audit_events"):
        command.downgrade(alembic_config(mysql_url), "0001")
    assert "audit_events" in inspect(at_0001).get_table_names()
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0001")
    assert {"compliance", "dba"} <= {r[0] for r in _q(at_0001, "SELECT code FROM roles")}
