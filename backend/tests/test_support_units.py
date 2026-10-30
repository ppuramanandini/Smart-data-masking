"""Task 05 route inventory and permission model (no database)."""

from __future__ import annotations

from app.auth.dependencies import require_csrf
from app.auth.permissions import Permission, permissions_for
from app.main import create_app
from app.models.enums import RoleCode
from tests.conftest import test_settings
from tests.test_auth_units import _dependency_calls, all_api_routes


def _perms(route) -> set:  # noqa: ANN001
    return {getattr(c, "required_permission", None) for c in _dependency_calls(route.dependant)} - {None}


def test_every_support_route_needs_the_support_permission_and_writes_need_csrf():
    app = create_app(test_settings())
    routes = [r for r in all_api_routes(app) if r.path.startswith("/api/v1/support/")]
    assert len(routes) == 21
    for r in routes:
        assert _perms(r) == {Permission.SUPPORT_WORK}, r.path
        if r.methods - {"GET", "HEAD"}:
            assert require_csrf in _dependency_calls(r.dependant), r.path


def test_notification_writes_need_csrf_and_only_a_session():
    app = create_app(test_settings())
    routes = [r for r in all_api_routes(app) if r.path.startswith("/api/v1/notifications")]
    assert len(routes) == 3
    for r in routes:
        assert _perms(r) == {Permission.SESSION_READ}
        if r.methods - {"GET", "HEAD"}:
            assert require_csrf in _dependency_calls(r.dependant), r.path


def test_only_the_support_role_works_in_the_workspace_and_only_admins_approve():
    for role in RoleCode:
        perms = permissions_for(role.value)
        assert (Permission.SUPPORT_WORK in perms) is (role is RoleCode.SUPPORT)
        assert (Permission.ACCESS_APPROVE in perms) is (role is RoleCode.ADMIN)
        assert (Permission.SUPPORT_TASKS_MANAGE in perms) is (role is RoleCode.ADMIN)
        assert not (Permission.SUPPORT_WORK in perms and Permission.ACCESS_APPROVE in perms)  # nobody approves own requests


def test_support_validation_errors_never_echo_input():
    from fastapi.testclient import TestClient

    from app.schemas.support import AssistIn

    app = create_app(test_settings())

    @app.post("/api/v1/support/_probe")
    def probe(body: AssistIn) -> None:  # noqa: ARG001
        return None

    r = TestClient(app).post("/api/v1/support/_probe", json={"mode": "bogus", "prompt": "card 4111111111111111"})
    assert r.status_code == 422 and "4111111111111111" not in r.text and "bogus" not in r.text
