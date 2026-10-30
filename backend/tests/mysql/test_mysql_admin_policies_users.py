"""Real MySQL: privacy policy administration and staff account administration (Task 04)."""

from __future__ import annotations

import pytest
from sqlalchemy import insert

from app.models import Customer, SupportTicket
from app.models.enums import RoleCode, TicketPriority, TicketStatus
from app.privacy import Principal
from app.services.user_admin import LastAdministrator
from tests.mysql.admin_env import ADMIN, API, NON_ADMIN, PW, VITE, make_env

CUSTOMER = {"customer_ref": "CUS-8001", "full_name": "Arjun Rao", "phone": "+91 91234 56789", "email": "arjun.rao@example.test",
            "account_number": "112233445566", "balance": 10, "segment": "retail", "risk_level": "low"}  # fmt: skip


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()


def rule(**kw):  # noqa: ANN003, ANN201
    return {"role": "support", "resource": "customers", "field": "email", "operation": "read", "effect": "allow",
            "strategy": "email", "reveal_first": 1} | kw  # fmt: skip


def create(env, admin, **kw):  # noqa: ANN001, ANN003, ANN201
    return env.unsafe(admin, "POST", f"{ADMIN}/policies", json=rule(**kw))


def seed_customer(env) -> None:  # noqa: ANN001
    # Task 07: support sees only assigned customers, so the customer gets an open case assigned to the test agent.
    support_id, _ = env.user(RoleCode.SUPPORT)
    with env.engine.begin() as c:
        cid = c.execute(insert(Customer.__table__).values(**CUSTOMER)).inserted_primary_key[0]
        c.execute(insert(SupportTicket.__table__).values(ticket_ref="TKT-8001", customer_id=cid, assigned_to_user_id=support_id,
                                                         subject="Card query", description="Synthetic case", status=TicketStatus.OPEN,
                                                         priority=TicketPriority.LOW))  # fmt: skip


# ======================================================================== policies


@pytest.mark.parametrize("role", NON_ADMIN)
def test_non_admins_cannot_read_or_change_policies(env, role):
    c = env.login(role)
    assert c.get(f"{ADMIN}/policies").status_code == 403
    assert c.get(f"{ADMIN}/policies/catalog").status_code == 403
    assert create(env, c).status_code == 403
    assert env.scalar("SELECT COUNT(*) FROM privacy_policy_rules") == 0


def test_policy_changes_need_csrf(env):
    admin = env.login()
    r = env.unsafe(admin, "POST", f"{ADMIN}/policies", json=rule(), csrf=False)
    assert r.status_code == 403 and env.scalar("SELECT COUNT(*) FROM privacy_policy_rules") == 0


def test_create_persists_audits_and_is_enforced_without_restart(env):
    seed_customer(env)
    admin, support = env.login(), env.login(RoleCode.SUPPORT)
    assert support.get(f"{API}/customers").status_code == 403  # default deny: no rules at all
    r = create(env, admin, description="Support verifies the email domain")
    assert r.status_code == 201, r.text
    created = r.json()
    assert (created["role"], created["field"], created["strategy"], created["is_active"]) == ("support", "email", "email", True)
    stored = env.rows("SELECT role_code, field_name, effect, strategy, reveal_first FROM privacy_policy_rules")
    assert [tuple(s) for s in stored] == [("support", "email", "allow", "email", 1)]
    (event,) = env.audit("policy_changed")
    assert (event["reason"], event["resource"], event["operation"], event["record_id"]) == (
        "created:support:email", "customers", "read", str(created["id"]))
    # Same application instance, next request: the new rule applies; every other field stays denied.
    page = support.get(f"{API}/customers").json()
    assert page["items"] == [{"email": "a••••@example.test"}] and page["fields"] == {"email": "email"}


def test_update_deactivate_and_activate_take_effect_immediately(env):
    seed_customer(env)
    admin, support = env.login(), env.login(RoleCode.SUPPORT)
    rid = create(env, admin).json()["id"]
    assert support.get(f"{API}/customers").json()["items"] == [{"email": "a••••@example.test"}]
    r = env.unsafe(admin, "PATCH", f"{ADMIN}/policies/{rid}", json={"strategy": "redact", "reveal_first": None})
    assert r.status_code == 200 and r.json()["strategy"] == "redact"
    assert support.get(f"{API}/customers").json()["items"] == [{"email": "[REDACTED]"}]
    r = env.unsafe(admin, "POST", f"{ADMIN}/policies/{rid}/deactivate")
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert support.get(f"{API}/customers").status_code == 403  # back to default deny
    assert env.unsafe(admin, "POST", f"{ADMIN}/policies/{rid}/deactivate").status_code == 200  # idempotent
    assert env.unsafe(admin, "POST", f"{ADMIN}/policies/{rid}/activate").json()["is_active"] is True
    assert support.get(f"{API}/customers").status_code == 200
    reasons = [e["reason"].split(":")[0] for e in env.audit("policy_changed")]
    assert reasons == ["created", "updated", "deactivated", "activated"]  # the no-op wrote no event


def test_switching_to_deny_needs_the_strategy_cleared(env):
    admin = env.login()
    rid = create(env, admin).json()["id"]
    r = env.unsafe(admin, "PATCH", f"{ADMIN}/policies/{rid}", json={"effect": "deny"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_policy"
    r = env.unsafe(admin, "PATCH", f"{ADMIN}/policies/{rid}", json={"effect": "deny", "strategy": None, "reveal_first": None})
    assert r.status_code == 200 and (r.json()["effect"], r.json()["strategy"]) == ("deny", None)


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"field": "password_hash"}, "invalid_policy"),
        ({"resource": "users"}, "invalid_policy"),
        ({"field": "balance"}, "invalid_policy"),  # email mask on a number
        ({"effect": "deny"}, "invalid_policy"),  # deny with a strategy
        ({"strategy": None, "reveal_first": None}, "invalid_policy"),  # allow without a strategy
        ({"operation": "export", "strategy": "none", "reveal_first": None}, "invalid_policy"),  # unmasked export
        ({"role": "analyst", "resource": "kyc_documents", "field": "document_number", "strategy": "account",
          "reveal_first": None, "reveal_last": 4}, "invalid_policy"),  # role cannot reach the dataset
        ({"description": "for arjun.rao@example.test"}, "invalid_policy"),
        ({"role": "dba"}, "invalid_request"),
        ({"reveal_first": 9}, "invalid_request"),
        ({"priority": 1}, "invalid_request"),
    ],
)  # fmt: skip
def test_invalid_rules_are_rejected_and_nothing_is_stored(env, overrides, code):
    r = create(env, env.login(), **overrides)
    assert r.status_code == 422 and r.json()["code"] == code, r.text
    assert "arjun.rao" not in r.text
    assert env.scalar("SELECT COUNT(*) FROM privacy_policy_rules") == 0 and env.audit("policy_changed") == []


def test_conflicting_rule_is_refused_with_the_existing_id(env):
    admin = env.login()
    rid = create(env, admin).json()["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/policies/{rid}/deactivate")
    r = create(env, admin, strategy="full", reveal_first=None)  # same key, even while the first is inactive
    assert r.status_code == 409 and r.json()["code"] == "policy_conflict" and r.json()["ref_id"] == rid
    assert env.scalar("SELECT COUNT(*) FROM privacy_policy_rules") == 1


def test_rule_key_cannot_be_changed(env):
    admin = env.login()
    rid = create(env, admin).json()["id"]
    for body in ({"role": "admin"}, {"field": "phone"}, {"resource": "loans"}, {"operation": "export"}, {}):
        assert env.unsafe(admin, "PATCH", f"{ADMIN}/policies/{rid}", json=body).status_code == 422
    assert env.unsafe(admin, "PATCH", f"{ADMIN}/policies/999999", json={"description": "x"}).status_code == 404


def test_reactivation_revalidates_the_stored_rule(env):
    admin = env.login()
    rid = create(env, admin).json()["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/policies/{rid}/deactivate")
    with env.engine.begin() as c:  # a stale, now-invalid rule (e.g. written before a catalog change)
        c.exec_driver_sql(f"UPDATE privacy_policy_rules SET field_name = 'no_such_field' WHERE id = {int(rid)}")
    r = env.unsafe(admin, "POST", f"{ADMIN}/policies/{rid}/activate")
    assert r.status_code == 422 and env.scalar("SELECT is_active FROM privacy_policy_rules") == 0


def test_list_filters_pagination_and_catalog(env):
    admin = env.login()
    create(env, admin)
    create(env, admin, field="phone", strategy="phone", reveal_first=None, reveal_last=4)
    create(env, admin, role="fraud", field="phone", effect="deny", strategy=None, reveal_first=None)
    page = admin.get(f"{ADMIN}/policies", params={"role": "support", "limit": 1}).json()
    assert len(page["items"]) == 1 and page["has_more"] is True
    assert {r["role"] for r in admin.get(f"{ADMIN}/policies", params={"effect": "deny"}).json()["items"]} == {"fraud"}
    assert admin.get(f"{ADMIN}/policies", params={"is_active": "false"}).json()["items"] == []
    for bad in ({"role": "root"}, {"resource": "Bad Name"}, {"unmask": "true"}):
        assert admin.get(f"{ADMIN}/policies", params=bad).status_code == 422
    cat = admin.get(f"{ADMIN}/policies/catalog").json()
    assert cat["roles"] == ["admin", "support", "analyst", "fraud", "loan"]
    customers = next(r for r in cat["resources"] if r["resource"] == "customers")
    assert "email" in next(f for f in customers["fields"] if f["field"] == "email")["strategies"]
    kyc = next(r for r in cat["resources"] if r["resource"] == "kyc_documents")
    assert "analyst" not in kyc["roles_with_access"]


# ======================================================================== users


@pytest.mark.parametrize("role", NON_ADMIN)
def test_non_admins_cannot_manage_users(env, role):
    c = env.login(role)
    assert c.get(f"{ADMIN}/users").status_code == 403
    assert env.unsafe(c, "POST", f"{ADMIN}/users", json={"email": "x@y.test", "full_name": "X", "role": "admin"}).status_code == 403
    uid = env.users[role.value][0]
    assert env.unsafe(c, "PATCH", f"{ADMIN}/users/{uid}", json={"role": "admin"}).status_code == 403
    assert env.scalar("SELECT r.code FROM users u JOIN roles r ON r.id = u.role_id WHERE u.id = :i", i=uid) == role.value


def test_create_user_hashes_the_password_and_returns_no_secret(env):
    admin = env.login()
    password = "Another-long-passphrase-42"
    r = env.unsafe(admin, "POST", f"{ADMIN}/users", json={"email": " New.Agent@Bank.Test ", "full_name": "New Agent",
                                                         "role": "support", "password": password})  # fmt: skip
    assert r.status_code == 201, r.text
    user = r.json()
    assert (user["email"], user["role"], user["role_label"], user["has_password"], user["is_active"]) == (
        "new.agent@bank.test", "support", "Customer Support Agent", True, True)
    assert "password" not in r.text.lower().replace("has_password", "") and "argon2" not in r.text
    stored = env.scalar("SELECT password_hash FROM users WHERE id = :i", i=user["id"])
    assert stored.startswith("$argon2id$") and password not in stored
    (event,) = [e for e in env.audit("user_created") if e["path"] != "cli"]  # the test's own admin came from the CLI
    assert (event["target_user_id"], event["reason"], event["actor_user_id"]) == (user["id"], "admin:support", env.users["admin"][0])
    assert password not in repr(env.rows("SELECT * FROM audit_events"))
    # The new account can sign in with that password and has exactly its role's permissions.
    c = env.client()
    login = c.post(f"{API}/auth/login", json={"email": "new.agent@bank.test", "password": password}, headers={"Origin": VITE})
    assert login.status_code == 200 and login.json()["user"]["role"] == "support"


def test_user_without_password_cannot_sign_in(env):
    admin = env.login()
    r = env.unsafe(admin, "POST", f"{ADMIN}/users", json={"email": "later@bank.test", "full_name": "Later", "role": "analyst"})
    assert r.status_code == 201 and r.json()["has_password"] is False
    c = env.client()
    assert c.post(f"{API}/auth/login", json={"email": "later@bank.test", "password": PW}, headers={"Origin": VITE}).status_code == 401


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"role": "dba"}, 422, "invalid_request"),
        ({"role": "admin", "permissions": ["audit:read"]}, 422, "invalid_request"),
        ({"password_hash": "$argon2id$v=19$m=65536,t=3,p=4$x$y"}, 422, "invalid_request"),
        ({"email": "not-an-email"}, 422, "invalid_request"),
        ({"email": "agent​@bank.test"}, 422, "invalid_request"),  # zero-width lookalike of agent@bank.test
        ({"password": "short"}, 422, "weak_password"),
        ({"password": "x" * 300}, 422, "invalid_request"),
        ({"full_name": "Bad‮Name"}, 422, "invalid_request"),
    ],
)
def test_invalid_user_input_is_rejected_without_echo(env, body, status, code):
    payload = {"email": "agent@bank.test", "full_name": "Agent", "role": "support"} | body
    r = env.unsafe(env.login(), "POST", f"{ADMIN}/users", json=payload)
    assert (r.status_code, r.json()["code"]) == (status, code), r.text
    for secret in ("short", "x" * 50, "$argon2id$"):
        assert secret not in r.text
    assert env.scalar("SELECT COUNT(*) FROM users WHERE email = 'agent@bank.test'") == 0


def test_duplicate_email_is_a_conflict(env):
    admin = env.login()
    _, email = env.user(RoleCode.SUPPORT)
    r = env.unsafe(admin, "POST", f"{ADMIN}/users", json={"email": email.upper(), "full_name": "Dup", "role": "fraud"})
    assert r.status_code == 409 and r.json()["code"] == "email_taken"


def test_list_search_and_detail(env):
    admin = env.login()
    env.user(RoleCode.SUPPORT, "x")
    env.user(RoleCode.LOAN, "y")
    page = admin.get(f"{ADMIN}/users", params={"q": "loan"}).json()
    assert [u["role"] for u in page["items"]] == ["loan"]
    assert admin.get(f"{ADMIN}/users", params={"q": "%"}).json()["items"] == []  # wildcards are literal
    assert len(admin.get(f"{ADMIN}/users", params={"role": "support"}).json()["items"]) == 1
    page = admin.get(f"{ADMIN}/users", params={"limit": 2}).json()
    assert len(page["items"]) == 2 and page["has_more"] is True
    me = admin.get(f"{ADMIN}/users/{env.users['admin'][0]}").json()
    assert me["active_sessions"] == 1 and me["has_password"] is True and "password_hash" not in me
    assert admin.get(f"{ADMIN}/users/999999").status_code == 404
    for bad in ({"role": "root"}, {"is_active": "maybe"}, {"limit": 1000}, {"sort": "password_hash"}):
        assert admin.get(f"{ADMIN}/users", params=bad).status_code == 422


def test_role_change_revokes_sessions_and_takes_effect(env):
    admin = env.login()
    support = env.login(RoleCode.SUPPORT)
    uid = env.users["support"][0]
    r = env.unsafe(admin, "PATCH", f"{ADMIN}/users/{uid}", json={"role": "analyst"})
    assert r.status_code == 200 and r.json()["role"] == "analyst" and r.json()["active_sessions"] == 0
    assert support.get(f"{API}/auth/session").status_code == 401  # signed out everywhere
    again = env.login(email=env.users["support"][1])
    assert again.get(f"{API}/auth/session").json()["user"]["role"] == "analyst"
    (updated,) = env.audit("user_updated")
    assert (updated["target_user_id"], updated["reason"]) == (uid, "role:support>analyst")
    assert env.audit("session_revoked")[-1]["reason"] == "admin_revoked:1"


def test_deactivation_blocks_sign_in_and_reactivation_restores_it(env):
    admin = env.login()
    fraud = env.login(RoleCode.FRAUD)
    uid, email = env.users["fraud"]
    assert env.unsafe(admin, "PATCH", f"{ADMIN}/users/{uid}", json={"is_active": False}).json()["is_active"] is False
    assert fraud.get(f"{API}/auth/session").status_code == 401
    c = env.client()
    assert c.post(f"{API}/auth/login", json={"email": email, "password": PW}, headers={"Origin": VITE}).status_code == 401
    assert env.unsafe(admin, "PATCH", f"{ADMIN}/users/{uid}", json={"is_active": True}).status_code == 200
    assert c.post(f"{API}/auth/login", json={"email": email, "password": PW}, headers={"Origin": VITE}).status_code == 200
    assert [e["reason"] for e in env.audit("user_updated")] == ["deactivated", "activated"]
    assert env.audit("session_revoked")[-1]["reason"] == "user_inactive:1"


def test_admin_cannot_lock_themselves_out(env):
    admin = env.login()
    me = env.users["admin"][0]
    for body in ({"role": "support"}, {"is_active": False}):
        r = env.unsafe(admin, "PATCH", f"{ADMIN}/users/{me}", json=body)
        assert r.status_code == 409 and r.json()["code"] == "cannot_modify_self"
    assert env.unsafe(admin, "PATCH", f"{ADMIN}/users/{me}", json={"full_name": "Renamed Admin"}).status_code == 200


def test_last_active_administrator_is_protected(env):
    env.login()
    only_admin = env.users["admin"][0]
    service = env.app.state.user_admin
    # A second administrator whose own account was demoted concurrently (their session is still being resolved).
    with pytest.raises(LastAdministrator):
        service.update(Principal(user_id=only_admin + 1000, role="admin"), only_admin, {"is_active": False})
    with pytest.raises(LastAdministrator):
        service.update(Principal(user_id=only_admin + 1000, role="admin"), only_admin, {"role": RoleCode.SUPPORT})
    second = env.login(RoleCode.ADMIN, "b")
    r = env.unsafe(second, "PATCH", f"{ADMIN}/users/{only_admin}", json={"role": "support"})
    assert r.status_code == 200  # another active administrator remains


def test_existing_revoke_sessions_endpoint_still_works(env):
    admin = env.login()
    loan = env.login(RoleCode.LOAN)
    uid = env.users["loan"][0]
    r = env.unsafe(admin, "POST", f"{ADMIN}/users/{uid}/revoke-sessions")
    assert r.json() == {"user_id": uid, "revoked": 1} and loan.get(f"{API}/auth/session").status_code == 401


def test_user_audit_history_filter(env):
    admin = env.login()
    uid = env.user(RoleCode.SUPPORT)[0]
    env.unsafe(admin, "PATCH", f"{ADMIN}/users/{uid}", json={"full_name": "Renamed"})
    events = admin.get(f"{ADMIN}/audit-events", params={"user_id": uid}).json()
    assert {e["event_type"] for e in events} >= {"user_created", "user_updated"}
    assert all(uid in (e["actor_user_id"], e["target_user_id"]) for e in events)
    assert "Renamed" not in repr(events)
