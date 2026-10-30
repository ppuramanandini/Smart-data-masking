"""Task 06 route inventory and permission model (no database)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.auth.dependencies import require_csrf
from app.auth.permissions import Permission, permissions_for
from app.main import create_app
from app.models.enums import RoleCode
from app.schemas.analyst import SqlIn
from tests.conftest import test_settings
from tests.test_auth_units import _dependency_calls, all_api_routes

ANALYST_PERMS = {Permission.ANALYST_WORK, Permission.ANALYST_QUERY, Permission.ANALYST_EXPORT, Permission.ANALYST_SAVE_QUERIES}


def test_every_analyst_route_needs_an_analyst_permission_and_writes_need_csrf():
    app = create_app(test_settings())
    routes = [r for r in all_api_routes(app) if r.path.startswith("/api/v1/analyst/")]
    assert len(routes) == 30
    for r in routes:
        perms = {getattr(c, "required_permission", None) for c in _dependency_calls(r.dependant)} - {None}
        assert perms and perms <= ANALYST_PERMS, r.path
        if r.methods - {"GET", "HEAD"}:
            assert require_csrf in _dependency_calls(r.dependant), r.path


def test_only_the_analyst_holds_analyst_permissions():
    for role in RoleCode:
        held = ANALYST_PERMS & permissions_for(role.value)
        assert held == (ANALYST_PERMS if role is RoleCode.ANALYST else set()), role


def test_analyst_validation_errors_never_echo_the_sql():
    app = create_app(test_settings())

    @app.post("/api/v1/analyst/_probe")
    def probe(body: SqlIn) -> None:  # noqa: ARG001
        return None

    r = TestClient(app).post("/api/v1/analyst/_probe", json={"sql": "", "extra": "SELECT card_number 4111111111111111"})
    assert r.status_code == 422 and "4111111111111111" not in r.text
