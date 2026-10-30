"""Real MySQL: the Customer Support workspace API (Task 05).

Authentication and role checks, assignment isolation, notes, completion, follow-ups, schema discovery, masked
search, record detail, blind checks, notifications and activity. Temporary access and the AI gateway have their
own files. Every test starts from an empty *_test database plus synthetic customers and an explicit policy.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest

from app.models.enums import RoleCode
from tests.mysql.admin_env import ADMIN, API, NON_ADMIN, clean, make_env
from tests.mysql.support_env import RAW, SUPPORT, agent, assign, seed


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()
    clean(mysql_engine)


@pytest.fixture
def world(env):
    data = seed(env)
    admin = env.login(RoleCode.ADMIN)
    a, a_id = agent(env, "a")
    b, b_id = agent(env, "b")
    t1 = assign(env, admin, a_id, data["customers"][0], ticket_id=data["ticket"])
    t2 = assign(env, admin, a_id, data["customers"][1], task_type="email", due=env.clock.t + timedelta(days=2), priority="low")
    t3 = assign(env, admin, b_id, data["customers"][2], task_type="follow_up")
    return {**data, "admin": admin, "a": a, "a_id": a_id, "b": b, "b_id": b_id, "t1": t1, "t2": t2, "t3": t3}


def _no_raw(text: str, allowed: tuple[str, ...] = ()) -> None:
    for raw in RAW:
        if raw not in allowed:
            assert raw not in text, raw


# ------------------------------------------------------------------ authentication and authorization

GETS = ["/overview", "/tasks", "/sources", "/activity", "/blind-checks/rules", "/access-requests", "/assistant/status",
        "/records?source=nishjay_business&table=customers", "/masking/customers"]  # fmt: skip


def test_unauthenticated_requests_are_rejected(env):
    c = env.client()
    for path in GETS:
        assert c.get(SUPPORT + path).status_code == 401, path
    assert c.get(f"{API}/notifications").status_code == 401


@pytest.mark.parametrize("role", [RoleCode.ADMIN, RoleCode.ANALYST, RoleCode.FRAUD, RoleCode.LOAN])
def test_other_roles_cannot_use_the_support_workspace(env, role):
    c = env.login(role)
    for path in GETS:
        r = c.get(SUPPORT + path)
        assert r.status_code == 403 and r.json()["code"] == "forbidden", path
    assert env.unsafe(c, "POST", f"{SUPPORT}/blind-checks", json={"rule_id": "card_on_file", "customer_id": 1}).status_code == 403


@pytest.mark.parametrize("role", NON_ADMIN)
def test_only_administrators_assign_tasks_and_decide_access(env, role):
    c = env.login(role)
    assert c.get(f"{ADMIN}/support-tasks").status_code == 403
    assert c.get(f"{ADMIN}/access-approvals").status_code == 403
    assert env.unsafe(c, "POST", f"{ADMIN}/access-approvals/1/decision", json={"decision": "approve"}).status_code == 403


def test_writes_need_the_csrf_token(world, env):
    r = env.unsafe(world["a"], "POST", f"{SUPPORT}/tasks/{world['t1']}/notes", json={"text": "hello"}, csrf=False)
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    assert env.scalar("SELECT COUNT(*) FROM crm_notes") == 0


def test_client_cannot_send_a_role_or_user_id(world, env):
    r = env.unsafe(world["a"], "POST", f"{SUPPORT}/tasks/{world['t1']}/notes",
                   json={"text": "Secret 4111111111111111", "author_user_id": 987654321})
    assert r.status_code == 422  # extra field refused; the error names locations only, never submitted values
    assert "987654321" not in r.text and "4111" not in r.text
    assert env.scalar("SELECT COUNT(*) FROM crm_notes") == 0
    r = world["a"].get(f"{SUPPORT}/tasks", params={"role": "admin"})
    assert r.status_code == 422


# ------------------------------------------------------------------ assignments

def test_admin_assignment_validates_assignee_and_notifies(world, env):
    analyst_id, _ = env.user(RoleCode.ANALYST)
    r = env.unsafe(world["admin"], "POST", f"{ADMIN}/support-tasks", json={
        "assignee_user_id": analyst_id, "customer_id": world["customers"][0], "task_type": "call", "title": "x",
        "due_at": env.clock.t.isoformat()})  # fmt: skip
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"
    n = world["a"].get(f"{API}/notifications").json()
    assert n["unread_count"] == 2 and {i["category"] for i in n["items"]} == {"assignment"}
    assert all(i["link_type"] == "task" for i in n["items"])
    _no_raw(str(n))
    assert len(env.audit("task_assigned")) == 3


def test_task_titles_are_sanitised_before_storage(world, env):
    tid = assign(env, world["admin"], world["a_id"], world["customers"][0], title="Call back on +91 98765 43210 re card 4111111111111111")
    title = env.scalar("SELECT title FROM support_tasks WHERE id = :i", i=tid)
    assert "98765" not in title and "4111" not in title and "[PHONE]" in title and "[CARD]" in title


def test_agents_see_only_their_own_assignments(world):
    a_items = world["a"].get(f"{SUPPORT}/tasks").json()["items"]
    b_items = world["b"].get(f"{SUPPORT}/tasks").json()["items"]
    assert {t["id"] for t in a_items} == {world["t1"], world["t2"]}
    assert {t["id"] for t in b_items} == {world["t3"]}
    assert world["b"].get(f"{SUPPORT}/tasks/{world['t1']}").status_code == 404  # looks like a missing task
    for path, body in (("notes", {"text": "x"}), ("complete", None), ("follow-up", {"due_at": "2026-11-01T10:00:00"}),
                       ("status", {"status": "in_progress"})):  # fmt: skip
        r = world["b"].post(f"{SUPPORT}/tasks/{world['t1']}/{path}", json=body,
                            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": world["b"].csrf})  # fmt: skip
        assert r.status_code == 404, path


def test_task_list_masks_customers_through_the_policy(world, env):
    r = world["a"].get(f"{SUPPORT}/tasks")
    first = next(t for t in r.json()["items"] if t["id"] == world["t1"])
    assert first["customer"]["ref"] == "CUS-5001"  # policy: none
    assert first["customer"]["name"].startswith("R") and "Ravi" not in first["customer"]["name"]
    assert first["customer"]["phone"].endswith("3210") and "98765" not in first["customer"]["phone"]
    _no_raw(r.text)
    assert env.scalar("SELECT COUNT(*) FROM audit_events WHERE event_type = 'data_access' AND resource = 'customers'") >= 1


def test_customer_details_are_absent_without_a_policy(world, env):
    with env.engine.begin() as c:
        c.exec_driver_sql("UPDATE privacy_policy_rules SET is_active = 0 WHERE resource = 'customers'")
    item = world["a"].get(f"{SUPPORT}/tasks").json()["items"][0]
    assert item["customer"] is None and item["customer_restricted_reason"] == "no_policy"


def test_filters_search_sort_and_date(world, env):
    a = world["a"]
    assert [t["id"] for t in a.get(f"{SUPPORT}/tasks", params={"filter": "email"}).json()["items"]] == [world["t2"]]
    assert [t["id"] for t in a.get(f"{SUPPORT}/tasks", params={"filter": "call"}).json()["items"]] == [world["t1"]]
    today = env.clock.t.date().isoformat()
    assert [t["id"] for t in a.get(f"{SUPPORT}/tasks", params={"day": today}).json()["items"]] == [world["t1"]]
    assert [t["id"] for t in a.get(f"{SUPPORT}/tasks", params={"sort": "priority"}).json()["items"]] == [world["t1"], world["t2"]]
    assert [t["id"] for t in a.get(f"{SUPPORT}/tasks", params={"q": "CUS-5002"}).json()["items"]] == [world["t2"]]  # ref visible
    assert a.get(f"{SUPPORT}/tasks", params={"q": "%"}).json()["items"] == []  # LIKE wildcards are literal
    assert a.get(f"{SUPPORT}/tasks", params={"filter": "bogus"}).status_code == 422


def test_note_is_persisted_without_completing_the_task(world, env):
    a, t1 = world["a"], world["t1"]
    r = env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/notes", json={"text": "Customer confirmed new number +91 99999 00000."})
    assert r.status_code == 201
    note_id = r.json()["id"]
    row = env.rows("SELECT customer_id, author_user_id FROM crm_notes WHERE id = :i", i=note_id)[0]
    assert row.customer_id == world["customers"][0] and row.author_user_id == world["a_id"]
    assert env.scalar("SELECT task_id FROM support_task_notes WHERE note_id = :i", i=note_id) == t1
    assert env.scalar("SELECT status FROM support_tasks WHERE id = :i", i=t1) == "new"  # unchanged
    detail = a.get(f"{SUPPORT}/tasks/{t1}").json()
    note = next(n for n in detail["notes"] if n["id"] == note_id)
    assert note["by_me"] and note["task_id"] == t1 and "[PHONE]" in note["text"] and "99999" not in note["text"]
    assert detail["ticket"]["ticket_ref"] == "TKT-9001" and "4111" not in str(detail["ticket"])  # sanitised description
    ev = env.audit("note_added")[-1]
    assert ev["record_id"] == str(note_id) and ev["reason"] == f"task:{t1}" and "99999" not in str(ev)
    # visible in the customer's timeline (Customer Records)
    rec = a.get(f"{SUPPORT}/records/nishjay_business/customers/{world['customers'][0]}").json()
    assert any(n.get("id") == note_id for n in rec["related"]["notes"]["items"])


def test_note_validation(world, env):
    for text in ("", "   ", "x" * 2001):
        assert env.unsafe(world["a"], "POST", f"{SUPPORT}/tasks/{world['t1']}/notes", json={"text": text}).status_code == 422


def test_explicit_completion_moves_the_task_to_completed(world, env):
    a, t1 = world["a"], world["t1"]
    env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/notes", json={"text": "Done."})
    assert env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/status", json={"status": "in_progress"}).status_code == 204
    assert env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/complete").status_code == 204
    active = {t["id"] for t in a.get(f"{SUPPORT}/tasks").json()["items"]}
    done = a.get(f"{SUPPORT}/tasks", params={"filter": "completed"}).json()["items"]
    assert t1 not in active and [t["id"] for t in done] == [t1] and done[0]["completed_at"] and done[0]["note_count"] == 1
    assert env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/complete").status_code == 409
    assert env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/status", json={"status": "pending"}).status_code == 409
    assert [e["reason"] for e in env.audit("task_updated")] == ["in_progress", "completed"]


def test_follow_up_is_persisted_with_validated_due_date(world, env):
    a, t1 = world["a"], world["t1"]
    due = env.clock.t + timedelta(days=3)
    r = env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/follow-up", json={"due_at": due.isoformat(), "title": "Check refund"})
    assert r.status_code == 201
    new = r.json()["id"]
    row = env.rows("SELECT task_type, status, parent_task_id, assigned_to_user_id, due_at FROM support_tasks WHERE id = :i", i=new)[0]
    assert (row.task_type, row.status, row.parent_task_id, row.assigned_to_user_id, row.due_at) == ("follow_up", "new", t1, world["a_id"], due)
    for bad in (env.clock.t - timedelta(minutes=1), env.clock.t + timedelta(days=181)):
        assert env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/follow-up", json={"due_at": bad.isoformat()}).status_code == 422
    assert env.unsafe(a, "POST", f"{SUPPORT}/tasks/{t1}/follow-up", json={"due_at": "not a date"}).status_code == 422


def test_overview_counts_only_persisted_own_work(world, env):
    o = world["a"].get(f"{SUPPORT}/overview").json()
    assert o["metrics"] == {"assigned_today": 1, "follow_ups_pending": 0, "new_cases": 2, "open_tasks": 2, "overdue": 0, "access_requests": 0}
    assert [t["id"] for t in o["queue"]] == [world["t1"], world["t2"]]
    assert o["unread_count"] == 2
    env.unsafe(world["a"], "POST", f"{SUPPORT}/tasks/{world['t1']}/follow-up", json={"due_at": (env.clock.t + timedelta(hours=5)).isoformat()})
    env.unsafe(world["a"], "POST", f"{SUPPORT}/tasks/{world['t1']}/complete")
    env.clock.advance(days=3)
    a = env.login(RoleCode.SUPPORT, "a")  # the old session passed its idle timeout
    o = a.get(f"{SUPPORT}/overview").json()["metrics"]
    assert o["follow_ups_pending"] == 1 and o["open_tasks"] == 2 and o["overdue"] == 2 and o["assigned_today"] == 0


# ------------------------------------------------------------------ records and masking

def test_schema_discovery_lists_only_permitted_tables(world):
    src = world["a"].get(f"{SUPPORT}/sources").json()
    assert [s["id"] for s in src] == ["nishjay_business"] and src[0]["synthetic"] is True
    tables = {t["name"]: t for t in src[0]["tables"]}
    assert set(tables) == {"customers", "transactions", "support_tickets", "crm_notes", "accounts"}  # no loans, KYC or fraud alerts (Task 07: + accounts)
    cols = {c["field"]: c for c in tables["customers"]["columns"]}
    assert cols["card_number"]["strategy"] == "account" and not cols["card_number"]["searchable"]
    assert cols["customer_ref"]["searchable"] and not cols["balance"]["allowed"]


def test_search_returns_masked_rows_and_enforces_field_rules(world, env):
    a = world["a"]
    base = {"source": "nishjay_business", "table": "customers"}
    r = a.get(f"{SUPPORT}/records", params=base)
    # Task 07: only the two customers assigned to agent A (customer 3 is agent B's)
    assert r.status_code == 200 and [i["customer_ref"] for i in r.json()["items"]] == ["CUS-5001", "CUS-5002"]
    assert "balance" not in r.json()["columns"] and "account_number" not in r.json()["columns"]
    _no_raw(r.text)
    hit = a.get(f"{SUPPORT}/records", params=base | {"field": "customer_ref", "value": "CUS-5002"}).json()["items"]
    assert len(hit) == 1 and hit[0]["card_number"].endswith("5559") and "5500005555555559" not in str(hit)
    # searching / sorting on a masked or denied field would reveal it: refused
    for extra in ({"field": "email", "value": "ravi.kumar@example.test"}, {"field": "card_number", "value": "4111111111111111"},
                  {"sort": "balance"}, {"sort": "phone"}):  # fmt: skip
        r = a.get(f"{SUPPORT}/records", params=base | extra)
        assert r.status_code == 403 and r.json()["code"] == "filter_not_permitted", extra
        assert "4111" not in r.text and "ravi.kumar" not in r.text
    # injection attempts are plain values / unknown identifiers
    assert a.get(f"{SUPPORT}/records", params=base | {"field": "customer_ref", "value": "' OR 1=1 --"}).json()["items"] == []
    assert a.get(f"{SUPPORT}/records", params=base | {"field": "customer_ref;drop", "value": "x"}).status_code == 422
    assert a.get(f"{SUPPORT}/records", params={"source": "nishjay_business", "table": "loans"}).status_code == 404
    assert a.get(f"{SUPPORT}/records", params={"source": "banking_db", "table": "customers"}).status_code == 404
    assert a.get(f"{SUPPORT}/records", params=base | {"field": "segment", "value": "not-a-segment"}).status_code == 422
    denied = world["a"].get(f"{API}/notifications").json()["items"]
    assert any(n["category"] == "denied" for n in denied)


def test_record_detail_explains_each_field_without_raw_values(world):
    r = world["a"].get(f"{SUPPORT}/records/nishjay_business/customers/{world['customers'][0]}")
    assert r.status_code == 200
    body = r.json()
    _no_raw(r.text)
    fields = {f["field"]: f for f in body["fields"]}
    assert fields["card_number"]["strategy"] == "account" and "last 4" in fields["card_number"]["explanation"]
    assert fields["card_number"]["rule_id"] is not None
    assert not fields["balance"]["allowed"] and "default deny" in fields["balance"]["explanation"]
    assert body["granted"] == {} and body["assigned_to_me"] is True
    assert body["related"]["cases"]["items"][0]["ticket_ref"] == "TKT-9001"
    # Task 07: a customer the agent does not work on is outside the record scope: it looks like a missing record
    other = world["a"].get(f"{SUPPORT}/records/nishjay_business/customers/{world['customers'][2]}")
    assert other.status_code == 404 and other.json()["code"] == "not_found" and "CUS-5003" not in other.text


def test_masking_tab_is_read_only_and_policy_driven(world, env):
    m = world["a"].get(f"{SUPPORT}/masking/customers").json()
    assert {f["field"]: f["strategy"] for f in m["fields"]}["phone"] == "phone"
    assert world["a"].get(f"{SUPPORT}/masking/loans").status_code == 404
    with env.engine.begin() as c:  # an admin change is effective on the next request (no restart)
        c.exec_driver_sql("UPDATE privacy_policy_rules SET strategy = 'redact', reveal_last = NULL WHERE resource = 'customers' AND field_name = 'phone'")
    assert {f["field"]: f["strategy"] for f in world["a"].get(f"{SUPPORT}/masking/customers").json()["fields"]}["phone"] == "redact"
    assert world["a"].put(f"{SUPPORT}/masking/customers", json={}).status_code == 405


# ------------------------------------------------------------------ blind checks

def _check(env, c, rule, customer, value=None):  # noqa: ANN001, ANN202
    return env.unsafe(c, "POST", f"{SUPPORT}/blind-checks", json={"rule_id": rule, "customer_id": customer, "value": value})


def test_blind_checks_return_only_a_boolean_and_are_audited(world, env):
    a, cust = world["a"], world["customers"][0]
    assert {r["id"] for r in a.get(f"{SUPPORT}/blind-checks/rules").json()} >= {"card_last4_match", "kyc_verified"}
    ok = _check(env, a, "card_last4_match", cust, "1111")
    assert ok.status_code == 200 and ok.json()["result"] is True and ok.json()["rule_version"] == 1
    no_resp = _check(env, a, "card_last4_match", cust, "9999")
    no = no_resp.json()
    assert no["result"] is False and no["status"] == "completed"
    assert _check(env, a, "email_match", cust, "RAVI.KUMAR@example.test").json()["result"] is True
    assert _check(env, a, "kyc_verified", cust).json()["result"] is False
    for r in (ok, no_resp):
        _no_raw(r.text)
        assert set(r.json()) == {"rule_id", "rule_name", "rule_version", "customer_id", "result", "status", "reason_code",
                                 "executed_at", "audit_event_id"}  # no stored or submitted value is echoed
    events = env.audit("blind_check")
    assert [e["reason"] for e in events][:2] == ["card_last4_match:v1:true", "card_last4_match:v1:false"]
    assert all("9999" not in str(e) and "4111" not in str(e) and "ravi" not in str(e).lower() for e in events)
    assert ok.json()["audit_event_id"] == events[0]["id"]


def test_blind_check_validation_scope_and_not_evaluable(world, env):
    a = world["a"]
    assert _check(env, a, "card_last4_match", world["customers"][0], "12a4").status_code == 422
    assert _check(env, a, "card_last4_match", world["customers"][0], None).status_code == 422
    assert _check(env, a, "kyc_verified", world["customers"][0], "x").status_code == 422
    assert _check(env, a, "balance_over", world["customers"][0], "1").status_code == 403  # no such rule
    assert _check(env, a, "card_on_file", world["customers"][2]).status_code == 404  # B's customer, not A's
    b = _check(env, world["b"], "card_last4_match", world["customers"][2], "1234").json()
    assert b["result"] is None and b["status"] == "not_evaluable" and b["reason_code"] == "no_card_on_file"


def test_blind_checks_are_rate_limited(world, env):
    a, cust = world["a"], world["customers"][0]
    for value in ("0001", "0002", "0003"):
        assert _check(env, a, "card_last4_match", cust, value).status_code == 200
    r = _check(env, a, "card_last4_match", cust, "1111")  # 4th guess within the hour
    assert r.status_code == 429 and "result" not in r.json()
    assert env.audit("blind_check")[-1]["outcome"] == "denied"
    env.clock.advance(hours=1, seconds=1)
    a = env.login(RoleCode.SUPPORT, "a")  # the old session passed its idle timeout
    assert _check(env, a, "card_last4_match", cust, "1111").json()["result"] is True


# ------------------------------------------------------------------ notifications and activity

def test_notifications_are_private_and_track_read_state(world, env):
    a, b = world["a"], world["b"]
    items = a.get(f"{API}/notifications").json()["items"]
    first = items[0]["id"]
    b_items = b.get(f"{API}/notifications").json()["items"]
    assert {i["id"] for i in items}.isdisjoint({i["id"] for i in b_items})
    assert env.unsafe(b, "POST", f"{API}/notifications/{first}/read").status_code == 404  # someone else's
    assert env.unsafe(a, "POST", f"{API}/notifications/{first}/read").status_code == 204
    assert a.get(f"{API}/notifications").json()["unread_count"] == 1
    assert a.get(f"{API}/notifications", params={"unread_only": True}).json()["items"][0]["id"] != first
    assert env.unsafe(a, "POST", f"{API}/notifications/read-all").json() == {"marked": 1}
    assert a.get(f"{API}/notifications").json()["unread_count"] == 0
    # persisted: a new session sees the same state
    again = env.login(RoleCode.SUPPORT, "a")
    assert again.get(f"{API}/notifications").json()["unread_count"] == 0 and len(again.get(f"{API}/notifications").json()["items"]) == 2


def test_my_activity_lists_only_my_backend_events(world, env):
    a = world["a"]
    env.unsafe(a, "POST", f"{SUPPORT}/tasks/{world['t1']}/notes", json={"text": "Spoke to customer."})
    _check(env, a, "card_on_file", world["customers"][0])
    env.unsafe(world["b"], "POST", f"{SUPPORT}/tasks/{world['t3']}/notes", json={"text": "B's note"})
    items = a.get(f"{SUPPORT}/activity").json()["items"]
    types = [i["event_type"] for i in items]
    assert "blind_check" in types and "note_added" in types and "login_succeeded" in types
    b_note = env.audit("note_added")[-1]["id"]
    assert b_note not in {i["id"] for i in items}
    assert {i["event_type"] for i in a.get(f"{SUPPORT}/activity", params={"q": "blind"}).json()["items"]} == {"blind_check"}
    assert all(i["outcome"] == "denied" for i in a.get(f"{SUPPORT}/activity", params={"outcome": "denied"}).json()["items"])


def test_no_raw_customer_data_in_logs(world, env, caplog):
    caplog.set_level(logging.DEBUG)
    a = world["a"]
    a.get(f"{SUPPORT}/tasks")
    a.get(f"{SUPPORT}/records", params={"source": "nishjay_business", "table": "customers"})
    a.get(f"{SUPPORT}/records/nishjay_business/customers/{world['customers'][0]}")
    _check(env, a, "card_last4_match", world["customers"][0], "1111")
    env.unsafe(a, "POST", f"{SUPPORT}/tasks/{world['t1']}/notes", json={"text": "Card 4111111111111111 verified by phone"})
    _no_raw(caplog.text)
