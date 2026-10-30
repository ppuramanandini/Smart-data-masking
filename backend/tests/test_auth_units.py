"""Authentication / authorization units that need no database."""

from types import SimpleNamespace

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.auth.dependencies import current_session, origin_is_trusted
from app.auth.passwords import Passwords, WeakPasswordError
from app.auth.permissions import ROLE_LABELS, ROLE_PERMISSIONS, Permission, permissions_for
from app.auth.tokens import account_key, hash_token, new_token, normalize_email, tokens_equal
from app.main import create_app
from app.models.enums import RoleCode
from tests.conftest import test_settings

PW = "correct horse battery staple"


# ---------------------------------------------------------------- passwords (Argon2id)


@pytest.fixture(scope="module")
def pw() -> Passwords:
    return Passwords(test_settings())


def test_hash_is_argon2id_salted_and_never_plaintext(pw):
    h1, h2 = pw.hash(PW), pw.hash(PW)
    assert h1.startswith("$argon2id$") and h2.startswith("$argon2id$")
    assert h1 != h2  # random salt
    assert PW not in h1
    assert pw.verify(h1, PW) and not pw.verify(h1, PW + "x")


def test_verify_rejects_garbage_hash_without_raising(pw):
    assert pw.verify("not-a-hash", PW) is False
    assert pw.verify("$argon2id$v=19$m=1024,t=1,p=1$broken", PW) is False


def test_needs_rehash_when_cost_increases(pw):
    weak = pw.hash(PW)
    stronger = Passwords(test_settings(argon2_time_cost=2))
    assert stronger.needs_rehash(weak) is True
    assert stronger.needs_rehash(stronger.hash(PW)) is False


def test_default_cost_is_rfc9106_low_memory_profile(make_settings):
    h = Passwords(make_settings()).hash(PW)
    assert "$m=65536,t=3,p=4$" in h


@pytest.mark.parametrize(
    ("password", "fragment"),
    [("short-pw", "at least 12"), (" " * 20, "whitespace"), ("aaaaaaaaaaaaaa", "repetitive"),
     ("x" * 257, "at most 256"), ("Person@Example.test", "same as the email")],
)  # fmt: skip
def test_password_policy(pw, password, fragment):
    with pytest.raises(WeakPasswordError, match=fragment) as exc:
        pw.check_policy(password, email="person@example.test")
    assert password.strip() not in str(exc.value) or len(password.strip()) == 0


def test_strong_password_accepted(pw):
    pw.check_policy(PW, email="person@example.test")


# ---------------------------------------------------------------- permission matrix


def test_exactly_the_five_approved_roles():
    assert {r.value for r in RoleCode} == {"admin", "support", "analyst", "fraud", "loan"}
    assert set(ROLE_PERMISSIONS) == set(RoleCode) == set(ROLE_LABELS)


@pytest.mark.parametrize("retired", ["compliance", "dba", "superuser", "", "ADMIN"])
def test_unknown_or_retired_roles_get_no_permissions(retired):
    assert permissions_for(retired) == frozenset()


ADMIN_ONLY = {
    Permission.OVERVIEW_VIEW, Permission.AGENTS_VIEW, Permission.AUDIT_READ, Permission.SESSIONS_REVOKE,
    Permission.DATASETS_MANAGE, Permission.POLICIES_MANAGE, Permission.USERS_MANAGE,  # Task 04
    Permission.SUPPORT_TASKS_MANAGE, Permission.ACCESS_APPROVE,  # Task 05: assignments, temporary-access approvals
    Permission.FRAUD_CASES_MANAGE,  # Task 08: fraud case creation, assignment and priority
}  # fmt: skip
# Task 08: the Knowledge Base is shared by the administrator and the fraud investigator (not admin-only).
KNOWLEDGE = {Permission.KNOWLEDGE_VIEW, Permission.KNOWLEDGE_MANAGE}
FRAUD_WORKSPACE = {Permission.FRAUD_WORK, Permission.FRAUD_EXECUTE, Permission.FRAUD_BATCH_EXECUTE, Permission.FRAUD_RESOLVE}


# Task 03 dataset read gates per role (fields still need explicit privacy policy rules).
# Task 07: accounts / fraud_alerts gates, and dataset gates on every table for the administrator (oversight).
DATA_READ = {
    RoleCode.ADMIN: {Permission.CUSTOMERS_READ, Permission.KYC_DOCUMENTS_READ, Permission.TRANSACTIONS_READ,
                     Permission.SUPPORT_TICKETS_READ, Permission.LOANS_READ, Permission.CRM_NOTES_READ,
                     Permission.ACCOUNTS_READ, Permission.FRAUD_ALERTS_READ},
    RoleCode.SUPPORT: {Permission.CUSTOMERS_READ, Permission.TRANSACTIONS_READ, Permission.SUPPORT_TICKETS_READ,
                       Permission.CRM_NOTES_READ, Permission.ACCOUNTS_READ},
    RoleCode.ANALYST: {Permission.CUSTOMERS_READ, Permission.TRANSACTIONS_READ, Permission.LOANS_READ,
                       Permission.ACCOUNTS_READ, Permission.FRAUD_ALERTS_READ},
    RoleCode.FRAUD: {Permission.CUSTOMERS_READ, Permission.TRANSACTIONS_READ, Permission.KYC_DOCUMENTS_READ,
                     Permission.ACCOUNTS_READ, Permission.FRAUD_ALERTS_READ,
                     Permission.LOANS_READ, Permission.SUPPORT_TICKETS_READ},  # Task 08: related evidence
    RoleCode.LOAN: {Permission.CUSTOMERS_READ, Permission.LOANS_READ, Permission.KYC_DOCUMENTS_READ, Permission.ACCOUNTS_READ},
}  # fmt: skip


@pytest.mark.parametrize("role", list(RoleCode))
def test_role_permission_matrix(role):
    perms = permissions_for(role.value)
    assert Permission.SESSION_READ in perms
    if role is RoleCode.ADMIN:
        assert perms == ADMIN_ONLY | {Permission.SESSION_READ} | DATA_READ[role] | KNOWLEDGE
        assert Permission.WORKSPACE_VIEW not in perms and not (FRAUD_WORKSPACE & perms)  # oversight, never execution
    elif role is RoleCode.ANALYST:
        # Task 06: the analyst has its own workspace API instead of the bundled-mock workspace page.
        assert perms == {Permission.SESSION_READ, Permission.ANALYST_WORK, Permission.ANALYST_QUERY, Permission.ANALYST_EXPORT,
                         Permission.ANALYST_SAVE_QUERIES} | DATA_READ[role]  # fmt: skip
        assert not (ADMIN_ONLY & perms) and Permission.WORKSPACE_VIEW not in perms and Permission.SUPPORT_WORK not in perms
    elif role is RoleCode.SUPPORT:
        # Task 05: the support agent has its own workspace API instead of the bundled-mock workspace page.
        assert perms == {Permission.SESSION_READ, Permission.SUPPORT_WORK} | DATA_READ[role]
        assert not (ADMIN_ONLY & perms) and Permission.WORKSPACE_VIEW not in perms
    elif role is RoleCode.FRAUD:
        # Task 08: the fraud investigator has its own workspace API instead of the bundled-mock workspace page.
        assert perms == {Permission.SESSION_READ} | FRAUD_WORKSPACE | KNOWLEDGE | DATA_READ[role]
        assert not (ADMIN_ONLY & perms) and Permission.WORKSPACE_VIEW not in perms and Permission.SUPPORT_WORK not in perms
    else:
        assert perms == {Permission.SESSION_READ, Permission.WORKSPACE_VIEW} | DATA_READ[role]
        assert not (ADMIN_ONLY & perms) and Permission.SUPPORT_WORK not in perms


# ---------------------------------------------------------------- tokens


def test_tokens_are_long_random_and_hashed():
    tokens = {new_token() for _ in range(200)}
    assert len(tokens) == 200 and all(len(t) >= 43 for t in tokens)
    t = next(iter(tokens))
    assert hash_token(t) == hash_token(t) and len(hash_token(t)) == 64 and t not in hash_token(t)


def test_account_key_normalises_and_hides_email():
    assert account_key("  Admin@Example.TEST ") == account_key("admin@example.test")
    assert "admin" not in account_key("admin@example.test")
    assert normalize_email(" A@B.test ") == "a@b.test"


def test_tokens_equal_is_strict():
    assert tokens_equal("abc", "abc")
    assert not tokens_equal("abc", "abd") and not tokens_equal(None, "abc") and not tokens_equal("", "")


# ---------------------------------------------------------------- cookie / auth settings


def test_dev_cookie_is_not_secure_and_has_plain_name(make_settings):
    s = make_settings()
    assert s.cookie_secure is False and s.cookie_name == "nishjay_session"


def test_production_cookie_is_secure_host_prefixed(make_settings):
    s = make_settings(app_env="production", database_url="mysql+pymysql://u:p@db.example:3306/nishjay")
    assert s.cookie_secure is True and s.cookie_name == "__Host-nishjay_session"


def test_production_rejects_insecure_cookie(make_settings):
    with pytest.raises(ValidationError, match="SESSION_COOKIE_SECURE"):
        make_settings(app_env="production", database_url="mysql+pymysql://u:p@h:3306/n", session_cookie_secure=False)


def test_cheap_argon2_only_allowed_in_test_env(make_settings):
    with pytest.raises(ValidationError, match="OWASP"):
        make_settings(argon2_memory_kib=1024)
    assert make_settings(app_env="test", argon2_memory_kib=1024, argon2_time_cost=1).argon2_memory_kib == 1024


def test_idle_timeout_cannot_exceed_absolute(make_settings):
    with pytest.raises(ValidationError, match="IDLE"):
        make_settings(session_idle_timeout_minutes=600, session_absolute_timeout_hours=8)


@pytest.mark.parametrize("name", ["bad name", "x;y", "a" * 41, ""])
def test_cookie_name_validated(make_settings, name):
    with pytest.raises(ValidationError):
        make_settings(session_cookie_name=name)


# ---------------------------------------------------------------- origin check (CSRF defence in depth)


def _req(origin: str | None, host: str = "127.0.0.1:8000", scheme: str = "http"):
    headers = {"host": host} | ({"origin": origin} if origin is not None else {})
    return SimpleNamespace(headers=headers, url=SimpleNamespace(scheme=scheme))


@pytest.mark.parametrize(
    ("origin", "ok"),
    [(None, True), ("http://localhost:5173", True), ("http://127.0.0.1:8000", True),
     ("http://evil.example", False), ("null", False), ("https://localhost:5173", False),
     ("http://localhost:5173.evil.example", False)],
)  # fmt: skip
def test_origin_is_trusted(origin, ok):
    assert origin_is_trusted(_req(origin), ["http://localhost:5173", "http://127.0.0.1:5173"]) is ok


# ---------------------------------------------------------------- app wiring (no DB)


@pytest.fixture
def client():
    with TestClient(create_app(test_settings())) as c:
        yield c


def test_request_id_generated_or_propagated(client):
    r = client.get("/health")
    assert len(r.headers["x-request-id"]) == 32
    assert client.get("/health", headers={"X-Request-ID": "abc-12345678"}).headers["x-request-id"] == "abc-12345678"
    bad = client.get("/health", headers={"X-Request-ID": "x\r\ninjected: 1"}).headers["x-request-id"]
    assert "injected" not in bad and len(bad) == 32


def test_security_headers(client):
    r = client.get("/api/v1/auth/session")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "no-store"


def test_login_rejects_role_field_before_any_lookup(client):
    r = client.post("/api/v1/auth/login", json={"email": "a@b.test", "password": "x", "role": "admin"})
    assert r.status_code == 422


def test_protected_endpoint_without_cookie_is_401_even_without_database(client):
    r = client.get("/api/v1/auth/session")
    assert r.status_code == 401 and r.json()["code"] == "not_authenticated"


def test_login_without_database_is_503_not_500(client):
    r = client.post("/api/v1/auth/login", json={"email": "a@b.test", "password": "whatever-123456"})
    assert r.status_code == 503 and r.json()["code"] == "service_unavailable"


PUBLIC_ROUTES = {
    ("GET", "/health"), ("GET", "/health/db"),
    ("POST", "/api/v1/auth/login"),   # establishes a session; Origin-checked
    ("POST", "/api/v1/auth/logout"),  # checks session + CSRF itself; harmless without a session
}  # fmt: skip


def all_api_routes(app) -> list[APIRoute]:  # noqa: ANN001
    """Flatten routes. FastAPI 0.143 keeps included routers as lazy wrappers with ``original_router``."""
    out: list[APIRoute] = []

    def walk(routes) -> None:  # noqa: ANN001
        for r in routes:
            if isinstance(r, APIRoute):
                out.append(r)
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes)

    walk(app.routes)
    return out


def test_route_inventory_is_complete():
    """Guards the two tests below against silently checking nothing."""
    app = create_app(test_settings())
    found = {(m, r.path) for r in all_api_routes(app) for m in r.methods - {"HEAD"}}
    documented = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    assert found == documented and len(found) >= 7


def _dependency_calls(dependant) -> set:  # noqa: ANN001
    calls = set()
    for d in dependant.dependencies:
        calls.add(d.call)
        calls |= _dependency_calls(d)
    return calls


def unprotected_routes(app) -> tuple[list[str], int]:  # noqa: ANN001
    problems, checked = [], 0
    for route in all_api_routes(app):
        for method in route.methods - {"HEAD"}:
            if (method, route.path) in PUBLIC_ROUTES:
                continue
            calls = _dependency_calls(route.dependant)
            if current_session not in calls or not any(getattr(c, "required_permission", None) for c in calls):
                problems.append(f"{method} {route.path}")
            checked += 1
    return problems, checked


def test_every_non_public_route_requires_a_session():
    problems, checked = unprotected_routes(create_app(test_settings()))
    assert problems == [] and checked >= 3


def test_inventory_detects_a_planted_unprotected_route():
    app = create_app(test_settings())
    app.add_api_route("/api/v1/oops", lambda: {"leak": True}, methods=["GET"])
    problems, _ = unprotected_routes(app)
    assert problems == ["GET /api/v1/oops"]


def test_admin_routes_require_admin_only_permissions():
    app = create_app(test_settings())
    admin_routes = [r for r in all_api_routes(app) if r.path.startswith("/api/v1/admin/")]
    assert len(admin_routes) == 34  # Task 01C: 2; Task 04: 23 (+pii-findings); Task 05: support-tasks x2, access-approvals x3; Task 08: fraud-cases x4
    for route in admin_routes:
        if True:
            perms = {getattr(c, "required_permission", None) for c in _dependency_calls(route.dependant)} - {None}
            assert perms and perms <= ADMIN_ONLY, route.path
