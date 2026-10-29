"""Real MySQL: Admin overview, activity, health, audit and access-request APIs (Task 04)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import create_engine, insert

from app.models import Customer
from app.models.enums import RoleCode
from tests.conftest import HEAD_REVISION
from tests.mysql.admin_env import ADMIN, API, NON_ADMIN, RAW_CUSTOMER, customers_csv, make_env

ENDPOINTS = ["overview", "activity", "health", "access-requests", "audit-events"]


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()


def activity_setup(env):  # noqa: ANN001, ANN201
    """One imported dataset, one rejected upload, one policy, and support reads: 1 allowed, 1 denied."""
    admin = env.login()
    ds = env.upload(admin, "customers", customers_csv(2)).json()["dataset"]["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds}/import")
    env.upload(admin, "customers", "customer_ref\r\nCUS-1\r\n")  # rejected: missing required columns
    env.unsafe(admin, "POST", f"{ADMIN}/policies", json={"role": "support", "resource": "customers", "field": "email",
                                                         "operation": "read", "effect": "allow", "strategy": "email", "reveal_first": 1})  # fmt: skip
    support = env.login(RoleCode.SUPPORT)
    assert support.get(f"{API}/customers").status_code == 200
    assert support.get(f"{API}/transactions").status_code == 403  # no policy -> denied
    return admin, support


@pytest.mark.parametrize("role", NON_ADMIN)
def test_monitoring_is_admin_only(env, role):
    c = env.login(role)
    for path in ENDPOINTS:
        assert c.get(f"{ADMIN}/{path}").status_code == 403, path


def test_overview_counts_come_from_persisted_records(env):
    admin, _ = activity_setup(env)
    o = admin.get(f"{ADMIN}/overview")
    assert o.status_code == 200, o.text
    body = o.json()
    assert body["datasets"]["total"] == 2 and body["datasets"]["by_status"]["imported"] == 1
    assert body["datasets"]["by_status"]["rejected"] == 1 and body["datasets"]["imported_rows"] == 2
    assert body["uploads"]["all_time"] == {"success": 1, "failure": 1, "denied": 0, "total": 2}
    assert body["imports"]["all_time"]["success"] == 1
    access = body["access_requests"]["all_time"]
    assert (access["success"], access["denied"]) == (1, 1) and access["total"] == 2
    assert access == body["access_requests"]["last_24_hours"]
    assert body["policies"]["active"] == 1 and body["policies"]["active_by_role"]["support"] == 1
    assert body["users"]["active"] == 2 and body["users"]["active_by_role"]["admin"] == 1
    tables = {t["resource"]: t for t in body["business_tables"]}
    assert tables["customers"]["rows"] == 2 and tables["customers"]["fields_with_active_rules"] == 1
    assert tables["customers"]["pii_fields"] == 6 and tables["crm_notes"]["rows"] == 0
    email = next(p for p in body["pii"]["by_category"] if p["category"] == "email")
    assert email["datasets"] == 1 and email["rows_affected"] == 2
    assert "not trained NER" in body["pii"]["detector"]
    assert body["pii"]["datasets_scanned"] == 1
    assert len(body["recent_events"]) == 10 and body["recent_events"][0]["id"] > body["recent_events"][-1]["id"]
    assert body["health"]["status"] == "ok"
    assert {m["metric"] for m in body["unavailable"]} >= {"security_incidents", "emergency_unmask_approvals"}
    assert not [v for v in RAW_CUSTOMER if v in o.text]


def test_overview_on_an_empty_system_reports_zeros_not_inventions(env):
    body = env.login().get(f"{ADMIN}/overview").json()
    assert body["datasets"]["total"] == 0 and body["datasets"]["last_upload_at"] is None
    assert body["access_requests"]["all_time"]["total"] == 0 and body["policies"]["total"] == 0
    assert body["pii"]["by_category"] == [] and all(t["rows"] == 0 for t in body["business_tables"])


def test_activity_is_a_zero_filled_daily_series(env):
    admin, _ = activity_setup(env)
    days = admin.get(f"{ADMIN}/activity", params={"days": 3}).json()["days"]
    assert [d["date"] for d in days] == [(env.clock.t - timedelta(days=n)).date().isoformat() for n in (2, 1, 0)]
    today = days[-1]
    assert (today["access_requests"], today["allowed"], today["denied"], today["failed"]) == (2, 1, 1, 0)
    assert (today["uploads"], today["imports"], today["policy_changes"]) == (2, 1, 1)
    assert days[0]["access_requests"] == 0
    for bad in ({"days": 0}, {"days": 91}, {"days": "x"}, {"from": "2026-01-01"}):
        assert admin.get(f"{ADMIN}/activity", params=bad).status_code == 422


def test_health_checks_database_schema_policy_store_and_audit_log(env):
    h = env.login().get(f"{ADMIN}/health").json()
    assert h["status"] == "ok"
    assert h["checks"]["database"]["status"] == "ok" and h["checks"]["database"]["latency_ms"] is not None
    assert h["checks"]["schema"] == {"status": "ok", "revision": HEAD_REVISION, "expected_revision": HEAD_REVISION}
    assert h["checks"]["policy_store"]["status"] == h["checks"]["audit_log"]["status"] == "ok"


def test_health_reports_a_schema_mismatch(env):
    admin = env.login()
    with env.engine.begin() as c:
        c.exec_driver_sql("UPDATE alembic_version SET version_num = '0004'")
    try:
        h = admin.get(f"{ADMIN}/health").json()
        assert h["status"] == "degraded" and h["checks"]["schema"]["status"] == "mismatch"
    finally:
        with env.engine.begin() as c:
            c.exec_driver_sql(f"UPDATE alembic_version SET version_num = '{HEAD_REVISION}'")


def test_access_requests_are_data_access_events_with_filters(env):
    admin, _ = activity_setup(env)
    everything = admin.get(f"{ADMIN}/access-requests").json()
    assert {e["event_type"] for e in everything} == {"data_access"} and len(everything) == 2
    denied = admin.get(f"{ADMIN}/access-requests", params={"outcome": "denied"}).json()
    assert [(e["resource"], e["actor_role"]) for e in denied] == [("transactions", "support")]
    assert admin.get(f"{ADMIN}/access-requests", params={"resource": "customers", "actor_role": "support"}).json()[0]["outcome"] == "success"
    # The fixed event type cannot be overridden by the client.
    assert admin.get(f"{ADMIN}/access-requests", params={"event_type": "login_failed"}).status_code == 422


def test_audit_events_pagination_filters_and_safe_contents(env):
    admin, _ = activity_setup(env)
    first = admin.get(f"{ADMIN}/audit-events", params={"limit": 3}).json()
    second = admin.get(f"{ADMIN}/audit-events", params={"limit": 3, "before_id": first[-1]["id"]}).json()
    assert len(first) == 3 and second and all(e["id"] < first[-1]["id"] for e in second)
    uploads = admin.get(f"{ADMIN}/audit-events", params={"event_type": "dataset_uploaded", "outcome": "failure"}).json()
    assert len(uploads) == 1 and uploads[0]["reason"] == "validation_failed"
    now = env.clock.t
    window = {"since": (now - timedelta(minutes=1)).isoformat(), "until": (now + timedelta(minutes=1)).isoformat()}
    assert len(admin.get(f"{ADMIN}/audit-events", params=window | {"limit": 200}).json()) == env.scalar("SELECT COUNT(*) FROM audit_events")
    past = {"since": "2020-01-01T00:00:00", "until": "2020-01-02T00:00:00"}
    assert admin.get(f"{ADMIN}/audit-events", params=past).json() == []
    everything = admin.get(f"{ADMIN}/audit-events", params={"limit": 200}).text
    assert not [v for v in RAW_CUSTOMER if v in everything]
    assert "csrf" not in everything.lower() and "token" not in everything.lower()


@pytest.mark.parametrize(
    "params",
    [{"since": "2026-10-02T00:00:00", "until": "2026-10-01T00:00:00"}, {"outcome": "maybe"}, {"limit": 500},
     {"before_id": 0}, {"since": "yesterday"}, {"event_type": "nope"}, {"resource": "x;y"}, {"actor_role": "dba"},
     {"query": "1=1"}],
)  # fmt: skip
def test_invalid_audit_filters_are_rejected(env, params):
    r = env.login().get(f"{ADMIN}/audit-events", params=params)
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"


def test_database_failure_returns_503_without_details(mysql_url, mysql_engine):
    env = make_env(mysql_url, mysql_engine)
    try:
        admin = env.login()
        env.app.state.database.dispose()
        unreachable = create_engine(mysql_url.rsplit("@", 1)[0] + "@127.0.0.1:1/nishjay_test")  # nothing listens on port 1
        env.app.state.monitoring._engine_provider = lambda: unreachable
        r = admin.get(f"{ADMIN}/activity")
        assert r.status_code == 503 and r.json()["code"] == "service_unavailable"
        assert "127.0.0.1" not in r.text and "nishjay" not in r.text
    finally:
        env.close()


def test_overview_counts_business_rows_inserted_outside_the_upload_path(env):
    with env.engine.begin() as c:
        c.execute(insert(Customer.__table__).values(
            customer_ref="CUS-1", full_name="Seeded", phone="1", email="s@x.test", account_number="1",
            balance=0, segment="retail", risk_level="low"))  # fmt: skip
    tables = {t["resource"]: t["rows"] for t in env.login().get(f"{ADMIN}/overview").json()["business_tables"]}
    assert tables["customers"] == 1
