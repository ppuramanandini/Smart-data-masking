import logging

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app

SECRET = "Sup3r-Secret-Pw"
# Port 1 on loopback: nothing listens there, so the connection is refused quickly. No MySQL needed.
UNREACHABLE = f"mysql+pymysql://leaky_user:{SECRET}@127.0.0.1:1/nishjay_dev"


@pytest.fixture
def client(make_settings):
    with TestClient(create_app(make_settings())) as c:
        yield c


def test_health_ok_without_database(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "nishjay-backend", "version": __version__, "environment": "development"}
    assert client.app.state.database.engine_created is False  # liveness never touches the DB


def test_health_db_reports_not_configured(client):
    r = client.get("/health/db")
    assert r.status_code == 503
    assert r.json()["database"] == "not_configured"


def test_health_db_unreachable_without_leaking_credentials(make_settings, caplog):
    s = make_settings(database_url=UNREACHABLE, db_connect_timeout_seconds=2)
    caplog.set_level(logging.DEBUG)
    with TestClient(create_app(s)) as c:
        r = c.get("/health/db")
    assert r.status_code == 503
    body = r.json()
    assert body["database"] == "unreachable"
    assert body["error_type"] == "OperationalError"
    for text in (r.text, caplog.text):
        assert SECRET not in text
        assert "leaky_user" not in text
    assert "127.0.0.1:1/nishjay_dev" in caplog.text  # the log names the target, not the credentials


def test_production_hides_docs_and_error_details(make_settings):
    s = make_settings(app_env="production", database_url=UNREACHABLE, db_connect_timeout_seconds=2)
    with TestClient(create_app(s)) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/openapi.json").status_code == 404
        body = c.get("/health/db").json()
    assert body["database"] == "unreachable"
    assert body["error_type"] is None and body["server_version"] is None


def test_docs_available_in_development(client):
    assert client.get("/docs").status_code == 200
    assert "/health/db" in client.get("/openapi.json").json()["paths"]


# ------------------------------------------------------------------ CORS (narrow, dev Vite origin only)


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://127.0.0.1:5173"])
def test_cors_allows_local_vite_origin(client, origin):
    r = client.options(
        "/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"}
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == origin
    assert r.headers["access-control-allow-credentials"] == "true"


@pytest.mark.parametrize("origin", ["http://evil.example", "http://localhost:3000", "https://localhost:5173"])
def test_cors_rejects_other_origins(client, origin):
    pre = client.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": "GET"})
    assert pre.status_code == 400
    assert "access-control-allow-origin" not in pre.headers
    simple = client.get("/health", headers={"Origin": origin})
    assert "access-control-allow-origin" not in simple.headers


def test_cors_does_not_allow_arbitrary_headers(client):
    r = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "X-Unexpected-Header",
        },
    )
    assert r.status_code == 400
