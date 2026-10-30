"""Real MySQL: login, sessions, expiry, logout, rate limiting, CSRF, permissions, impersonation, audit.

Every test starts with empty users / sessions / attempts / audit tables in the dedicated *_test database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import ROLE_PERMISSIONS, Permission
from app.cli import create_user
from app.core.config import Settings
from app.main import create_app
from app.models.enums import RoleCode
from tests.conftest import FakeClock, test_settings

PW = "correct horse battery staple"
LOGIN = "/api/v1/auth/login"
SESSION = "/api/v1/auth/session"
LOGOUT = "/api/v1/auth/logout"
AUDIT = "/api/v1/admin/audit-events"
VITE = "http://localhost:5173"


@dataclass
class Env:
    engine: Engine
    settings: Settings
    clock: FakeClock
    app: object
    clients: list[TestClient] = field(default_factory=list)

    def client(self) -> TestClient:
        c = TestClient(self.app)
        c.__enter__()
        self.clients.append(c)
        return c

    def add_user(self, role: RoleCode = RoleCode.SUPPORT, email: str | None = None, password: str = PW,
                 active: bool = True) -> tuple[int, str]:  # fmt: skip
        email = email or f"{role.value}.{len(self.clients)}.{self.clock.t.timestamp():.0f}@nishjay.test"
        uid = create_user(self.engine, self.settings, email=email, name=f"Test {role.value}", role=role,
                          password=password, clock=self.clock)  # fmt: skip
        if not active:
            with self.engine.begin() as c:
                c.execute(text("UPDATE users SET is_active = 0 WHERE id = :i"), {"i": uid})
        return uid, email

    def login(self, client: TestClient, email: str, password: str = PW, **headers: str):  # noqa: ANN201
        return client.post(LOGIN, json={"email": email, "password": password}, headers=headers)

    def signed_in(self, role: RoleCode = RoleCode.SUPPORT) -> tuple[TestClient, str, int]:
        uid, email = self.add_user(role)
        c = self.client()
        r = self.login(c, email)
        assert r.status_code == 200, r.text
        return c, r.json()["csrf_token"], uid

    def rows(self, sql: str, **params) -> list:  # noqa: ANN003
        with self.engine.connect() as c:
            return c.execute(text(sql), params).all()


def _clean(engine: Engine) -> None:
    with engine.begin() as c:
        for t in ("audit_events", "login_attempts", "auth_sessions", "users"):
            c.exec_driver_sql(f"DELETE FROM {t}")


@pytest.fixture
def make_env(mysql_url, mysql_engine):
    created: list[Env] = []

    def _make(**overrides) -> Env:
        _clean(mysql_engine)
        settings = test_settings(database_url=mysql_url, **overrides)
        clock = FakeClock()
        env = Env(mysql_engine, settings, clock, create_app(settings, clock=clock))
        created.append(env)
        return env

    yield _make
    for env in created:
        for c in env.clients:
            c.__exit__(None, None, None)
    _clean(mysql_engine)


@pytest.fixture
def env(make_env) -> Env:
    return make_env()


# ======================================================================== login


def test_correct_login_sets_httponly_session_cookie(env):
    uid, email = env.add_user(RoleCode.ANALYST)
    c = env.client()
    r = env.login(c, email)
    assert r.status_code == 200
    body = r.json()
    assert body["user"] == {"id": uid, "email": email, "full_name": "Test analyst", "role": "analyst", "role_label": "Data Analyst"}
    # Task 06: the analyst's workspace permissions replaced workspace:view (still an exact, sorted list).
    # Task 07: + accounts:read and fraud_alerts:read (the BFSI demo datasets).
    assert body["permissions"] == ["accounts:read", "analyst:export", "analyst:query", "analyst:save_queries", "analyst:work",
                                   "customers:read", "fraud_alerts:read", "loans:read", "session:read", "transactions:read"]
    cookie = r.headers["set-cookie"]
    assert cookie.startswith("nishjay_session=")
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie and "Path=/" in cookie
    assert "Max-Age" not in cookie and "expires" not in cookie.lower()  # browser-session cookie
    assert "Secure" not in cookie  # local http:// development (production: Secure + __Host- prefix)
    token = c.cookies.get("nishjay_session")
    assert token and token not in r.text  # the session token never appears in a response body
    assert "password" not in r.text and "$argon2" not in r.text
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("case", ["wrong_password", "unknown_account", "no_password_set", "inactive_account"])
def test_incorrect_login_is_generic(env, case):
    if case == "unknown_account":
        email, password = "nobody@nishjay.test", PW
    elif case == "no_password_set":
        _, email = env.add_user()
        with env.engine.begin() as c:
            c.execute(text("UPDATE users SET password_hash = NULL WHERE email = :e"), {"e": email})
        password = PW
    elif case == "inactive_account":
        _, email = env.add_user(active=False)
        password = PW
    else:
        _, email = env.add_user()
        password = PW + "!"
    c = env.client()
    r = env.login(c, email, password)
    assert r.status_code == 401
    assert r.json() == {"detail": "Invalid email or password.", "code": "invalid_credentials"}
    assert "set-cookie" not in r.headers
    reason = env.rows("SELECT reason FROM audit_events WHERE event_type='login_failed'")[0].reason
    assert reason == case  # the specific reason is visible to administrators only


def test_password_is_stored_as_argon2id_never_plaintext(env):
    _, email = env.add_user(password=PW)
    (h,) = env.rows("SELECT password_hash FROM users WHERE email=:e", e=email)[0]
    assert h.startswith("$argon2id$") and PW not in h
    with env.engine.connect() as c:
        dump = " ".join(str(v) for t in ("users", "audit_events", "login_attempts", "auth_sessions")
                        for row in c.execute(text(f"SELECT * FROM {t}")) for v in row)  # fmt: skip
    assert PW not in dump


def test_login_upgrades_hash_when_cost_policy_increases(make_env):
    weak = make_env()
    _, email = weak.add_user(password=PW)
    old = weak.rows("SELECT password_hash FROM users WHERE email=:e", e=email)[0][0]
    stronger = Settings(**(weak.settings.model_dump() | {"argon2_time_cost": 2}))
    app = create_app(stronger, clock=weak.clock)
    with TestClient(app) as c:
        assert c.post(LOGIN, json={"email": email, "password": PW}).status_code == 200
    new = weak.rows("SELECT password_hash FROM users WHERE email=:e", e=email)[0][0]
    assert new != old and ",t=2," in new


def test_email_is_case_insensitive(env):
    _, email = env.add_user()
    assert env.login(env.client(), "  " + email.upper() + " ").status_code == 200


def test_login_from_untrusted_origin_rejected(env):
    _, email = env.add_user()
    r = env.login(env.client(), email, Origin="http://evil.example")
    assert r.status_code == 403 and r.json()["code"] == "origin_rejected"
    assert env.rows("SELECT COUNT(*) FROM auth_sessions")[0][0] == 0


# ======================================================================== session restore / logout


def test_session_endpoint_restores_identity_from_cookie(env):
    c, csrf, uid = env.signed_in(RoleCode.FRAUD)
    r = c.get(SESSION)
    assert r.status_code == 200 and r.json()["user"]["id"] == uid and r.json()["csrf_token"] == csrf


def test_logout_invalidates_session_server_side(env):
    c, csrf, uid = env.signed_in()
    token = c.cookies.get("nishjay_session")
    r = c.post(LOGOUT, headers={"X-CSRF-Token": csrf, "Origin": VITE})
    assert r.status_code == 204
    assert 'nishjay_session=""' in r.headers["set-cookie"] or "Max-Age=0" in r.headers["set-cookie"]
    (reason,) = env.rows("SELECT revoked_reason FROM auth_sessions WHERE user_id=:u", u=uid)[0]
    assert reason == "logout"
    # Replaying the old cookie value after logout does not work.
    replay = env.client()
    replay.cookies.set("nishjay_session", token)
    r2 = replay.get(SESSION)
    assert r2.status_code == 401 and r2.json()["code"] == "session_invalid"


def test_logout_requires_csrf_token_when_session_is_valid(env):
    c, csrf, _ = env.signed_in()
    assert c.post(LOGOUT).status_code == 403
    assert c.post(LOGOUT, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert c.get(SESSION).status_code == 200  # still signed in
    assert c.post(LOGOUT, headers={"X-CSRF-Token": csrf}).status_code == 204


def test_logout_without_session_just_clears_cookie(env):
    r = env.client().post(LOGOUT)
    assert r.status_code == 204


def test_login_rotates_session_against_fixation(env):
    _, email = env.add_user()
    c = env.client()
    env.login(c, email)
    first = c.cookies.get("nishjay_session")
    env.login(c, email)
    second = c.cookies.get("nishjay_session")
    assert first != second
    reasons = sorted(r[0] or "" for r in env.rows("SELECT revoked_reason FROM auth_sessions"))
    assert reasons == ["", "rotated"]


def test_session_rows_store_only_token_hash(env):
    c, _, uid = env.signed_in()
    token = c.cookies.get("nishjay_session")
    (h,) = env.rows("SELECT token_hash FROM auth_sessions WHERE user_id=:u", u=uid)[0]
    assert len(h) == 64 and token not in h
    # A leaked hash cannot be used as a cookie.
    thief = env.client()
    thief.cookies.set("nishjay_session", h)
    assert thief.get(SESSION).status_code == 401


# ======================================================================== expiry


def test_idle_expiry(env):
    c, _, uid = env.signed_in()
    env.clock.advance(minutes=env.settings.session_idle_timeout_minutes, seconds=1)
    r = c.get(SESSION)
    assert r.status_code == 401
    assert r.json() == {"detail": "Your session has expired. Please sign in again.", "code": "session_expired"}
    assert "nishjay_session" in r.headers["set-cookie"]  # cookie cleared
    assert env.rows("SELECT revoked_reason FROM auth_sessions WHERE user_id=:u", u=uid)[0][0] == "expired"
    assert env.rows("SELECT reason FROM audit_events WHERE event_type='session_expired'")[0][0] == "idle_timeout"


def test_activity_extends_idle_window(env):
    c, _, _ = env.signed_in()
    for _ in range(4):  # 4 x 20 min > 30 min idle timeout, but never idle for 30 min
        env.clock.advance(minutes=20)
        assert c.get(SESSION).status_code == 200


def test_absolute_expiry_even_when_active(env):
    c, _, _ = env.signed_in()
    hours = env.settings.session_absolute_timeout_hours
    for _ in range(hours * 3 - 1):
        env.clock.advance(minutes=20)
        assert c.get(SESSION).status_code == 200
    env.clock.advance(minutes=20)
    r = c.get(SESSION)
    assert r.status_code == 401 and r.json()["code"] == "session_expired"
    assert env.rows("SELECT reason FROM audit_events WHERE event_type='session_expired'")[0][0] == "absolute_timeout"


def test_deactivated_user_loses_existing_session(env):
    c, _, uid = env.signed_in()
    with env.engine.begin() as conn:
        conn.execute(text("UPDATE users SET is_active=0 WHERE id=:u"), {"u": uid})
    assert c.get(SESSION).status_code == 401


# ======================================================================== unauthenticated access


@pytest.mark.parametrize(("method", "path"), [("GET", SESSION), ("GET", AUDIT), ("POST", "/api/v1/admin/users/1/revoke-sessions")])
def test_protected_endpoints_reject_unauthenticated(env, method, path):
    r = env.client().request(method, path)
    assert r.status_code == 401 and r.json()["code"] == "not_authenticated"


def test_forged_cookie_rejected(env):
    c = env.client()
    c.cookies.set("nishjay_session", "A" * 43)
    r = c.get(SESSION)
    assert r.status_code == 401 and r.json()["code"] == "session_invalid"


# ======================================================================== role permissions


@pytest.mark.parametrize("role", list(RoleCode))
def test_each_role_against_real_endpoints(env, role):
    c, csrf, _ = env.signed_in(role)
    target, _ = env.add_user(RoleCode.LOAN)
    is_admin = role is RoleCode.ADMIN
    assert c.get(SESSION).status_code == 200
    r_audit = c.get(AUDIT)
    r_revoke = c.post(f"/api/v1/admin/users/{target}/revoke-sessions", headers={"X-CSRF-Token": csrf})
    assert r_audit.status_code == (200 if is_admin else 403)
    assert r_revoke.status_code == (200 if is_admin else 403)
    if not is_admin:
        assert r_audit.json()["code"] == "forbidden"
        denied = env.rows("SELECT permission, actor_role FROM audit_events WHERE event_type='access_denied' ORDER BY id")
        assert [(d.permission, d.actor_role) for d in denied] == [("audit:read", role.value), ("sessions:revoke", role.value)]


@pytest.fixture
def env_with_probe_routes(make_env) -> Env:
    """Adds one probe endpoint per permission to a TEST app instance (not part of the product API)."""
    e = make_env()
    probe = APIRouter(prefix="/_probe")
    for perm in Permission:
        probe.add_api_route(f"/{perm.value}", lambda: {"ok": True}, methods=["GET"],
                            dependencies=[Depends(require_permission(perm))])  # fmt: skip
    e.app.include_router(probe)
    return e


@pytest.mark.parametrize("role", list(RoleCode))
def test_full_permission_matrix_enforced(env_with_probe_routes, role):
    e = env_with_probe_routes
    c, _, _ = e.signed_in(role)
    for perm in Permission:
        expected = 200 if perm in ROLE_PERMISSIONS[role] else 403
        assert c.get(f"/_probe/{perm.value}").status_code == expected, (role, perm)


# ======================================================================== impersonation attempts


def test_client_supplied_role_is_never_trusted(env):
    c, csrf, _ = env.signed_in(RoleCode.SUPPORT)
    for attempt in (
        {"headers": {"X-Role": "admin", "X-User-Role": "admin", "X-User-Id": "1"}},
        {"params": {"role": "admin", "permissions": "audit:read"}},
    ):
        assert c.get(AUDIT, **attempt).status_code == 403
    c.cookies.set("role", "admin")
    c.cookies.set("nishjay.session", "admin")  # the old prototype's sessionStorage key, sent as a cookie
    assert c.get(AUDIT).status_code == 403
    assert c.get(SESSION).json()["user"]["role"] == "support"


def test_role_field_in_login_body_is_rejected(env):
    _, email = env.add_user(RoleCode.SUPPORT)
    r = env.client().post(LOGIN, json={"email": email, "password": PW, "role": "admin"})
    assert r.status_code == 422
    assert env.rows("SELECT COUNT(*) FROM auth_sessions")[0][0] == 0


def test_another_users_csrf_token_does_not_work(env):
    admin, _, _ = env.signed_in(RoleCode.ADMIN)
    _, other_csrf, target = env.signed_in(RoleCode.SUPPORT)
    r = admin.post(f"/api/v1/admin/users/{target}/revoke-sessions", headers={"X-CSRF-Token": other_csrf})
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"


# ======================================================================== rate limiting


def test_account_lockout_after_failures_even_with_correct_password(env):
    _, email = env.add_user()
    c = env.client()
    limit = env.settings.login_max_failures_per_account
    for _ in range(limit):
        assert env.login(c, email, "wrong-password-xyz").status_code == 401
    r = env.login(c, email, PW)  # correct password, but locked
    assert r.status_code == 429
    assert r.json()["code"] == "rate_limited" and int(r.headers["retry-after"]) > 0
    assert "set-cookie" not in r.headers
    assert env.rows("SELECT COUNT(*) FROM audit_events WHERE event_type='login_rate_limited'")[0][0] == 1


def test_lockout_ends_after_window(env):
    _, email = env.add_user()
    c = env.client()
    for _ in range(env.settings.login_max_failures_per_account):
        env.login(c, email, "wrong-password-xyz")
    retry_after = int(env.login(c, email, PW).headers["retry-after"])
    env.clock.advance(seconds=retry_after + 1)
    assert env.login(c, email, PW).status_code == 200


def test_rate_limit_does_not_reveal_whether_account_exists(env):
    c = env.client()
    statuses = [env.login(c, "ghost@nishjay.test", "whatever-123456").status_code for _ in range(6)]
    assert statuses == [401] * 5 + [429]


def test_success_resets_account_counter(env):
    _, email = env.add_user()
    c = env.client()
    for _ in range(4):
        env.login(c, email, "wrong-password-xyz")
    assert env.login(c, email).status_code == 200
    for _ in range(4):
        assert env.login(c, email, "wrong-password-xyz").status_code == 401
    assert env.login(c, email).status_code == 200


def test_per_ip_limit_across_accounts(make_env):
    e = make_env(login_max_failures_per_ip=3, login_max_failures_per_account=50)
    c = e.client()
    assert [e.login(c, f"u{i}@nishjay.test", "nope-nope-nope").status_code for i in range(4)] == [401, 401, 401, 429]


def test_old_attempt_records_are_purged(env):
    _, email = env.add_user()
    c = env.client()
    env.login(c, email, "wrong-password-xyz")
    env.clock.advance(hours=25)
    env.login(c, email, "wrong-password-xyz")
    assert env.rows("SELECT COUNT(*) FROM login_attempts")[0][0] == 1


# ======================================================================== CSRF on state-changing endpoints


def test_csrf_required_for_admin_state_change(env):
    admin, csrf, _ = env.signed_in(RoleCode.ADMIN)
    target, _ = env.add_user()
    url = f"/api/v1/admin/users/{target}/revoke-sessions"
    assert admin.post(url).json()["code"] == "csrf_failed"
    assert admin.post(url, headers={"X-CSRF-Token": csrf + "x"}).status_code == 403
    assert admin.post(url, headers={"X-CSRF-Token": csrf, "Origin": "http://evil.example"}).json()["code"] == "origin_rejected"
    assert admin.post(url, headers={"X-CSRF-Token": csrf, "Origin": VITE}).status_code == 200
    kinds = [r[0] for r in env.rows("SELECT event_type FROM audit_events WHERE event_type IN ('csrf_rejected','origin_rejected') ORDER BY id")]
    assert kinds == ["csrf_rejected", "csrf_rejected", "origin_rejected"]


def test_safe_methods_do_not_need_csrf(env):
    c, _, _ = env.signed_in(RoleCode.ADMIN)
    assert c.get(AUDIT).status_code == 200


def test_admin_revocation_ends_target_sessions(env):
    admin, csrf, _ = env.signed_in(RoleCode.ADMIN)
    victim, _, vid = env.signed_in(RoleCode.LOAN)
    r = admin.post(f"/api/v1/admin/users/{vid}/revoke-sessions", headers={"X-CSRF-Token": csrf})
    assert r.json() == {"user_id": vid, "revoked": 1}
    assert victim.get(SESSION).json()["code"] == "session_invalid"
    row = env.rows("SELECT target_user_id, outcome FROM audit_events WHERE event_type='session_revoked'")[0]
    assert (row.target_user_id, row.outcome) == (vid, "success")
    assert admin.post("/api/v1/admin/users/999999/revoke-sessions", headers={"X-CSRF-Token": csrf}).status_code == 404


# ======================================================================== audit log contents


def test_audit_events_contain_no_secrets(env):
    secret_pw = "Very-Secret-Pass-9431"
    uid, email = env.add_user(RoleCode.SUPPORT, password=secret_pw)
    c = env.client()
    env.login(c, email, "Wrong-Secret-Guess-7710")
    env.login(c, "typo-person@nishjay.test", "Another-Secret-0042")
    r = env.login(c, email, secret_pw, **{"X-Request-ID": "req-trace-12345"})
    token, csrf = c.cookies.get("nishjay_session"), r.json()["csrf_token"]
    c.get(AUDIT)  # denied (support)
    c.post(LOGOUT)  # csrf rejected
    c.post(LOGOUT, headers={"X-CSRF-Token": csrf})
    with env.engine.connect() as conn:
        audit_rows = conn.execute(text("SELECT * FROM audit_events")).mappings().all()
        attempts = conn.execute(text("SELECT * FROM login_attempts")).mappings().all()
    blob = " ".join(str(v) for row in [*audit_rows, *attempts] for v in row.values())
    for secret in (secret_pw, "Wrong-Secret-Guess-7710", "Another-Secret-0042", token, csrf, "typo-person"):
        assert secret not in blob
    types = [r["event_type"] for r in audit_rows]
    assert types == ["user_created", "login_failed", "login_failed", "login_succeeded", "access_denied", "csrf_rejected", "logout"]
    ok = next(r for r in audit_rows if r["event_type"] == "login_succeeded")
    assert ok["request_id"] == "req-trace-12345" and ok["actor_user_id"] == uid and ok["path"] == LOGIN
    assert all(r["path"] is None or "?" not in r["path"] for r in audit_rows)


def test_audit_request_id_matches_response_header(env):
    c, _, _ = env.signed_in(RoleCode.ANALYST)
    r = c.get(AUDIT)
    rid = env.rows("SELECT request_id FROM audit_events WHERE event_type='access_denied'")[0][0]
    assert rid == r.headers["x-request-id"] and re.fullmatch(r"[0-9a-f]{32}", rid)


def test_admin_can_read_audit_newest_first_with_filters(env):
    admin, _, _ = env.signed_in(RoleCode.ADMIN)
    env.login(env.client(), "x@nishjay.test", "nope-nope-nope")
    events = admin.get(AUDIT).json()
    assert events[0]["event_type"] == "login_failed" and events[0]["id"] > events[-1]["id"]
    only = admin.get(AUDIT, params={"event_type": "login_succeeded"}).json()
    assert {e["event_type"] for e in only} == {"login_succeeded"}
    assert admin.get(AUDIT, params={"limit": 500}).status_code == 422


def test_audit_is_append_only_in_application_code(env):
    from sqlalchemy.orm import Session

    from app.models.security import AuditEvent

    env.signed_in()
    with Session(env.engine) as s:
        ev = s.query(AuditEvent).first()
        ev.reason = "tampered"
        with pytest.raises(PermissionError, match="append-only"):
            s.flush()
        s.rollback()
        with pytest.raises(PermissionError, match="append-only"):
            s.delete(s.query(AuditEvent).first())
            s.flush()


def test_audit_is_not_tamper_proof_at_database_level(env):
    """Documents a limitation honestly: the app's MySQL account CAN change audit rows with raw SQL."""
    env.signed_in()
    with env.engine.begin() as c:
        changed = c.execute(text("UPDATE audit_events SET reason='edited-by-sql'")).rowcount
    assert changed >= 1
