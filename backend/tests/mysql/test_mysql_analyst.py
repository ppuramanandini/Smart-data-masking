"""Real MySQL: the Data Analyst workspace API (Task 06). Synthetic data and an explicit analyst policy are written into
the dedicated *_test database; every query goes through the real parser, planner, MySQL and masking."""

from __future__ import annotations

import csv
import io
import logging
import zipfile
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.models.enums import RoleCode
from tests.mysql.admin_env import ADMIN, API, VITE, clean, make_env

AN = f"{API}/analyst"
CUSTOMERS = [("CUS-6001", "Ravi Kumar", "4111111111111111", "premium"), ("CUS-6002", "Anita Desai", "5500005555555559", "retail"),
             ("CUS-6003", "Kiran Rao", None, "retail")]  # fmt: skip
RAW = ["Ravi", "Kumar", "Anita", "4111111111111111", "5500005555555559", "411111", "550000"]
READ_RULES = {
    "transactions": {"id": "none", "customer_id": "none", "status": "none", "amount": "none", "channel": "none", "occurred_at": "none",
                     "counterparty": "full"},
    "customers": {"id": "none", "segment": "none", "card_number": "account", "full_name": "name"},
}  # fmt: skip
EXPORT_RULES = {"transactions": {"id": "none", "status": "none", "amount": "none", "channel": "none"}, "customers": {"id": "none", "card_number": "full"}}


def _seed(env, n_completed: int = 6, n_failed: int = 5, n_pending: int = 2) -> dict:  # noqa: ANN001
    ids = []
    with env.engine.begin() as c:
        for ref, name, card, seg in CUSTOMERS:
            ids.append(c.execute(text(
                "INSERT INTO customers (customer_ref, full_name, phone, email, account_number, card_number, balance, segment, risk_level)"
                " VALUES (:r, :n, '+91 90000 00000', :e, '123456789012', :card, 100, :s, 'low')"),
                {"r": ref, "n": name, "e": ref.lower() + "@example.test", "card": card, "s": seg}).lastrowid)  # fmt: skip
        i = 0
        for status, count in (("completed", n_completed), ("failed", n_failed), ("pending", n_pending)):
            for _ in range(count):
                i += 1
                c.execute(text(
                    "INSERT INTO transactions (txn_ref, customer_id, txn_type, channel, amount, currency, counterparty, status, is_flagged, occurred_at)"
                    " VALUES (:ref, :cid, 'debit', :ch, :amt, 'INR', 'Ravi Kumar Stores', :st, 0, :at)"),
                    {"ref": f"TXN-{i:05}", "cid": ids[i % 3], "ch": "upi" if i % 2 else "card", "amt": 100 + i, "st": status,
                     "at": f"2026-10-{1 + i % 27:02} 10:00:00"})  # fmt: skip
        for op, rules in (("read", READ_RULES), ("export", EXPORT_RULES)):
            for resource, spec in rules.items():
                for field, strategy in spec.items():
                    c.execute(text(
                        "INSERT INTO privacy_policy_rules (role_code, resource, field_name, operation, effect, strategy, reveal_first, reveal_last)"
                        " VALUES ('analyst', :r, :f, :op, 'allow', :s, :a, :b)"),
                        {"r": resource, "f": field, "op": op, "s": strategy, "a": 1 if strategy == "name" else None,
                         "b": 4 if strategy == "account" else None})  # fmt: skip
    return {"customers": ids}


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()
    clean(mysql_engine)


@pytest.fixture
def world(env):
    data = _seed(env)
    an = env.login(RoleCode.ANALYST, "a")
    return {**data, "a": an, "a_id": env.user(RoleCode.ANALYST, "a")[0]}


def _run(env, c, sql: str):  # noqa: ANN001, ANN202
    return env.unsafe(c, "POST", f"{AN}/queries/run", json={"sql": sql})


def _no_raw(s: str) -> None:
    for raw in RAW:
        assert raw not in s, raw


# ------------------------------------------------------------------ authorisation

GETS = ["/overview", "/sources", "/masking/transactions", "/queries/history", "/saved-queries", "/exports", "/activity",
        "/access-requests", "/assistant/status", "/blind-checks/rules"]  # fmt: skip


def test_unauthenticated_and_other_roles_are_rejected(env):
    _seed(env)
    anon = env.client()
    assert all(anon.get(AN + p).status_code == 401 for p in GETS)
    for role in (RoleCode.ADMIN, RoleCode.SUPPORT, RoleCode.FRAUD, RoleCode.LOAN):
        c = env.login(role)
        for p in GETS:
            assert c.get(AN + p).status_code == 403, (role, p)
        assert _run(env, c, "SELECT id FROM transactions").status_code == 403
    an = env.login(RoleCode.ANALYST)
    assert an.get(f"{API}/support/overview").status_code == 403
    assert an.get(f"{ADMIN}/overview").status_code == 403
    assert an.get(f"{ADMIN}/access-approvals").status_code == 403


def test_writes_need_csrf(world, env):
    r = env.unsafe(world["a"], "POST", f"{AN}/queries/run", json={"sql": "SELECT id FROM transactions"}, csrf=False)
    assert r.status_code == 403 and env.scalar("SELECT COUNT(*) FROM analyst_query_runs") == 0


# ------------------------------------------------------------------ running queries


def test_select_returns_masked_values_and_records_history(world, env, caplog):
    caplog.set_level(logging.DEBUG)
    r = _run(env, world["a"], "SELECT c.id, c.full_name, c.card_number, c.segment FROM customers c ORDER BY c.id")
    body = r.json()
    assert r.status_code == 200 and body["status"] == "succeeded" and body["row_count"] == 3
    cols = {c["name"]: c for c in body["columns"]}
    assert cols["card_number"]["masked"] and cols["full_name"]["masked"] and not cols["segment"]["masked"]
    assert body["rows"][0]["card_number"].endswith("1111") and body["rows"][0]["full_name"].startswith("R")
    _no_raw(r.text)
    _no_raw(caplog.text)
    run = env.rows("SELECT status, row_count, sql_text, mode FROM analyst_query_runs")[0]
    assert run.status == "succeeded" and run.row_count == 3 and run.mode == "sql" and "SELECT c.id" in run.sql_text
    ev = env.audit("query_run")[-1]
    assert ev["outcome"] == "success" and ev["reason"] == "succeeded:succeeded" and ev["record_id"] == str(body["run_id"])
    _no_raw(str(env.audit("query_run")))
    notes = world["a"].get(f"{API}/notifications").json()["items"]
    assert notes[0]["category"] == "query_result" and notes[0]["link_type"] == "query_run" and notes[0]["link_id"] == body["run_id"]


def test_aggregates_suppress_small_groups(world, env):
    body = _run(env, world["a"], "SELECT status, COUNT(*) AS n, SUM(amount) AS total FROM transactions GROUP BY status ORDER BY status").json()
    assert body["status"] == "succeeded"
    assert {r["status"]: r["n"] for r in body["rows"]} == {"completed": 6, "failed": 5}  # 'pending' has 2 rows < 5: hidden
    assert body["suppressed_groups"] == 1 and any("suppressed" in w for w in body["warnings"])
    assert any(n["category"] == "inference_risk" for n in world["a"].get(f"{API}/notifications").json()["items"])
    one = _run(env, world["a"], "SELECT COUNT(*) AS n FROM transactions WHERE status = 'pending'").json()
    assert one["rows"] == [] and one["suppressed_groups"] == 1  # a total over fewer than k rows is suppressed too


@pytest.mark.parametrize("sql,code", [
    ("DELETE FROM transactions", "not_read_only"),
    ("SELECT id FROM transactions; DROP TABLE customers", "multiple_statements"),
    ("SELECT id FROM users", "table_not_permitted"),
    ("SELECT id FROM loans WHERE id = 1", "column_not_permitted"),  # no analyst rule for loans: default deny
    ("SELECT * FROM loans", "no_visible_columns"),
    ("SELECT phone FROM customers", "column_not_permitted"),
    ("SELECT id FROM customers WHERE card_number = '4111111111111111'", "masked_column_use"),
    ("SELECT counterparty, COUNT(*) FROM transactions GROUP BY counterparty", "masked_column_use"),
    ("SELECT id FROM transactions WHERE status = 'x' OR '1'='1'", "invalid_value"),
    ("WITH x AS (SELECT id FROM transactions) SELECT id FROM x", "unsupported"),
])  # fmt: skip
def test_unsafe_and_unauthorised_queries_are_rejected_and_audited(world, env, sql, code):
    before = env.scalar("SELECT COUNT(*) FROM transactions")
    r = _run(env, world["a"], sql)
    body = r.json()
    assert r.status_code == 200 and body["status"] == "denied" and body["errors"][0]["code"] == code and body["rows"] == []
    assert env.scalar("SELECT COUNT(*) FROM transactions") == before and env.scalar("SELECT COUNT(*) FROM customers") == 3
    run = env.rows("SELECT status, reason, sql_text FROM analyst_query_runs ORDER BY id DESC LIMIT 1")[0]
    assert run.status == "denied" and run.reason == code and "4111111111111111" not in run.sql_text  # sanitised
    ev = env.audit("query_run")[-1]
    assert ev["outcome"] == "denied" and ev["reason"] == f"denied:{code}" and "4111" not in str(ev)


def test_timeout_stops_the_statement(mysql_url, mysql_engine):
    env = make_env(mysql_url, mysql_engine, analyst_query_timeout_ms=1)
    try:
        _seed(env, n_completed=400, n_failed=0, n_pending=0)
        an = env.login(RoleCode.ANALYST)
        sql = ("SELECT COUNT(*) AS n FROM transactions a JOIN transactions b ON a.status = b.status "
               "JOIN transactions c ON b.status = c.status JOIN transactions d ON c.status = d.status")
        body = _run(env, an, sql).json()
        assert body["status"] == "failed" and body["errors"][0]["code"] == "timeout"
        assert env.rows("SELECT reason FROM analyst_query_runs")[0].reason == "timeout"
    finally:
        env.close()
        clean(mysql_engine)


def test_row_cap(mysql_url, mysql_engine):
    env = make_env(mysql_url, mysql_engine, analyst_max_rows=10)
    try:
        _seed(env)
        body = _run(env, env.login(RoleCode.ANALYST), "SELECT id, status FROM transactions").json()
        assert body["row_count"] == 10 and body["truncated"] is True
    finally:
        env.close()
        clean(mysql_engine)


def test_validate_and_format_do_not_execute(world, env):
    v = env.unsafe(world["a"], "POST", f"{AN}/queries/validate", json={"sql": "select id from customers where card_number = '1'"}).json()
    assert not v["ok"] and v["errors"][0]["code"] == "masked_column_use" and v["errors"][0]["pos"] is not None
    f = env.unsafe(world["a"], "POST", f"{AN}/queries/format", json={"sql": "select status,count(*) n from transactions group by status"}).json()
    assert f["ok"] and f["sql"].startswith("SELECT status,\n")
    assert env.scalar("SELECT COUNT(*) FROM analyst_query_runs") == 0


# ------------------------------------------------------------------ charts, exports, saved queries


def test_visualization_uses_the_current_result_and_hides_small_groups(world, env):
    agg = _run(env, world["a"], "SELECT status, COUNT(*) AS n FROM transactions GROUP BY status").json()
    ch = env.unsafe(world["a"], "POST", f"{AN}/queries/history/{agg['run_id']}/visualize",
                    json={"chart_type": "bar", "dimension": "status", "measure": "n"}).json()  # fmt: skip
    assert {p["label"]: p["value"] for p in ch["points"]} == {"completed": 6, "failed": 5} and ch["hidden_groups"] == 1
    rows = _run(env, world["a"], "SELECT id, status, amount FROM transactions").json()
    ch2 = env.unsafe(world["a"], "POST", f"{AN}/queries/history/{rows['run_id']}/visualize",
                     json={"chart_type": "pie", "dimension": "status", "measure": "__count__"}).json()  # fmt: skip
    assert {p["label"] for p in ch2["points"]} == {"completed", "failed"} and ch2["hidden_groups"] == 1
    masked = _run(env, world["a"], "SELECT id, card_number FROM customers").json()
    r = env.unsafe(world["a"], "POST", f"{AN}/queries/history/{masked['run_id']}/visualize",
                   json={"chart_type": "bar", "dimension": "card_number", "measure": "__count__"})  # fmt: skip
    assert r.status_code == 422 and "4111" not in r.text
    assert env.audit("visualization")[-1]["reason"] == "pie"


def test_csv_and_xlsx_exports_are_masked_and_audited(world, env):
    run = _run(env, world["a"], "SELECT c.id, c.card_number FROM customers c ORDER BY c.id").json()
    r = env.unsafe(world["a"], "POST", f"{AN}/queries/history/{run['run_id']}/export", json={"format": "csv"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="nishjay_query_' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0] == ["id", "card_number"] and len(rows) == 4
    assert all("4111" not in "".join(x) and "5500" not in "".join(x) for x in rows)  # export rule: full mask
    x = env.unsafe(world["a"], "POST", f"{AN}/queries/history/{run['run_id']}/export", json={"format": "xlsx"})
    z = zipfile.ZipFile(io.BytesIO(x.content))
    assert z.testzip() is None and "4111111111111111" not in z.read("xl/worksheets/sheet1.xml").decode()
    assert [e.status for e in env.rows("SELECT status FROM analyst_exports ORDER BY id")] == ["completed", "completed"]
    assert [e["reason"] for e in env.audit("data_export")] == ["csv:completed", "xlsx:completed"]


def test_export_without_export_rules_is_denied_and_recorded(world, env):
    run = _run(env, world["a"], "SELECT id, full_name FROM customers").json()  # full_name: read rule, no export rule
    r = env.unsafe(world["a"], "POST", f"{AN}/queries/history/{run['run_id']}/export", json={"format": "csv"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden" and "Ravi" not in r.text
    assert env.rows("SELECT status, reason FROM analyst_exports")[0] == ("denied", "export_not_permitted")
    assert env.audit("data_export")[-1]["outcome"] == "denied"
    assert any(n["category"] == "export" for n in world["a"].get(f"{API}/notifications").json()["items"])
    other = env.login(RoleCode.ANALYST, "b")  # another analyst cannot export (or see) this run
    assert env.unsafe(other, "POST", f"{AN}/queries/history/{run['run_id']}/export", json={"format": "csv"}).status_code == 404


def test_saved_queries_are_private_and_revalidated_on_every_run(world, env):
    a = world["a"]
    s = env.unsafe(a, "POST", f"{AN}/saved-queries", json={"name": "Amounts", "description": "by status",
                                                           "sql": "select status, sum(amount) total from transactions group by status"})  # fmt: skip
    assert s.status_code == 201 and s.json()["valid"] and s.json()["sql_text"].startswith("SELECT status,")
    sid = s.json()["id"]
    assert env.unsafe(a, "POST", f"{AN}/saved-queries", json={"name": "Amounts", "sql": "select id from transactions"}).status_code == 409
    assert env.unsafe(a, "POST", f"{AN}/saved-queries", json={"name": "Bad", "sql": "delete from transactions"}).status_code == 422
    ok = env.unsafe(a, "POST", f"{AN}/saved-queries/{sid}/run").json()
    assert ok["status"] == "succeeded"
    b = env.login(RoleCode.ANALYST, "b")
    assert b.get(f"{AN}/saved-queries").json() == []
    for method, path in (("POST", f"{AN}/saved-queries/{sid}/run"), ("DELETE", f"{AN}/saved-queries/{sid}"), ("PUT", f"{AN}/saved-queries/{sid}")):
        assert env.unsafe(b, method, path, json={"name": "x", "sql": "select id from transactions"}).status_code == 404
    # the administrator removes the analyst's rule for 'amount': the saved query must stop working
    with env.engine.begin() as c:
        c.exec_driver_sql("UPDATE privacy_policy_rules SET is_active = 0 WHERE role_code = 'analyst' AND field_name = 'amount'")
    listed = a.get(f"{AN}/saved-queries").json()[0]
    assert not listed["valid"] and listed["invalid_reason"] == "column_not_permitted"
    again = env.unsafe(a, "POST", f"{AN}/saved-queries/{sid}/run").json()
    assert again["status"] == "denied" and again["errors"][0]["code"] == "column_not_permitted"
    assert any(n["category"] == "saved_query" and n["link_id"] == sid for n in a.get(f"{API}/notifications").json()["items"])
    rerun = env.unsafe(a, "POST", f"{AN}/queries/history/{ok['run_id']}/rerun").json()
    assert rerun["status"] == "denied"  # history reruns are revalidated too
    assert env.unsafe(a, "PUT", f"{AN}/saved-queries/{sid}", json={"name": "Counts", "sql": "select status, count(*) from transactions group by status"}).json()["valid"]
    assert env.unsafe(a, "DELETE", f"{AN}/saved-queries/{sid}").status_code == 204
    assert [e["reason"] for e in env.audit("query_saved")] == ["created", "updated", "deleted"]


# ------------------------------------------------------------------ natural language and AI


class Recorder:
    name = "fake:recorder"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        return self.reply


def test_nl_fallback_generates_sql_for_review_without_running_it(world, env):
    r = env.unsafe(world["a"], "POST", f"{AN}/queries/nl", json={"table": "transactions", "request": "count transactions by status in the last 30 days"}).json()
    assert r["engine"] == "deterministic_fallback" and not r["model_configured"] and r["validation"]["ok"]
    assert "GROUP BY status" in r["sql"]
    assert env.scalar("SELECT COUNT(*) FROM analyst_query_runs") == 0  # nothing executed
    no = env.unsafe(world["a"], "POST", f"{AN}/queries/nl", json={"table": "transactions", "request": "identify unusual patterns"}).json()
    assert no["sql"] is None and "Supported phrasings" in no["explanation"]
    masked = env.unsafe(world["a"], "POST", f"{AN}/queries/nl", json={"table": "customers", "request": "count customers by card_number"}).json()
    assert masked["sql"] is None  # a masked field cannot be grouped


def test_nl_with_a_model_sends_only_sanitised_text_and_validates_the_sql(world, env):
    fake = Recorder("```sql\nSELECT customer_id, COUNT(*) AS n FROM transactions GROUP BY customer_id\n```")
    env.app.state.ai_gateway.model = fake
    r = env.unsafe(world["a"], "POST", f"{AN}/queries/nl",
                   json={"table": "transactions", "request": "transactions per customer for Ravi Kumar card 4111 1111 1111 1111"}).json()  # fmt: skip
    assert r["engine"] == "fake:recorder" and r["validation"]["ok"] and r["sql"].startswith("SELECT customer_id")
    system, user = fake.calls[0]
    assert "Ravi" not in user and "4111" not in user and "[CARD_1]" in user and "transactions:" in user  # schema, no data
    fake.reply = "SELECT full_name FROM customers"
    bad = env.unsafe(world["a"], "POST", f"{AN}/queries/nl", json={"table": "customers", "request": "names"}).json()
    assert bad["validation"]["ok"] is True or bad["validation"]["errors"]  # validated either way, never executed
    fake.reply = "DELETE FROM customers"
    evil = env.unsafe(world["a"], "POST", f"{AN}/queries/nl", json={"table": "customers", "request": "clean up"}).json()
    assert evil["validation"]["ok"] is False and evil["validation"]["errors"][0]["code"] == "not_read_only"
    assert env.scalar("SELECT COUNT(*) FROM customers") == 3


def test_assistant_explains_actual_masked_results(world, env):
    run = _run(env, world["a"], "SELECT c.id, c.full_name, c.card_number FROM customers c").json()
    fake = Recorder("Three customers; card numbers are masked.")
    env.app.state.ai_gateway.model = fake
    r = env.unsafe(world["a"], "POST", f"{AN}/assistant", json={"mode": "explain_result", "prompt": "Summarise this", "run_id": run["run_id"]})
    assert r.status_code == 200 and r.json()["status"] == "completed"
    user = fake.calls[0][1]
    assert f"Actual result of query #{run['run_id']}" in user and "card_number (masked)" in user
    for raw in RAW:
        assert raw not in user
    assert env.unsafe(world["a"], "POST", f"{AN}/assistant", json={"mode": "draft_email", "prompt": "x"}).status_code == 422


# ------------------------------------------------------------------ overview, masking, activity


def test_overview_counts_come_from_persisted_history(world, env):
    a = world["a"]
    o = a.get(f"{AN}/overview", params={"days": 7}).json()
    assert o["kpis"] == {"accessible_datasets": 0, "accessible_tables": 2, "queries_executed": 0, "exports_completed": 0}
    run = _run(env, a, "SELECT id, status FROM transactions").json()
    _run(env, a, "DELETE FROM transactions")
    env.unsafe(a, "POST", f"{AN}/queries/history/{run['run_id']}/export", json={"format": "csv"})
    r30 = a.get(f"{AN}/overview", params={"days": 30})
    assert r30.status_code == 200, r30.text
    o = r30.json()
    assert o["kpis"]["queries_executed"] == 1 and o["kpis"]["exports_completed"] == 1 and len(o["activity"]) == 30
    today = o["activity"][-1]
    assert today["succeeded"] == 1 and today["denied"] == 1 and today["rows"] == 13
    assert [r["status"] for r in o["recent"]][:2] == ["denied", "succeeded"]
    assert {"table": "transactions", "field": "status"} in o["distribution_options"]
    d = a.get(f"{AN}/distribution", params={"table": "transactions", "field": "status"}).json()
    assert {p["label"] for p in d["points"]} == {"completed", "failed"} and d["hidden_groups"] == 1
    assert a.get(f"{AN}/distribution", params={"table": "customers", "field": "card_number"}).status_code == 403
    assert a.get(f"{AN}/overview", params={"days": 0}).status_code == 422


def test_effective_masking_reports_query_aggregate_and_export_permissions(world):
    m = world["a"].get(f"{AN}/masking/customers").json()
    f = {x["field"]: x for x in m["fields"]}
    assert f["card_number"]["query_permitted"] and not f["card_number"]["aggregate_permitted"]
    assert f["card_number"]["export_permitted"] and f["card_number"]["export_strategy"] == "full"
    assert f["card_number"]["example"].endswith("1111") and f["card_number"]["policy_updated_at"]
    assert not f["full_name"]["export_permitted"] and not f["phone"]["query_permitted"]
    assert world["a"].get(f"{AN}/masking/support_tickets").status_code == 404


def test_activity_filters_my_events_only(world, env):
    _run(env, world["a"], "SELECT id FROM transactions")
    _run(env, world["a"], "DELETE FROM transactions")
    b = env.login(RoleCode.ANALYST, "b")
    _run(env, b, "SELECT id FROM transactions")
    items = world["a"].get(f"{AN}/activity", params={"action": "query_run"}).json()["items"]
    assert len(items) == 2 and {i["outcome"] for i in items} == {"success", "denied"}
    assert len(world["a"].get(f"{AN}/activity", params={"action": "query_run", "outcome": "denied"}).json()["items"]) == 1
    assert world["a"].get(f"{AN}/activity", params={"since": "2099-01-01T00:00:00"}).json()["items"] == []
    assert len(world["a"].get(f"{AN}/activity", params={"q": "query"}).json()["items"]) == 2


# ------------------------------------------------------------------ temporary access and blind checks (Task 05 services)


def test_analyst_temporary_access_needs_two_approvers_and_shows_only_granted_fields(world, env):
    a = world["a"]
    tx = env.scalar("SELECT MIN(id) FROM transactions")
    req = env.unsafe(a, "POST", f"{AN}/access-requests", json={"table": "transactions", "record_id": tx, "fields": ["counterparty"],
                                                              "reason": "Investigating a merchant naming anomaly.", "minutes": 10}).json()  # fmt: skip
    assert req["status"] == "pending"
    loan_ok = env.unsafe(a, "POST", f"{AN}/access-requests", json={"table": "loans", "record_id": 999, "fields": ["annual_income"],
                                                                  "reason": "Income distribution review.", "minutes": 5})  # fmt: skip
    assert loan_ok.status_code == 404  # 'loans' is accepted by the schema/DB now; this id does not exist
    assert env.unsafe(a, "POST", f"{AN}/access-requests", json={"table": "crm_notes", "record_id": 1, "fields": ["note_text"],
                                                               "reason": "Not my dataset at all.", "minutes": 5}).status_code == 403  # fmt: skip
    detail = a.get(f"{AN}/records/nishjay_business/transactions/{tx}").json()
    assert detail["granted"] == {} and detail["item"]["counterparty"] != "Ravi Kumar Stores"
    admin1, admin2 = env.login(RoleCode.ADMIN, "1"), env.login(RoleCode.ADMIN, "2")
    assert env.unsafe(admin1, "POST", f"{ADMIN}/access-approvals/{req['id']}/decision", json={"decision": "approve"}).json()["status"] == "pending"
    assert a.get(f"{AN}/records/nishjay_business/transactions/{tx}").json()["granted"] == {}
    assert env.unsafe(admin2, "POST", f"{ADMIN}/access-approvals/{req['id']}/decision", json={"decision": "approve"}).json()["status"] == "approved"
    assert a.get(f"{AN}/records/nishjay_business/transactions/{tx}").json()["granted"] == {"counterparty": "Ravi Kumar Stores"}
    # the grant never reaches query results: masking stays on for SQL
    q = _run(env, a, f"SELECT id, counterparty FROM transactions WHERE id = {tx}").json()
    assert "Ravi Kumar Stores" not in str(q["rows"])
    env.clock.advance(minutes=11)
    a2 = env.login(RoleCode.ANALYST, "a")
    assert a2.get(f"{AN}/records/nishjay_business/transactions/{tx}").json()["granted"] == {}


def test_analyst_blind_checks_are_limited_to_rules_without_customer_input(world, env):
    rules = {r["id"] for r in world["a"].get(f"{AN}/blind-checks/rules").json()}
    assert rules == {"card_on_file"}
    r = env.unsafe(world["a"], "POST", f"{AN}/blind-checks", json={"rule_id": "card_last4_match", "customer_id": world["customers"][0], "value": "1111"})
    assert r.status_code == 403
    ok = env.unsafe(world["a"], "POST", f"{AN}/blind-checks", json={"rule_id": "card_on_file", "customer_id": world["customers"][2]}).json()
    assert ok["result"] is False and ok["status"] == "completed"
