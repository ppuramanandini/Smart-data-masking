from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import NullPool, QueuePool

from app.db.session import Database, DatabaseNotConfiguredError, build_engine
from app.main import create_app

URL = "mysql+pymysql://u:pw@127.0.0.1:3306/nishjay_dev"


def test_unconfigured_database_raises_clear_error(make_settings):
    db = Database(make_settings())
    assert db.configured is False
    with pytest.raises(DatabaseNotConfiguredError):
        _ = db.engine
    with pytest.raises(DatabaseNotConfiguredError):
        next(db.session_scope())
    assert db.check().status == "not_configured"


def test_engine_is_lazy_and_created_once(make_settings):
    db = Database(make_settings(database_url=URL))
    assert db.engine_created is False  # constructing does not connect or build an engine
    first = db.engine
    assert db.engine is first
    db.dispose()
    assert db.engine_created is False


def test_app_startup_does_not_create_engine(make_settings):
    with TestClient(create_app(make_settings(database_url=URL))) as c:
        c.get("/health")
        assert c.app.state.database.engine_created is False


def test_engine_options(make_settings):
    s = make_settings(db_pool_size=3, db_connect_timeout_seconds=7)
    e = build_engine(URL, s)
    try:
        assert e.dialect.name == "mysql" and e.dialect.driver == "pymysql"
        assert isinstance(e.pool, QueuePool) and e.pool.size() == 3
        assert e.pool._pre_ping is True
        assert e.hide_parameters is True
    finally:
        e.dispose()
    n = build_engine(URL, s, null_pool=True)
    assert isinstance(n.pool, NullPool)
    n.dispose()


def _db_with_fake_session(make_settings):
    db = Database(make_settings(database_url=URL))
    session = MagicMock(name="Session")
    db.sessionmaker = lambda: (lambda: session)  # type: ignore[method-assign]
    return db, session


def test_session_scope_closes_on_success(make_settings):
    db, session = _db_with_fake_session(make_settings)
    gen = db.session_scope()
    assert next(gen) is session
    with pytest.raises(StopIteration):
        next(gen)
    session.close.assert_called_once()
    session.rollback.assert_not_called()


def test_session_scope_rolls_back_and_closes_on_error(make_settings):
    db, session = _db_with_fake_session(make_settings)
    gen = db.session_scope()
    next(gen)
    with pytest.raises(ValueError):
        gen.throw(ValueError("boom"))
    session.rollback.assert_called_once()
    session.close.assert_called_once()
