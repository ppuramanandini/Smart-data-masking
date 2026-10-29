"""Real MySQL: migration 0003, persisted policy rules, and the privacy engine inside the real app (Task 02).

The probe route below exists ONLY in this test module, to drive the engine through a real login, session
cookie and request (the Task 03 endpoints are tested in test_mysql_protected_data.py). Rules inserted here are test
fixtures; migration 0003 seeds none.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from alembic import command
from fastapi import APIRouter, Depends, Request
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, inspect, make_url, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.api.deps import get_privacy
from app.auth.audit import AuditWriter
from app.auth.dependencies import require_permission
from app.auth.permissions import Permission
from app.cli import create_user
from app.main import create_app
from app.models import Customer, PrivacyPolicyRule
from app.models.enums import PrivacyOperation, RoleCode
from app.privacy import AccessRequest, PrivacyEngine, Principal, Reason, SqlPolicyRepository
from app.privacy.strategies import FULL_MASK, MASK, REDACTED
from tests.conftest import HEAD_REVISION, FakeClock, alembic_config, reset_schema, test_settings

PW = "correct horse battery staple"
VITE = "http://localhost:5173"
CUSTOMER = {
    "customer_ref": "CUS-7001", "full_name": "Meera Iyer", "phone": "+91 99887 76655", "email": "meera.iyer@example.org",
    "account_number": "998877665544", "card_number": "5500005555555559", "balance": Decimal("88250.40"),
    "segment": "premium", "risk_level": "medium",
}  # fmt: skip
RAW = ["Meera", "Iyer", "99887", "76655", "meera.iyer", "998877665544", "5500005555555559", "88250.40"]


def rule(role, field, strategy=None, first=None, last=None, *, effect="allow", operation="read", active=True):  # noqa: ANN001, ANN201
    return {"role_code": role, "resource": "customers", "field_name": field, "operation": operation, "effect": effect,
            "strategy": strategy, "reveal_first": first, "reveal_last": last, "is_active": active}  # fmt: skip


SUPPORT_RULES = [
    rule("support", "id", "none"), rule("support", "customer_ref", "none"), rule("support", "full_name", "name", 1),
    rule("support", "phone", "phone", None, 4), rule("support", "email", "email", 1),
    rule("support", "account_number", "account", None, 4), rule("support", "card_number", "redact"),
    rule("support", "balance", effect="deny"),
]  # fmt: skip


def _clean(engine) -> None:  # noqa: ANN001
    with engine.begin() as c:
        for t in ("privacy_policy_rules", "audit_events", "login_attempts", "auth_sessions", "customers", "users"):
            c.exec_driver_sql(f"DELETE FROM {t}")


@pytest.fixture
def db(mysql_url, mysql_engine):
    _clean(mysql_engine)
    yield mysql_engine
    _clean(mysql_engine)


def add_rules(engine, rules) -> None:  # noqa: ANN001
    with engine.begin() as c:
        c.execute(insert(PrivacyPolicyRule.__table__), list(rules))


def add_customer(engine, **over) -> int:  # noqa: ANN001, ANN003
    with engine.begin() as c:
        return c.execute(insert(Customer.__table__).values(**(CUSTOMER | over))).inserted_primary_key[0]


def customer_row(engine, cid: int) -> dict:  # noqa: ANN001
    with engine.connect() as c:
        return dict(c.execute(select(Customer.__table__).where(Customer.id == cid)).one()._mapping)


def audit_rows(engine, event_type: str = "data_access") -> list[dict]:  # noqa: ANN001
    with engine.connect() as c:
        return [dict(r) for r in c.execute(text("SELECT * FROM audit_events WHERE event_type=:t ORDER BY id"), {"t": event_type}).mappings()]


def staff(engine, role: RoleCode) -> Principal:  # noqa: ANN001
    """A real user row: audit_events.actor_user_id is a foreign key to users."""
    with engine.connect() as c:
        n = c.execute(text("SELECT COUNT(*) FROM users")).scalar_one()
    uid = create_user(engine, test_settings(), email=f"{role.value}.p{n}@nishjay.test", name="Privacy Test",
                      role=role, password=PW, clock=FakeClock())  # fmt: skip
    return Principal(uid, role.value)


def engine_for(mysql_engine) -> PrivacyEngine:  # noqa: ANN001
    return PrivacyEngine(SqlPolicyRepository(lambda: mysql_engine), AuditWriter(lambda: mysql_engine, FakeClock()))


# ======================================================================== migration 0003


def test_head_has_empty_policy_table_and_new_audit_columns(db):
    assert "privacy_policy_rules" in inspect(db).get_table_names()
    with db.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == HEAD_REVISION
        assert c.execute(text("SELECT COUNT(*) FROM privacy_policy_rules")).scalar_one() == 0  # nothing seeded
    cols = {c["name"]: c for c in inspect(db).get_columns("audit_events")}
    assert {"resource", "operation", "record_id"} <= set(cols)
    assert all(cols[n]["nullable"] for n in ("resource", "operation", "record_id"))
    uniques = inspect(db).get_unique_constraints("privacy_policy_rules")
    assert [u["column_names"] for u in uniques] == [["role_code", "resource", "field_name", "operation"]]


def test_upgrade_from_0002_keeps_existing_rows(mysql_url, db):
    command.downgrade(alembic_config(mysql_url), "0002")
    try:
        with db.begin() as c:
            c.execute(text("INSERT INTO audit_events (occurred_at, event_type, outcome, reason) VALUES ('2026-10-29 09:00:00', 'logout', 'success', 'kept')"))
        cid = add_customer(db)
        command.upgrade(alembic_config(mysql_url), "0003")
        with db.connect() as c:
            row = c.execute(text("SELECT event_type, reason, resource, operation, record_id FROM audit_events")).one()
        assert tuple(row) == ("logout", "kept", None, None, None)
        assert customer_row(db, cid)["account_number"] == CUSTOMER["account_number"]
    finally:
        reset_schema(mysql_url, db)


def test_downgrade_of_0003_refuses_when_policy_or_data_access_rows_exist(mysql_url, db):
    try:
        add_rules(db, [rule("support", "phone", "phone", None, 4)])
        with pytest.raises(RuntimeError, match="privacy_policy_rules contains rules"):
            command.downgrade(alembic_config(mysql_url), "0002")
        with db.begin() as c:
            c.exec_driver_sql("DELETE FROM privacy_policy_rules")
            c.execute(text("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES ('2026-10-29 09:00:00', 'data_access', 'denied')"))
            c.execute(text("INSERT INTO audit_events (occurred_at, event_type, outcome) VALUES ('2026-10-29 09:00:00', 'logout', 'success')"))
        with pytest.raises(RuntimeError, match="data_access events"):
            command.downgrade(alembic_config(mysql_url), "0002")
        assert "privacy_policy_rules" in inspect(db).get_table_names()  # refusal changed nothing
        command.downgrade(alembic_config(mysql_url, allow_data_loss=True), "0002")
        assert "privacy_policy_rules" not in inspect(db).get_table_names()
        with db.connect() as c:
            assert [r[0] for r in c.execute(text("SELECT event_type FROM audit_events"))] == ["logout"]  # other rows kept
        command.upgrade(alembic_config(mysql_url), "head")
        command.check(alembic_config(mysql_url))
    finally:
        reset_schema(mysql_url, db)


# ======================================================================== database constraints on persisted rules


@pytest.mark.parametrize(
    "sql_values",
    [
        "('superadmin', 'customers', 'phone', 'read', 'allow', 'phone', NULL, 4)",  # unknown role
        "('dba', 'customers', 'phone', 'read', 'allow', 'phone', NULL, 4)",  # retired role
        "('support', 'customers', 'phone', 'delete', 'allow', 'phone', NULL, 4)",  # unknown operation
        "('support', 'customers', 'phone', 'read', 'maybe', 'phone', NULL, 4)",  # unknown effect
        "('support', 'customers', 'phone', 'read', 'allow', 'hash', NULL, 4)",  # unknown strategy
        "('support', 'customers', 'phone', 'read', 'deny', 'phone', NULL, NULL)",  # deny with strategy
        "('support', 'customers', 'phone', 'read', 'deny', NULL, NULL, 4)",  # deny with reveal
        "('support', 'customers', 'phone', 'read', 'allow', NULL, NULL, NULL)",  # allow without strategy
        "('support', 'customers', 'phone', 'read', 'allow', 'phone', NULL, 5)",  # reveal too large
        "('support', 'customers', 'phone', 'read', 'allow', 'partial', -1, 2)",  # negative reveal
    ],
)
def test_mysql_check_constraints_reject_malformed_rules(db, sql_values):
    sql = ("INSERT INTO privacy_policy_rules (role_code, resource, field_name, operation, effect, strategy, "
           f"reveal_first, reveal_last) VALUES {sql_values}")  # fmt: skip
    with pytest.raises(DBAPIError) as exc:
        with db.begin() as c:
            c.exec_driver_sql(sql)
    # 3819 = ER_CHECK_CONSTRAINT_VIOLATED; 1406 = data too long (e.g. "superadmin" exceeds the role_code column)
    assert exc.value.orig.args[0] in (3819, 1406)


def test_duplicate_rule_for_the_same_key_is_rejected(db):
    add_rules(db, [rule("support", "phone", "phone", None, 4)])
    with pytest.raises(IntegrityError):
        add_rules(db, [rule("support", "phone", "none")])


# ======================================================================== repository


def test_repository_loads_only_active_rules_for_the_key(db):
    add_rules(db, [*SUPPORT_RULES, rule("support", "segment", "none", active=False),
                   rule("admin", "phone", "phone", None, 2), rule("support", "email", "email", operation="export")])  # fmt: skip
    rows = SqlPolicyRepository(lambda: db).load(RoleCode.SUPPORT, "customers", PrivacyOperation.READ)
    assert sorted(r["field"] for r in rows) == sorted(r["field_name"] for r in SUPPORT_RULES)
    assert {r["role"] for r in rows} == {RoleCode.SUPPORT}


def test_engine_with_no_persisted_rules_denies_every_role(db):
    cid = add_customer(db)
    engine = engine_for(db)
    for role in RoleCode:
        res = engine.protect(staff(db, role), AccessRequest(resource="customers", operation="read"),
                             customer_row(db, cid), record_id=cid)  # fmt: skip
        assert res.records == [] and res.reason is Reason.NO_POLICY
    assert [r["outcome"] for r in audit_rows(db)] == ["denied"] * len(RoleCode)


def test_persisted_rules_are_enforced_with_masking(db):
    add_rules(db, SUPPORT_RULES)
    cid = add_customer(db)
    res = engine_for(db).protect(staff(db, RoleCode.SUPPORT), AccessRequest(resource="customers", operation="read"),
                                 customer_row(db, cid), record_id=cid)  # fmt: skip
    assert res.records == [{
        "id": cid, "customer_ref": "CUS-7001", "full_name": "M" + MASK + " I" + MASK, "phone": FULL_MASK + "6655",
        "email": "m" + MASK + "@example.org", "account_number": MASK + "5544", "card_number": REDACTED,
    }]  # fmt: skip
    assert res.reason is Reason.PARTIALLY_DENIED  # balance denied; segment / risk_level have no rule


def test_persisted_rule_that_fails_validation_denies_the_request(db):
    # Passes the database CHECKs but not application validation: EMAIL strategy on a phone field.
    add_rules(db, [*SUPPORT_RULES[:-1], rule("support", "balance", "email")])
    cid = add_customer(db)
    res = engine_for(db).protect(staff(db, RoleCode.SUPPORT), AccessRequest(resource="customers", operation="read"),
                                 customer_row(db, cid), record_id=cid)  # fmt: skip
    assert res.records == [] and res.reason is Reason.INVALID_POLICY
    assert audit_rows(db)[-1]["outcome"] == "failure"


def test_unsafe_persisted_export_rule_denies(db):
    add_rules(db, [rule("support", "email", "none", operation="export"), rule("support", "customer_ref", "none", operation="export")])
    cid = add_customer(db)
    res = engine_for(db).protect(staff(db, RoleCode.SUPPORT), AccessRequest(resource="customers", operation="export"),
                                 customer_row(db, cid))  # fmt: skip
    assert res.records == [] and res.reason is Reason.INVALID_POLICY


def test_repository_failure_fails_closed_and_is_audited(db, mysql_url):
    cid = add_customer(db)
    record = customer_row(db, cid)
    # Same credentials, unreachable port: every policy lookup raises OperationalError.
    broken = create_engine(make_url(mysql_url).set(host="127.0.0.1", port=1), hide_parameters=True, connect_args={"connect_timeout": 2})
    engine = PrivacyEngine(SqlPolicyRepository(lambda: broken), AuditWriter(lambda: db, FakeClock()))
    try:
        res = engine.protect(staff(db, RoleCode.SUPPORT), AccessRequest(resource="customers", operation="read"), record, record_id=cid)
    finally:
        broken.dispose()
    assert res.records == [] and res.reason is Reason.POLICY_UNAVAILABLE and not res.decision.allowed
    row = audit_rows(db)[-1]
    assert (row["outcome"], row["reason"], row["record_id"]) == ("failure", "policy_unavailable", str(cid))


def test_audit_is_written_in_its_own_transaction(db):
    add_rules(db, SUPPORT_RULES)
    engine = engine_for(db)
    with db.connect() as conn:
        tx = conn.begin()
        cid = conn.execute(insert(Customer.__table__).values(**CUSTOMER)).inserted_primary_key[0]
        record = dict(conn.execute(select(Customer.__table__).where(Customer.id == cid)).one()._mapping)
        res = engine.protect(staff(db, RoleCode.SUPPORT), AccessRequest(resource="customers", operation="read"), record, record_id=cid)
        tx.rollback()  # the caller's work is undone ...
    assert res.records[0]["customer_ref"] == "CUS-7001"
    with db.connect() as c:
        assert c.execute(text("SELECT COUNT(*) FROM customers")).scalar_one() == 0
    assert [r["record_id"] for r in audit_rows(db)] == [str(cid)]  # ... the audit event persists


# ======================================================================== through the real app and session


@pytest.fixture
def app_env(mysql_url, db):
    settings = test_settings(database_url=mysql_url)
    clock = FakeClock()
    app = create_app(settings, clock=clock)

    probe = APIRouter(prefix="/_privacy_probe")

    @probe.get("/customers/{customer_id}")
    def read_customer(
        customer_id: int, request: Request,
        ctx=Depends(require_permission(Permission.SESSION_READ)),  # noqa: B008
        privacy: PrivacyEngine = Depends(get_privacy),  # noqa: B008
    ) -> dict:  # fmt: skip
        record = customer_row(db, customer_id)
        result = privacy.protect(Principal.from_session(ctx), AccessRequest(resource="customers", operation="read"),
                                 record, record_id=customer_id, http_request=request)  # fmt: skip
        return {"allowed": result.decision.allowed, "reason": result.reason.value, "record": result.records[0] if result.records else None}

    app.include_router(probe)
    clients: list[TestClient] = []

    def signed_in(role: RoleCode) -> TestClient:
        email = f"{role.value}.{len(clients)}@nishjay.test"
        create_user(db, settings, email=email, name=f"Test {role.value}", role=role, password=PW, clock=clock)
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        assert c.post("/api/v1/auth/login", json={"email": email, "password": PW}, headers={"Origin": VITE}).status_code == 200
        return c

    def anon() -> TestClient:
        c = TestClient(app)
        c.__enter__()
        clients.append(c)
        return c

    signed_in.anon = anon  # type: ignore[attr-defined]
    yield signed_in
    for c in clients:
        c.__exit__(None, None, None)


def test_app_wires_the_mysql_backed_engine(app_env, db):
    add_rules(db, SUPPORT_RULES)
    cid = add_customer(db)
    c = app_env(RoleCode.SUPPORT)
    r = c.get(f"/_privacy_probe/customers/{cid}", headers={"X-Request-ID": "req-privacy-0001"})
    assert r.status_code == 200
    body = r.json()
    assert body["allowed"] and body["record"]["phone"] == FULL_MASK + "6655" and "balance" not in body["record"]
    row = audit_rows(db)[-1]
    assert {k: row[k] for k in ("outcome", "actor_role", "reason", "resource", "operation", "record_id", "request_id", "http_method")} == {
        "outcome": "success", "actor_role": "support", "reason": "partially_denied", "resource": "customers",
        "operation": "read", "record_id": str(cid), "request_id": "req-privacy-0001", "http_method": "GET",
    }  # fmt: skip


def test_client_supplied_role_headers_and_params_change_nothing(app_env, db):
    add_rules(db, [*SUPPORT_RULES, *(rule("admin", f, "none") for f in ("balance", "full_name", "phone", "email"))])
    cid = add_customer(db)
    c = app_env(RoleCode.SUPPORT)
    baseline = c.get(f"/_privacy_probe/customers/{cid}").json()
    c.cookies.set("role", "admin")
    tampered = c.get(
        f"/_privacy_probe/customers/{cid}",
        params={"role": "admin", "unmask": "true", "strategy": "none", "user_id": "1"},
        headers={"X-Role": "admin", "X-User-Role": "admin", "X-Unmask": "true"},
    ).json()  # fmt: skip
    assert tampered == baseline
    assert "balance" not in tampered["record"] and "Meera Iyer" not in str(tampered)
    assert {r["actor_role"] for r in audit_rows(db)} == {"support"}


@pytest.mark.parametrize("role", [RoleCode.ADMIN, RoleCode.ANALYST, RoleCode.FRAUD, RoleCode.LOAN])
def test_other_roles_get_nothing_from_support_rules(app_env, db, role):
    add_rules(db, SUPPORT_RULES)
    cid = add_customer(db)
    body = app_env(role).get(f"/_privacy_probe/customers/{cid}").json()
    assert body == {"allowed": False, "reason": "no_policy", "record": None}


def test_unauthenticated_request_never_reaches_the_engine(app_env, db):
    add_rules(db, SUPPORT_RULES)
    cid = add_customer(db)
    r = app_env.anon().get(f"/_privacy_probe/customers/{cid}", headers={"X-Role": "support"})
    assert r.status_code == 401 and "Meera" not in r.text
    assert audit_rows(db) == []  # no data_access decision was made


def test_audit_rows_never_contain_record_values(app_env, db):
    add_rules(db, SUPPORT_RULES)
    cid = add_customer(db)
    c = app_env(RoleCode.SUPPORT)
    c.get(f"/_privacy_probe/customers/{cid}")
    engine_for(db).protect(staff(db, RoleCode.SUPPORT), AccessRequest(resource="customers", operation="read", fields=("phone",), views={"phone": "none"}),
                           customer_row(db, cid))  # fmt: skip
    with db.connect() as conn:
        blob = " ".join(str(v) for row in conn.execute(text("SELECT * FROM audit_events")).mappings() for v in row.values())
    for raw in RAW + ["example.org", "CUS-7001"]:
        assert raw not in blob
    assert "all_fields_denied" in blob  # the unmask attempt was recorded as a denial, by reason code only


def test_admin_audit_api_exposes_data_access_fields(app_env, db):
    add_rules(db, SUPPORT_RULES)
    cid = add_customer(db)
    app_env(RoleCode.SUPPORT).get(f"/_privacy_probe/customers/{cid}")
    admin = app_env(RoleCode.ADMIN)
    events = admin.get("/api/v1/admin/audit-events", params={"event_type": "data_access"}).json()
    assert [(e["resource"], e["operation"], e["record_id"], e["reason"]) for e in events] == [("customers", "read", str(cid), "partially_denied")]
    login = admin.get("/api/v1/admin/audit-events", params={"event_type": "login_succeeded"}).json()
    assert all(e["resource"] is None and e["record_id"] is None for e in login)
