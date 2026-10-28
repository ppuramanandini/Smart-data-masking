"""Real MySQL: /health/db, request-scoped sessions, rollback, UTC session time zone. Marker: mysql."""

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import Settings
from app.db.session import Database
from app.main import create_app
from app.models import Customer


def _settings(url: str) -> Settings:
    # Explicit values override the process environment (e.g. a TEST_DATABASE_URL exported in the shell).
    return Settings(_env_file=None, app_env="test", database_url=url, test_database_url=None, db_connect_timeout_seconds=3)


def test_health_db_ok_against_real_mysql(mysql_url, mysql_engine):
    u = make_url(mysql_url)
    with TestClient(create_app(_settings(mysql_url))) as c:
        r = c.get("/health/db")
    assert r.status_code == 200
    body = r.json()
    assert body["database"] == "ok" and body["server_version"].startswith("8.")
    assert body["latency_ms"] is not None
    assert u.password not in r.text and u.username not in r.text


def test_health_db_wrong_password_is_503_without_leak(mysql_url, mysql_engine):
    bad = make_url(mysql_url).set(password="definitely-wrong-pw")
    with TestClient(create_app(_settings(bad.render_as_string(hide_password=False)))) as c:
        r = c.get("/health/db")
    assert r.status_code == 503
    assert r.json()["database"] == "unreachable"
    assert "definitely-wrong-pw" not in r.text and bad.username not in r.text


def test_get_db_dependency_serves_a_working_session(mysql_url, mysql_engine):
    app = create_app(_settings(mysql_url))

    @app.get("/_probe")
    def probe(db: Session = Depends(get_db)) -> dict:
        return {"one": db.execute(text("SELECT 1")).scalar_one()}

    with TestClient(app) as c:
        assert c.get("/_probe").json() == {"one": 1}


def test_session_scope_rolls_back_on_error(mysql_url, mysql_engine):
    db = Database(_settings(mysql_url))
    gen = db.session_scope()
    s = next(gen)
    s.add(Customer(customer_ref="CUS-RB1", full_name="Rollback Test", phone="+91 0", email="rb@example.test",
                   account_number="1", balance=1, segment="retail", risk_level="low"))  # fmt: skip
    s.flush()  # row is written inside the open transaction
    with pytest.raises(RuntimeError):
        gen.throw(RuntimeError("simulated failure"))
    with mysql_engine.connect() as c:
        assert c.execute(select(Customer.id).where(Customer.customer_ref == "CUS-RB1")).first() is None
    db.dispose()


def test_session_time_zone_is_utc(mysql_url, mysql_engine):
    db = Database(_settings(mysql_url))
    with db.engine.connect() as c:
        assert c.execute(text("SELECT @@session.time_zone")).scalar_one() == "+00:00"
    db.dispose()
