"""Real MySQL: temporary access with dual approval (Task 05).

Nothing is granted until two different approvers, neither the requester, approve; a grant covers one record,
the requested fields and the requester only; it ends after at most 30 minutes (server clock) or on revocation;
concurrent decisions cannot produce two second approvals.
"""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from app.models.enums import ApprovalDecision, RoleCode
from app.privacy import Principal
from app.services.workspace_errors import Forbidden
from tests.mysql.admin_env import ADMIN, API, clean, make_env
from tests.mysql.support_env import SUPPORT, agent, assign, seed

APPROVALS = f"{ADMIN}/access-approvals"


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()
    clean(mysql_engine)


@pytest.fixture
def world(env):
    data = seed(env)
    admin1 = env.login(RoleCode.ADMIN, "1")
    admin2 = env.login(RoleCode.ADMIN, "2")
    admin3 = env.login(RoleCode.ADMIN, "3")
    a, a_id = agent(env, "a")
    b, b_id = agent(env, "b")
    assign(env, admin1, a_id, data["customers"][0], ticket_id=data["ticket"])
    assign(env, admin1, b_id, data["customers"][1])
    return {**data, "admin1": admin1, "admin2": admin2, "admin3": admin3, "a": a, "a_id": a_id, "b": b, "b_id": b_id}


def _request(env, c, customer, **overrides):  # noqa: ANN001, ANN202
    body = {"table": "customers", "record_id": customer, "fields": ["phone", "card_number"],
            "reason": "Customer disputes a charge and asked us to confirm the full number.", "minutes": 30} | overrides  # fmt: skip
    return env.unsafe(c, "POST", f"{SUPPORT}/access-requests", json=body)


def _decide(env, c, rid, decision="approve"):  # noqa: ANN001, ANN202
    return env.unsafe(c, "POST", f"{APPROVALS}/{rid}/decision", json={"decision": decision})


def _detail(c, customer):  # noqa: ANN001, ANN202
    return c.get(f"{SUPPORT}/records/nishjay_business/customers/{customer}")


def test_request_is_validated_and_scoped(world, env):
    a, cust = world["a"], world["customers"][0]
    assert _request(env, a, cust, minutes=31).status_code == 422
    assert _request(env, a, cust, minutes=0).status_code == 422
    assert _request(env, a, cust, fields=["password"]).status_code == 422
    assert _request(env, a, cust, fields=["id"]).status_code == 422
    assert _request(env, a, cust, fields=[]).status_code == 422
    assert _request(env, a, cust, reason="short").status_code == 422
    assert _request(env, a, cust, table="loans").status_code == 403  # no dataset permission
    assert _request(env, a, world["customers"][1]).status_code == 404  # B's customer, not A's
    assert _request(env, a, 999999).status_code == 404
    assert _request(env, a, cust, source="banking_db").status_code == 404
    assert env.scalar("SELECT COUNT(*) FROM temporary_access_requests") == 0


def test_request_is_pending_and_approvers_are_notified(world, env):
    r = _request(env, world["a"], world["customers"][0], reason="Customer disputes card 4111111111111111 charge, please allow.")
    assert r.status_code == 201
    req = r.json()
    assert req["status"] == "pending" and req["approvals"] == 0 and not req["active"] and req["requested_minutes"] == 30
    assert "4111111111111111" not in req["reason"] and "[CARD]" in req["reason"]  # sanitised before storage
    for admin in ("admin1", "admin2", "admin3"):
        items = world[admin].get(f"{API}/notifications").json()["items"]
        assert any(i["category"] == "access_request" and i["link_id"] == req["id"] for i in items)
    assert _request(env, world["a"], world["customers"][0], fields=["phone"]).status_code == 409  # overlapping open request
    assert env.audit("access_requested")[-1]["record_id"] == str(req["id"])


def test_requester_cannot_approve_own_request(world, env):
    rid = _request(env, world["a"], world["customers"][0]).json()["id"]
    # The requester holds no approval permission at all...
    assert _decide(env, world["a"], rid).status_code == 403
    # ...and even an approver identity equal to the requester is refused by the service (and by a DB CHECK).
    svc = env.app.state.access_requests
    with pytest.raises(Forbidden):
        svc.decide(Principal(world["a_id"], "admin"), rid, ApprovalDecision.APPROVE, None, None)
    assert env.audit("access_decided")[-1]["reason"] == "self_approval"
    assert env.scalar("SELECT approver1_user_id FROM temporary_access_requests WHERE id = :i", i=rid) is None


def test_one_approval_is_not_enough_and_the_same_approver_cannot_approve_twice(world, env):
    a, cust = world["a"], world["customers"][0]
    rid = _request(env, a, cust).json()["id"]
    first = _decide(env, world["admin1"], rid).json()
    assert first["status"] == "pending" and first["approvals"] == 1 and first["expires_at"] is None
    assert _detail(a, cust).json()["granted"] == {}  # still masked
    again = _decide(env, world["admin1"], rid)
    assert again.status_code == 409 and again.json()["code"] == "conflict"
    assert env.audit("access_decided")[-1]["reason"] == "duplicate_approver"
    second = _decide(env, world["admin2"], rid).json()
    assert second["status"] == "approved" and second["approvals"] == 2 and second["active"]
    assert second["approver1_user_id"] != second["approver2_user_id"]
    assert second["seconds_remaining"] == 1800
    assert _decide(env, world["admin3"], rid).status_code == 409  # no third decision on a decided request


def test_grant_shows_only_the_approved_fields_of_the_approved_record_to_the_requester(world, env):
    a, cust = world["a"], world["customers"][0]
    rid = _request(env, a, cust, fields=["phone"], minutes=10).json()["id"]
    _decide(env, world["admin1"], rid)
    _decide(env, world["admin2"], rid)
    body = _detail(a, cust).json()
    assert body["granted"] == {"phone": "+91 98765 43210"} and body["grants"][0]["id"] == rid
    assert "4111111111111111" not in str(body)  # card was not requested: still masked
    assert body["item"]["phone"] != "+91 98765 43210"  # the masked view itself is unchanged
    grant_reads = [e for e in env.audit("data_access") if e["reason"] == f"temporary_grant:{rid}"]
    assert len(grant_reads) == 1 and grant_reads[0]["record_id"] == str(cust) and grant_reads[0]["actor_user_id"] == world["a_id"]
    # another record, another agent: nothing
    # Task 07: other records, and other agents, are outside the record scope altogether (404, nothing granted)
    assert _detail(a, world["customers"][2]).status_code == 404
    assert _detail(world["b"], cust).status_code == 404
    # list / search results never carry granted values
    assert "98765 43210" not in a.get(f"{SUPPORT}/records", params={"source": "nishjay_business", "table": "customers"}).text
    notes = a.get(f"{API}/notifications").json()["items"]
    assert any(n["category"] == "access_decision" and "approved by two approvers" in n["message"] for n in notes)


def test_grant_expires_after_the_approved_duration_on_the_server_clock(world, env):
    a, cust = world["a"], world["customers"][0]
    rid = _request(env, a, cust, fields=["phone"], minutes=30).json()["id"]
    _decide(env, world["admin1"], rid)
    _decide(env, world["admin2"], rid)
    env.clock.advance(minutes=29, seconds=59)
    a = env.login(RoleCode.SUPPORT, "a")
    assert _detail(a, cust).json()["granted"] == {"phone": "+91 98765 43210"}
    env.clock.advance(seconds=1)  # exactly 30 minutes
    a = env.login(RoleCode.SUPPORT, "a")
    body = _detail(a, cust).json()
    assert body["granted"] == {} and body["grants"] == []
    req = a.get(f"{SUPPORT}/access-requests/{rid}").json()
    assert req["status"] == "expired" and not req["active"] and req["seconds_remaining"] == 0
    assert any(n["category"] == "access_expired" for n in a.get(f"{API}/notifications").json()["items"])
    assert len(env.audit("access_expired")) == 1
    admin3 = env.login(RoleCode.ADMIN, "3")  # the old session passed its idle timeout
    assert env.unsafe(admin3, "POST", f"{APPROVALS}/{rid}/revoke").status_code == 409


def test_grant_never_exceeds_thirty_minutes(world, env):
    rid = _request(env, world["a"], world["customers"][0], fields=["phone"], minutes=30).json()["id"]
    _decide(env, world["admin1"], rid)
    out = _decide(env, world["admin2"], rid).json()
    from datetime import datetime

    granted, expires = datetime.fromisoformat(out["granted_at"]), datetime.fromisoformat(out["expires_at"])
    assert expires - granted == timedelta(minutes=30)


def test_revoked_and_rejected_requests_grant_nothing(world, env):
    a, cust = world["a"], world["customers"][0]
    rid = _request(env, a, cust, fields=["phone"]).json()["id"]
    _decide(env, world["admin1"], rid)
    _decide(env, world["admin2"], rid)
    assert _detail(a, cust).json()["granted"]
    r = env.unsafe(world["admin3"], "POST", f"{APPROVALS}/{rid}/revoke")
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    assert _detail(a, cust).json()["granted"] == {}
    assert _decide(env, world["admin3"], rid).status_code == 409
    # rejection
    rid2 = _request(env, a, cust, fields=["email"]).json()["id"]
    rej = _decide(env, world["admin1"], rid2, "reject").json()
    assert rej["status"] == "rejected" and rej["granted_at"] is None
    assert _decide(env, world["admin2"], rid2).status_code == 409
    assert _detail(a, cust).json()["granted"] == {}
    # approve after a first approval + rejection by the second approver: still nothing
    rid3 = _request(env, a, cust, fields=["full_name"]).json()["id"]
    _decide(env, world["admin1"], rid3)
    assert _decide(env, world["admin2"], rid3, "reject").json()["status"] == "rejected"
    assert _detail(a, cust).json()["granted"] == {}


def test_requester_can_withdraw_and_cannot_touch_others(world, env):
    rid = _request(env, world["a"], world["customers"][0], fields=["phone"]).json()["id"]
    assert env.unsafe(world["b"], "POST", f"{SUPPORT}/access-requests/{rid}/revoke").status_code == 404
    assert world["b"].get(f"{SUPPORT}/access-requests/{rid}").status_code == 404
    assert env.unsafe(world["a"], "POST", f"{SUPPORT}/access-requests/{rid}/revoke").json()["status"] == "revoked"
    assert _decide(env, world["admin1"], rid).status_code == 409


def test_concurrent_second_approvals_produce_exactly_one_grant(world, env):
    rid = _request(env, world["a"], world["customers"][0], fields=["phone"]).json()["id"]
    _decide(env, world["admin1"], rid)
    results: list[int] = []
    barrier = threading.Barrier(2)

    def go(c):  # noqa: ANN001, ANN202
        barrier.wait()
        results.append(_decide(env, c, rid).status_code)

    threads = [threading.Thread(target=go, args=(world[k],)) for k in ("admin2", "admin3")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 409]
    row = env.rows("SELECT status, approver1_user_id, approver2_user_id FROM temporary_access_requests WHERE id = :i", i=rid)[0]
    assert row.status == "approved" and row.approver2_user_id not in (None, row.approver1_user_id)
    assert len([e for e in env.audit("access_decided") if e["outcome"] == "success" and e["reason"] == "approve:2of2:granted"]) == 1


def test_approver_list_shows_requester_and_no_customer_values(world, env):
    _request(env, world["a"], world["customers"][0])
    page = world["admin1"].get(APPROVALS, params={"status": "pending"}).json()
    assert len(page["items"]) == 1 and page["items"][0]["requester_email"].startswith("supporta")
    assert "98765" not in str(page) and "4111" not in str(page)
