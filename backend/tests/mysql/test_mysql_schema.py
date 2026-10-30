"""Real MySQL: migration result, drift check, constraint enforcement, downgrade guard. Marker: mysql."""

from decimal import Decimal

import pytest
from alembic import command
from sqlalchemy import inspect, insert, text
from sqlalchemy.exc import DBAPIError, IntegrityError, StatementError

from app.models import Customer, Role, Transaction
from tests.conftest import HEAD_REVISION, alembic_config

EXPECTED = {"roles", "users", "customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes",
            "auth_sessions", "login_attempts", "audit_events", "privacy_policy_rules",
            "datasets", "dataset_pii_findings", "dataset_staging_rows",  # Task 04, 0005
            "support_tasks", "support_task_notes", "notifications", "temporary_access_requests",  # Task 05, 0006
            "analyst_saved_queries", "analyst_query_runs", "analyst_exports",  # Task 06, 0007
            "accounts", "fraud_alerts",  # Task 07, 0008
            "fraud_cases", "fraud_case_events", "investigation_batches", "investigation_executions", "investigation_events", "investigation_checks", "investigation_batch_items", "fraud_case_resolutions", "knowledge_documents", "knowledge_files", "knowledge_chunks"}  # fmt: skip  (Task 08, 0009)

CUSTOMER = {
    "customer_ref": "CUS-T1", "full_name": "Test Person", "phone": "+91 90000 00000", "email": "t@example.test",
    "account_number": "1000000001", "card_number": None, "balance": Decimal("10.00"), "segment": "retail", "risk_level": "low",
}  # fmt: skip


def test_server_is_mysql_8(mysql_engine):
    with mysql_engine.connect() as c:
        version = c.execute(text("SELECT VERSION()")).scalar_one()
    assert version.startswith("8."), version


def test_migration_creates_all_tables_innodb_utf8mb4(mysql_engine):
    assert EXPECTED | {"alembic_version"} == set(inspect(mysql_engine).get_table_names())
    db = mysql_engine.url.database
    with mysql_engine.connect() as c:
        rows = c.execute(
            text("SELECT TABLE_NAME, ENGINE, TABLE_COLLATION FROM information_schema.TABLES WHERE TABLE_SCHEMA=:db"),
            {"db": db},
        ).all()
        version = c.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        checks = c.execute(
            text("SELECT COUNT(*) FROM information_schema.TABLE_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=:db AND CONSTRAINT_TYPE='CHECK'"),
            {"db": db},
        ).scalar_one()
        fks = c.execute(
            text("SELECT COUNT(*) FROM information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=:db"), {"db": db}
        ).scalar_one()
    assert all(r.ENGINE == "InnoDB" and r.TABLE_COLLATION == "utf8mb4_0900_ai_ci" for r in rows)
    assert version == HEAD_REVISION
    assert checks == 78 and fks == 60  # 0001: 18 / 10; 0002 adds 3 / 3; 0003 adds 7 / 0; 0004 replaces 1 / 0; 0005 adds 5 / 4; 0006 adds 15 / 13; 0007 adds 6 / 5; 0008 adds 8 / 3; 0009 adds 16 / 22


def test_models_match_migrated_schema(mysql_url, mysql_engine):
    command.check(alembic_config(mysql_url))  # raises if autogenerate would produce any operation


@pytest.mark.parametrize("bad", [{"segment": "gold"}, {"risk_level": "extreme"}])
def test_invalid_enum_rejected_by_application_layer(mysql_engine, bad):
    # SQLAlchemy validates enum strings before sending anything to MySQL.
    with pytest.raises(StatementError, match="not among the defined enum values"):
        with mysql_engine.begin() as c:
            c.execute(insert(Customer.__table__).values(**(CUSTOMER | bad)))


@pytest.mark.parametrize(
    "column,value",
    [("segment", "'gold'"), ("risk_level", "'severe'"), ("balance", "-1.00")],
)
def test_check_constraints_enforced_by_mysql_itself(mysql_engine, column, value):
    # Raw SQL bypasses the ORM entirely: this proves the database CHECK constraint is active.
    cols = {"customer_ref": "'CUS-T1'", "full_name": "'T'", "phone": "'+91 0'", "email": "'t@example.test'",
            "account_number": "'1'", "balance": "10.00", "segment": "'retail'", "risk_level": "'low'"}  # fmt: skip
    cols[column] = value
    sql = f"INSERT INTO customers ({', '.join(cols)}) VALUES ({', '.join(cols.values())})"
    with pytest.raises(DBAPIError) as exc:
        with mysql_engine.begin() as c:
            c.exec_driver_sql(sql)
    assert exc.value.orig.args[0] == 3819  # ER_CHECK_CONSTRAINT_VIOLATED


def test_amount_must_be_positive_and_fk_enforced(mysql_engine):
    with mysql_engine.connect() as c:
        tx = c.begin()
        cid = c.execute(insert(Customer.__table__).values(**CUSTOMER)).inserted_primary_key[0]
        row = {"txn_ref": "TXN-T1", "customer_id": cid, "txn_type": "debit", "channel": "upi",
               "amount": Decimal("0.00"), "status": "completed", "occurred_at": "2026-10-27 10:00:00"}  # fmt: skip
        with pytest.raises(DBAPIError) as e1:
            with c.begin_nested():
                c.execute(insert(Transaction.__table__).values(**row))
        assert e1.value.orig.args[0] == 3819
        with pytest.raises(IntegrityError):  # unknown customer -> FK violation
            with c.begin_nested():
                c.execute(insert(Transaction.__table__).values(**(row | {"amount": Decimal("5.00"), "customer_id": cid + 999})))
        with pytest.raises(IntegrityError):  # duplicate business key
            with c.begin_nested():
                c.execute(insert(Customer.__table__).values(**CUSTOMER))
        tx.rollback()
    with mysql_engine.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM customers")).scalar_one() == 0


def test_downgrade_refuses_when_data_present(mysql_url, mysql_engine):
    with mysql_engine.begin() as c:
        c.execute(insert(Customer.__table__).values(**CUSTOMER))  # roles are reference data now; use a customer
    with pytest.raises(RuntimeError, match="Refusing to downgrade"):
        command.downgrade(alembic_config(mysql_url), "base")
    assert "customers" in inspect(mysql_engine).get_table_names()  # nothing dropped by 0001
    with mysql_engine.begin() as c:
        c.execute(text("DELETE FROM customers"))


def test_round_trip_downgrade_and_upgrade(mysql_url, mysql_engine):
    command.downgrade(alembic_config(mysql_url), "base")
    assert set(inspect(mysql_engine).get_table_names()) == {"alembic_version"}
    command.upgrade(alembic_config(mysql_url), "head")
    assert EXPECTED <= set(inspect(mysql_engine).get_table_names())
