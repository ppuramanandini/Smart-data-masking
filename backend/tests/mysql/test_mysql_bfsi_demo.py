"""Real MySQL: the integrated BFSI demo (Task 07).

Migration 0008, the explicit idempotent seed, the BFSI policy matrix, and the central claim: the SAME stored record
is returned differently to Admin, Customer Support and Data Analyst, by the server, according to their policies and
record scopes. Everything runs in the dedicated *_test database.
"""

from __future__ import annotations

import csv
import io
from collections import Counter

import pytest
from alembic import command
from sqlalchemy import inspect, text

from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.demo import loader, policies
from app.demo.__main__ import main as demo_main
from app.demo.generator import generate
from app.models.enums import RoleCode
from app.services.policy_admin import PolicyAdminService
from tests.conftest import HEAD_REVISION, alembic_config, reset_schema
from tests.mysql.admin_env import ADMIN, API, clean, make_env

AN = f"{API}/analyst"
SUPPORT = f"{API}/support"
DATA = generate()


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()
    clean(mysql_engine)


def _seed(env, admin_email: str) -> dict[str, int]:  # noqa: ANN001
    return loader.apply(env.engine, env.settings, AuditWriter(lambda: env.engine, env.clock), actor_email=admin_email, confirm=True)


def _policies(env, admin_id: int) -> int:  # noqa: ANN001
    return policies.apply(env.engine, PolicyAdminService(lambda: env.engine, AuditWriter(lambda: env.engine, env.clock), env.clock),
                          actor_id=admin_id, confirm=True)  # fmt: skip


@pytest.fixture
def demo(env):
    admin_id, admin_email = env.user(RoleCode.ADMIN)
    support_id, _ = env.user(RoleCode.SUPPORT, "a")
    env.user(RoleCode.SUPPORT, "b")
    env.user(RoleCode.LOAN)
    inserted = _seed(env, admin_email)
    created = _policies(env, admin_id)
    return {"admin_id": admin_id, "admin_email": admin_email, "support_id": support_id, "inserted": inserted, "created": created}


# ------------------------------------------------------------------ migration 0008


def test_migration_0008_tables_checks_and_guarded_downgrade(mysql_url, mysql_engine):
    reset_schema(mysql_url, mysql_engine)
    try:
        with mysql_engine.connect() as c:
            assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == HEAD_REVISION  # 0008 or later (Task 08 added 0009)
        assert {"accounts", "fraud_alerts"} <= set(inspect(mysql_engine).get_table_names())
        with mysql_engine.begin() as c:
            cid = c.execute(text("INSERT INTO customers (customer_ref, full_name, phone, email, account_number, balance, segment, risk_level)"
                                 " VALUES ('CUS-M8', 'T', '+91 9', 't@example.test', '1', 1, 'retail', 'low')")).lastrowid  # fmt: skip
        for bad in (
            f"INSERT INTO fraud_alerts (alert_ref, customer_id, alert_type, risk_score, severity, status, investigation_status, detected_at) VALUES ('F1', {cid}, 'velocity', 101, 'low', 'open', 'not_started', NOW())",
            f"INSERT INTO accounts (account_ref, customer_id, account_number, account_type, balance, branch_code, status, opened_at) VALUES ('A1', {cid}, '1', 'crypto', 1, 'B', 'active', NOW())",
            f"INSERT INTO accounts (account_ref, customer_id, account_number, account_type, balance, branch_code, status, opened_at) VALUES ('A2', {cid}, '1', 'savings', -5, 'B', 'active', NOW())",
        ):
            with pytest.raises(Exception, match="(?i)check"):
                with mysql_engine.begin() as c:
                    c.exec_driver_sql(bad)
        with mysql_engine.begin() as c:
            c.exec_driver_sql(f"INSERT INTO accounts (account_ref, customer_id, account_number, account_type, balance, branch_code, status, opened_at) VALUES ('A3', {cid}, '1', 'savings', 5, 'B', 'active', NOW())")
        with pytest.raises(RuntimeError, match="accounts contains rows"):
            command.downgrade(alembic_config(mysql_url), "0007")
        # Task 08: downgrading from head first removes the (empty) 0009 tables, then 0008 refuses: back to head.
        command.upgrade(alembic_config(mysql_url), "head")
        command.check(alembic_config(mysql_url))
        command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0007")
        assert not {"accounts", "fraud_alerts"} & set(inspect(mysql_engine).get_table_names())
        with mysql_engine.connect() as c:
            assert c.execute(text("SELECT COUNT(*) FROM customers")).scalar_one() == 1  # other data kept
        command.upgrade(alembic_config(mysql_url), "head")
    finally:
        reset_schema(mysql_url, mysql_engine)


# ------------------------------------------------------------------ seeding


def test_generator_is_deterministic_realistic_and_consistent():
    again = generate()
    assert DATA.counts() == again.counts() == {"customers": 100, "accounts": 130, "transactions": 1500, "fraud_alerts": 50,
                                                "loans": 100, "support_tickets": 100, "kyc_documents": 100}  # fmt: skip
    assert DATA.transactions[123] == again.transactions[123]
    refs = {c["customer_ref"] for c in DATA.customers}
    txns = {t["txn_ref"]: t for t in DATA.transactions}
    assert all(a["customer_ref"] in refs for a in DATA.accounts + DATA.loans + DATA.support_tickets + DATA.kyc_documents)
    assert all(txns[f["txn_ref"]]["customer_ref"] == f["customer_ref"] for f in DATA.fraud_alerts)  # alert matches its transaction
    statuses = Counter(t["status"] for t in DATA.transactions)
    assert {"completed", "failed", "pending", "reversed"} <= set(statuses) and statuses["completed"] > 1000
    assert len({t["amount"] for t in DATA.transactions}) > 1400 and len({f["risk_score"] for f in DATA.fraud_alerts}) > 25
    assert {"low", "medium", "high", "critical"} == {f["severity"] for f in DATA.fraud_alerts}
    assert {"urgent", "high", "medium", "low"} == {t["priority"] for t in DATA.support_tickets}
    assert any(t["amount"] > 250000 for t in DATA.transactions) and sum(t["is_flagged"] for t in DATA.transactions) > 50
    assert all(c["email"].endswith("@example.test") for c in DATA.customers)
    assert all(c["card_number"] is None or c["card_number"].startswith("400000") for c in DATA.customers)


def test_seed_previews_refuses_and_then_inserts_exactly_once(env):
    admin_id, admin_email = env.user(RoleCode.ADMIN)
    support_id, _ = env.user(RoleCode.SUPPORT)
    users_before = env.scalar("SELECT COUNT(*) FROM users")
    p = loader.plan(env.engine)
    assert [t.to_insert for t in p["tables"]] == list(DATA.counts().values()) and p["staff"]["support"] == 1
    assert env.scalar("SELECT COUNT(*) FROM customers") == 0  # the preview wrote nothing
    audit = AuditWriter(lambda: env.engine, env.clock)
    with pytest.raises(loader.DemoRefused, match="--yes"):
        loader.apply(env.engine, env.settings, audit, actor_email=admin_email, confirm=False)
    with pytest.raises(loader.DemoRefused, match="production"):
        loader.apply(env.engine, env.settings.model_copy(update={"app_env": "production"}), audit, actor_email=admin_email, confirm=True)
    with pytest.raises(loader.DemoRefused, match="administrator"):
        loader.apply(env.engine, env.settings, audit, actor_email=env.user(RoleCode.SUPPORT)[1], confirm=True)
    assert env.scalar("SELECT COUNT(*) FROM customers") == 0
    first = _seed(env, admin_email)
    assert first == DATA.counts()
    assert _seed(env, admin_email) == dict.fromkeys(DATA.counts(), 0)  # idempotent
    assert env.scalar("SELECT COUNT(*) FROM users") == users_before  # no user created
    assert env.scalar("SELECT COUNT(*) FROM privacy_policy_rules") == 0  # policies untouched
    # integrity in the database
    assert env.scalar("SELECT COUNT(*) FROM fraud_alerts f JOIN transactions t ON t.id = f.transaction_id WHERE t.customer_id <> f.customer_id") == 0
    assert env.scalar("SELECT COUNT(*) FROM fraud_alerts WHERE transaction_id IS NULL") == 0
    assert env.scalar("SELECT COUNT(DISTINCT assigned_to_user_id) FROM support_tickets WHERE assigned_to_user_id IS NOT NULL") == 1
    assert env.scalar("SELECT COUNT(*) FROM support_tickets WHERE assigned_to_user_id IS NOT NULL AND assigned_to_user_id <> :s", s=support_id) == 0
    events = env.audit("dataset_imported")
    assert len(events) == 7 and {e["actor_user_id"] for e in events} == {admin_id} and events[0]["reason"] == "demo_seed:100"


def test_seed_never_touches_existing_rows(env):
    _, admin_email = env.user(RoleCode.ADMIN)
    with env.engine.begin() as c:
        c.exec_driver_sql("INSERT INTO customers (customer_ref, full_name, phone, email, account_number, balance, segment, risk_level)"
                          " VALUES ('CUS-D0001', 'Pre-existing', '+91 1', 'pre@example.test', '1', 1, 'retail', 'low')")  # fmt: skip
    done = _seed(env, admin_email)
    assert done["customers"] == 99
    assert env.scalar("SELECT full_name FROM customers WHERE customer_ref = 'CUS-D0001'") == "Pre-existing"


def test_cli_previews_and_refuses_without_yes(env, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", env.settings.database_url.get_secret_value())
    monkeypatch.setenv("TEST_DATABASE_URL", "")
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("APP_TABLE_OVERRIDES", "")  # Task 09: a developer's .env may relocate tables for nishjay_dev only
    _, email = env.user(RoleCode.ADMIN)
    assert demo_main(["plan"]) == 0
    out = capsys.readouterr().out
    assert "nishjay_test" in out and "customers" in out and "250 rules" in out  # Task 08: + 63 fraud investigator rules
    assert demo_main(["seed", "--actor-email", email]) == 2 and "Preview only" in capsys.readouterr().out
    assert demo_main(["policies", "--actor-email", "nobody@nishjay.test"]) == 3
    assert env.scalar("SELECT COUNT(*) FROM customers") == 0 and env.scalar("SELECT COUNT(*) FROM privacy_policy_rules") == 0


# ------------------------------------------------------------------ policy matrix


def test_policy_matrix_creates_only_missing_rules_and_is_audited(env):
    admin_id, _ = env.user(RoleCode.ADMIN)
    with env.engine.begin() as c:  # an existing rule with different settings must be kept
        c.exec_driver_sql("INSERT INTO privacy_policy_rules (role_code, resource, field_name, operation, effect, strategy)"
                          " VALUES ('support', 'customers', 'full_name', 'read', 'allow', 'redact')")  # fmt: skip
    p = policies.plan(env.engine)
    assert p["total"] == 250 and len(p["create"]) == 249 and len(p["kept_different"]) == 1  # Task 08: + 63 fraud rules
    assert _policies(env, admin_id) == 249 and _policies(env, admin_id) == 0
    assert env.scalar("SELECT strategy FROM privacy_policy_rules WHERE role_code='support' AND field_name='full_name' AND resource='customers'") == "redact"
    events = env.audit("policy_changed")
    assert len(events) == 249 and {e["actor_user_id"] for e in events} == {admin_id}
    assert all(e["reason"].startswith("created:") for e in events)  # created:<role>:<field>


# ------------------------------------------------------------------ the same record, three roles


def _customer(env, ref: str):  # noqa: ANN001, ANN202
    return env.rows("SELECT id, full_name, phone, email, card_number, balance FROM customers WHERE customer_ref = :r", r=ref)[0]


def test_same_customer_three_representations(env, demo):
    target = _customer(env, "CUS-D0007")
    raw_card, raw_phone, raw_email = target.card_number or "", target.phone, target.email
    admin = env.login(RoleCode.ADMIN)
    support = env.login(RoleCode.SUPPORT, "a")
    analyst = env.login(RoleCode.ANALYST)
    # the administrator assigns the customer to agent a (the only way support may see it)
    r = env.unsafe(admin, "POST", f"{ADMIN}/support-tasks", json={"assignee_user_id": demo["support_id"], "customer_id": target.id,
                                                                 "task_type": "call", "title": "Card dispute follow-up", "due_at": "2026-10-30T12:00:00"})  # fmt: skip
    assert r.status_code == 201

    a = admin.get(f"{API}/customers/{target.id}").json()["item"]
    s = support.get(f"{SUPPORT}/records/nishjay_business/customers/{target.id}").json()["item"]
    q = env.unsafe(analyst, "POST", f"{AN}/queries/run", json={"sql": f"SELECT id, customer_ref, full_name, card_number, balance, segment FROM customers WHERE id = {target.id}"}).json()
    n = q["rows"][0]

    assert a["full_name"] == target.full_name and a["balance"] is not None  # admin: oversight view
    assert s["full_name"] == target.full_name and "balance" not in s  # support: name yes, balance restricted
    assert n["full_name"] != target.full_name and n["balance"] == str(target.balance)  # analyst: name masked, balance for analysis
    assert a["customer_ref"] == "CUS-D0007" and s["customer_ref"] != "CUS-D0007" and n["customer_ref"] != "CUS-D0007"  # partial for both
    assert a["phone"].endswith(raw_phone[-4:]) and raw_phone not in str(a) and raw_email not in str(a)
    assert s["phone"].endswith(raw_phone[-4:]) and "phone" not in n
    for view in (a, s, n):
        if raw_card:
            assert raw_card not in str(view)
    # analyst: contact fields are not permitted at all, and are refused (and audited) when asked for
    denied = env.unsafe(analyst, "POST", f"{AN}/queries/run", json={"sql": "SELECT phone FROM customers"}).json()
    assert denied["status"] == "denied" and denied["errors"][0]["code"] == "column_not_permitted"
    # support: a customer not assigned to the agent (no task, no ticket for agent a) is outside the record scope
    other = env.rows(
        "SELECT id FROM customers c WHERE NOT EXISTS (SELECT 1 FROM support_tickets t WHERE t.customer_id = c.id AND t.assigned_to_user_id = :s)"
        " AND NOT EXISTS (SELECT 1 FROM support_tasks k WHERE k.customer_id = c.id AND k.assigned_to_user_id = :s) ORDER BY id LIMIT 1",
        s=demo["support_id"],
    )[0]
    assert support.get(f"{SUPPORT}/records/nishjay_business/customers/{other.id}").status_code == 404
    assert support.get(f"{API}/customers/{other.id}").status_code == 404
    # every read was audited with the right actor role
    roles = {e["actor_role"] for e in env.audit("data_access") if e["record_id"] == str(target.id)}
    assert {"admin", "support"} <= roles
    assert env.audit("query_run")[-1]["actor_role"] == "analyst"


def test_analyst_on_seeded_transactions_charts_exports_and_policy_changes(env, demo):
    analyst = env.login(RoleCode.ANALYST)
    run = env.unsafe(analyst, "POST", f"{AN}/queries/run", json={"sql": "SELECT status, COUNT(*) AS n, SUM(amount) AS total FROM transactions GROUP BY status"}).json()
    by = {r["status"]: r["n"] for r in run["rows"]}
    expected = Counter(t["status"] for t in DATA.transactions)
    assert run["status"] == "succeeded" and by == dict(expected)
    chart = env.unsafe(analyst, "POST", f"{AN}/queries/history/{run['run_id']}/visualize", json={"chart_type": "bar", "dimension": "status", "measure": "n"}).json()
    assert {p["label"] for p in chart["points"]} == set(expected)
    ok = env.unsafe(analyst, "POST", f"{AN}/queries/history/{run['run_id']}/export", json={"format": "csv"})
    assert ok.status_code == 200 and len(list(csv.reader(io.StringIO(ok.content.decode("utf-8-sig"))))) == len(expected) + 1
    masked = env.unsafe(analyst, "POST", f"{AN}/queries/run", json={"sql": "SELECT txn_ref, counterparty, amount FROM transactions LIMIT 20"}).json()
    assert masked["status"] == "succeeded"
    assert {r["counterparty"] for r in masked["rows"]} == {"••••••"}
    denied = env.unsafe(analyst, "POST", f"{AN}/queries/history/{masked['run_id']}/export", json={"format": "csv"})
    assert denied.status_code == 403 and env.audit("data_export")[-1]["outcome"] == "denied"
    fraud = env.unsafe(analyst, "POST", f"{AN}/queries/run", json={"sql": "SELECT severity, COUNT(*) AS n, AVG(risk_score) AS avg_risk FROM fraud_alerts GROUP BY severity"}).json()
    expected_sev = Counter(f["severity"] for f in DATA.fraud_alerts)
    assert fraud["status"] == "succeeded" and {r["severity"]: r["n"] for r in fraud["rows"]} == {k: v for k, v in expected_sev.items() if v >= 5}
    assert fraud["suppressed_groups"] == sum(1 for v in expected_sev.values() if v < 5)  # small severity groups hidden
    # the administrator changes a policy through the Admin API: the next request sees it (no restart)
    saved = env.unsafe(analyst, "POST", f"{AN}/saved-queries", json={"name": "Balances", "sql": "SELECT segment, AVG(balance) AS avg_balance FROM customers GROUP BY segment"}).json()
    assert env.unsafe(analyst, "POST", f"{AN}/saved-queries/{saved['id']}/run").json()["status"] == "succeeded"
    admin = env.login(RoleCode.ADMIN)
    rule = admin.get(f"{ADMIN}/policies", params={"role": "analyst", "resource": "customers", "field": "balance", "operation": "read"}).json()["items"][0]
    assert env.unsafe(admin, "POST", f"{ADMIN}/policies/{rule['id']}/deactivate").status_code == 200  # as Policy Studio does
    again = env.unsafe(analyst, "POST", f"{AN}/saved-queries/{saved['id']}/run").json()
    assert again["status"] == "denied" and again["errors"][0]["code"] == "column_not_permitted"


def test_support_summarize_uses_only_the_agents_own_masked_task(env, demo):
    class Recorder:
        name = "fake:recorder"
        calls: list[str] = []

        def complete(self, system: str, user: str) -> str:
            self.calls.append(user)
            return "- Card dispute reviewed\n- Next: call back"

    env.app.state.ai_gateway.model = Recorder()
    admin = env.login(RoleCode.ADMIN)
    target = _customer(env, "CUS-D0011")
    tid = env.unsafe(admin, "POST", f"{ADMIN}/support-tasks", json={"assignee_user_id": demo["support_id"], "customer_id": target.id,
                                                                   "task_type": "case", "title": "Dispute", "due_at": "2026-10-30T12:00:00"}).json()["id"]  # fmt: skip
    a = env.login(RoleCode.SUPPORT, "a")
    env.unsafe(a, "POST", f"{SUPPORT}/tasks/{tid}/notes", json={"text": f"Customer read card {target.card_number or '4000001234567899'} on the call; callback {target.phone}."})
    r = env.unsafe(a, "POST", f"{SUPPORT}/assistant", json={"mode": "summarize", "prompt": "Summarise this case", "task_id": tid})
    assert r.status_code == 200 and r.json()["status"] == "completed"
    sent = Recorder.calls[-1]
    assert f"Support task T-{tid}" in sent and "[PHONE" in sent and target.phone not in sent
    if target.card_number:
        assert target.card_number not in sent
    b = env.login(RoleCode.SUPPORT, "b")
    assert env.unsafe(b, "POST", f"{SUPPORT}/assistant", json={"mode": "summarize", "prompt": "x", "task_id": tid}).status_code == 404
    assert env.unsafe(a, "POST", f"{SUPPORT}/assistant", json={"mode": "summarize", "prompt": "x"}).status_code == 422
    assert env.audit("ai_request")[-1]["reason"] == "summarize:completed"
