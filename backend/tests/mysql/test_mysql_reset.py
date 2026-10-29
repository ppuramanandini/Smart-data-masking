"""Real MySQL: the test-database reset is repeatable from any state, including a half-applied migration."""

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from tests.conftest import HEAD_REVISION, KNOWN_TABLES, REVISION_TABLES, alembic_config, reset_schema


def _state(engine):  # noqa: ANN001
    with engine.connect() as c:
        tables = set(inspect(c).get_table_names())
        version = c.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    return version, tables


def _assert_at_head(engine):  # noqa: ANN001
    version, tables = _state(engine)
    assert version == [HEAD_REVISION]
    assert tables == KNOWN_TABLES


def test_reset_recovers_from_an_interrupted_0002_downgrade(mysql_url, mysql_engine):
    # Reproduces the failure seen after the MySQL service stopped mid-run: auth_sessions dropped,
    # alembic_version still at 0002 (MySQL DDL commits immediately).
    reset_schema(mysql_url, mysql_engine)
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0002")
    with mysql_engine.begin() as c:
        c.exec_driver_sql("DROP TABLE auth_sessions")
    with pytest.raises(Exception, match="auth_sessions"):
        command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "base")  # the original failure
    reset_schema(mysql_url, mysql_engine)
    _assert_at_head(mysql_engine)


def test_reset_recovers_from_tables_left_by_an_interrupted_upgrade(mysql_url, mysql_engine):
    reset_schema(mysql_url, mysql_engine)
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0002")
    with mysql_engine.begin() as c:  # 0003 created its table, then stopped before stamping
        c.exec_driver_sql("CREATE TABLE privacy_policy_rules (id INT PRIMARY KEY)")
    reset_schema(mysql_url, mysql_engine)
    _assert_at_head(mysql_engine)


@pytest.mark.parametrize("revision", ["base", "0001", "0002", "0003", "0004", "0005"])
def test_reset_is_repeatable_from_every_consistent_revision(mysql_url, mysql_engine, revision):
    reset_schema(mysql_url, mysql_engine)
    command.downgrade(alembic_config(mysql_url, allow_data_loss=True), revision)
    version, tables = _state(mysql_engine) if revision != "base" else ([], set(inspect(mysql_engine).get_table_names()))
    assert tables - {"alembic_version"} == REVISION_TABLES[None if revision == "base" else revision]
    reset_schema(mysql_url, mysql_engine)
    reset_schema(mysql_url, mysql_engine)
    _assert_at_head(mysql_engine)


def test_reset_refuses_a_database_not_named_test_before_connecting():
    # No server is contacted: the name check runs first, so the development database is never touched.
    engine = create_engine("mysql+pymysql://nobody@127.0.0.1:1/nishjay_dev")
    with pytest.raises(AssertionError, match="must end with _test"):
        reset_schema("mysql+pymysql://nobody@127.0.0.1:1/nishjay_dev", engine)
