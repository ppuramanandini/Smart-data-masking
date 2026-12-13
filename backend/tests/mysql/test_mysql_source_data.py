"""Real MySQL: the imported source datasets read through the privacy engine (Task 09), and the table relocation guard.

The *_test database keeps the application's own ``customers`` / ``accounts`` / ``transactions`` / ``support_tickets``, so
only source tables whose names do not collide (``branches``, ``cards``, ``kyc_records``) are created here, with real
source column names (``cards`` uses upper-case ones), and dropped afterwards. ``nishjay_dev`` is never touched.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import mysql

from app.core.config import Settings
from app.db import relocation
from app.models import Customer
from app.models.enums import RoleCode
from tests.mysql.admin_env import ADMIN, API, clean, make_env

SRC = f"{API}/source-datasets"
DDL = [
    "CREATE TABLE branches (branch_code VARCHAR(12) PRIMARY KEY, ifsc VARCHAR(11), branch_nm VARCHAR(80), addr VARCHAR(200), city VARCHAR(60),"
    " state VARCHAR(60), pincode VARCHAR(6), branch_phone VARCHAR(20), branch_email VARCHAR(80), region VARCHAR(20), opened_on VARCHAR(20))",
    "CREATE TABLE cards (CARD_REF VARCHAR(20) PRIMARY KEY, CUSTOMER_ID VARCHAR(20), LINKED_ACCT VARCHAR(20), CARD_NO VARCHAR(19),"
    " CARD_NETWORK VARCHAR(20), CARD_TYPE VARCHAR(20), CARD_VARIANT VARCHAR(20), NAME_ON_CARD VARCHAR(80), EXP_MM INT, EXP_YYYY INT,"
    " CREDIT_LIMIT DECIMAL(14,2), OUTSTANDING_AMT DECIMAL(14,2), CARD_STATUS VARCHAR(20), ISSUED_ON VARCHAR(20), SECRET_EXTRA VARCHAR(40))",
    "CREATE TABLE kyc_records (kyc_id VARCHAR(20) PRIMARY KEY, customer_id VARCHAR(20), pan_no VARCHAR(10), aadhaar_no VARCHAR(12),"
    " ovd_type VARCHAR(20), kyc_status VARCHAR(20), kyc_mode VARCHAR(20), verified_on VARCHAR(20), verified_by VARCHAR(40),"
    " next_review_dt VARCHAR(20), kyc_meta TEXT)",
]
CARDS = [(f"CRD{i:04d}", f"C{i:05d}", f"9000{i:08d}", f"40000012345{i:05d}", "VISA", "DEBIT", "CLASSIC", f"Asha Verma {i}", 12, 2030,
          "50000.00", "120.50", "ACTIVE", "2024-01-01", "do-not-show") for i in range(1, 31)]  # fmt: skip


@pytest.fixture
def env(mysql_url, mysql_engine):
    with mysql_engine.begin() as c:
        for t in ("branches", "cards", "kyc_records"):
            c.exec_driver_sql(f"DROP TABLE IF EXISTS {t}")
        for ddl in DDL:
            c.exec_driver_sql(ddl)
        c.exec_driver_sql("INSERT INTO cards VALUES " + ",".join(["(" + ",".join(["%s"] * 15) + ")"] * len(CARDS)), tuple(v for row in CARDS for v in row))
        c.exec_driver_sql("INSERT INTO branches VALUES ('BR001','NSHJ0000001','Main','1 MG Road','Pune','MH','411001','+91 20 1234 5678','pune@bank.example','WEST','2001-04-01')")
    e = make_env(mysql_url, mysql_engine)
    try:
        yield e
    finally:
        e.close()
        clean(mysql_engine)
        with mysql_engine.begin() as c:
            for t in ("branches", "cards", "kyc_records"):
                c.exec_driver_sql(f"DROP TABLE IF EXISTS {t}")


def rule(env, admin, field: str, strategy: str, first: int | None = None, last: int | None = None, role: str = "admin") -> None:  # noqa: ANN001
    r = env.unsafe(admin, "POST", f"{ADMIN}/policies", json={"role": role, "resource": "src_cards", "field": field, "operation": "read",
                                                            "effect": "allow", "strategy": strategy, "reveal_first": first, "reveal_last": last})  # fmt: skip
    assert r.status_code == 201, r.text


def test_admin_lists_imported_datasets_with_real_columns_and_default_deny(env):
    admin = env.login()
    sets = {d["name"]: d for d in admin.get(SRC).json()}
    assert {"branches", "cards", "kyc_records"} <= set(sets)  # only tables that exist in this database are listed
    cols = sets["cards"]["columns"]
    assert [c["column"] for c in cols][:3] == ["CARD_REF", "CUSTOMER_ID", "LINKED_ACCT"] and sets["cards"]["primary_key"] == ["CARD_REF"]
    assert sets["cards"]["visible_columns"] == 0 and all(not c["allowed"] for c in cols)  # no rule yet: everything denied
    extra = next(c for c in cols if c["column"] == "SECRET_EXTRA")
    assert extra["classified"] is False and "Not classified" in extra["explanation"]
    r = admin.get(f"{SRC}/cards/records")
    assert r.status_code == 403 and "Asha" not in r.text
    assert env.audit("data_access")[-1]["outcome"] == "denied" and env.audit("data_access")[-1]["resource"] == "src_cards"


def test_policies_decide_columns_and_masking_and_pagination_works(env):
    admin = env.login()
    rule(env, admin, "card_ref", "none")
    rule(env, admin, "card_no", "account", last=4)
    rule(env, admin, "name_on_card", "name", first=1)
    rule(env, admin, "credit_limit", "none")
    page = admin.get(f"{SRC}/cards/records", params={"limit": 10, "offset": 0}).json()
    assert page["total"] == 30 and page["has_more"] is True and len(page["items"]) == 10
    first = page["items"][0]
    assert set(first) == {"card_ref", "card_no", "name_on_card", "credit_limit"}  # denied and unclassified columns are absent
    assert first["card_ref"] == "CRD0001" and first["card_no"].endswith("0001") and "4000001234500001" not in str(page)
    assert "Asha Verma" not in str(page) and "do-not-show" not in str(page) and "C00001" not in str(page)
    assert page["strategies"] == {"card_ref": "none", "card_no": "account", "name_on_card": "name", "credit_limit": "none"}
    last = admin.get(f"{SRC}/cards/records", params={"limit": 10, "offset": 20}).json()
    assert last["has_more"] is False and last["items"][-1]["card_ref"] == "CRD0030"
    one = admin.get(f"{SRC}/cards/records/CRD0007").json()
    assert one["item"]["card_ref"] == "CRD0007" and one["item"]["card_no"].endswith("0007")
    assert admin.get(f"{SRC}/cards/records/NOPE").status_code == 404
    reads = [e for e in env.audit("data_access") if e["resource"] == "src_cards" and e["outcome"] == "success"]
    assert len(reads) >= 3 and all(e["actor_user_id"] for e in reads)


def test_a_masked_key_cannot_be_used_to_open_a_record(env):
    admin = env.login()
    rule(env, admin, "card_ref", "partial", first=2, last=2)
    rule(env, admin, "card_status", "none")
    assert admin.get(f"{SRC}/cards/records").status_code == 200
    r = admin.get(f"{SRC}/cards/records/CRD0007")
    assert r.status_code == 403 and r.json()["code"] == "filter_not_permitted"


def test_other_roles_only_through_their_existing_gates_scopes_and_policies(env):
    admin = env.login()
    rule(env, admin, "card_ref", "none")
    support = env.login(RoleCode.SUPPORT)
    assert support.get(SRC).json() == []  # no record scope for these tables
    r = support.get(f"{SRC}/cards/records")
    assert r.status_code == 403 and r.json()["code"] == "data_access_denied"
    assert env.audit("data_access")[-1]["reason"] in ("missing_permission", "no_record_scope")
    analyst = env.login(RoleCode.ANALYST)  # holds accounts:read (gate) but no rule for src_cards: denied by default
    assert "cards" in {d["name"] for d in analyst.get(SRC).json()}
    assert analyst.get(f"{SRC}/cards/records").status_code == 403
    assert "kyc_records" not in {d["name"] for d in analyst.get(SRC).json()}  # no kyc gate for analysts
    assert analyst.get(f"{SRC}/kyc_records/records").status_code == 403
    rule(env, admin, "card_ref", "none", role="analyst")  # an explicit administrator decision, not an automatic grant
    assert [set(i) for i in analyst.get(f"{SRC}/cards/records").json()["items"][:1]] == [{"card_ref"}]
    r = env.unsafe(admin, "POST", f"{ADMIN}/policies", json={"role": "support", "resource": "src_cards", "field": "card_ref",
                                                            "operation": "read", "effect": "allow", "strategy": "none"})  # fmt: skip
    assert r.status_code == 422  # support can never reach these rows, so such a rule is refused


def test_unknown_datasets_and_bad_names_are_refused(env):
    admin = env.login()
    assert admin.get(f"{SRC}/users/records").status_code == 404  # not on the allowlist: no SQL is built
    assert admin.get(f"{SRC}/customers/records").status_code in (403, 404)  # here `customers` is the APPLICATION table
    assert admin.get(f"{SRC}/cards;DROP/records").status_code in (404, 422)
    assert admin.get(f"{SRC}/cards/records/CRD'--").status_code == 422
    assert env.client().get(SRC).status_code == 401


def test_relocation_is_validated_and_refused_for_test_databases(mysql_url):
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="test", app_table_overrides="users=legacy_20261030_171628_users")
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="test", app_table_overrides="customers=customers_old")
    s = Settings(_env_file=None, app_env="test", database_url=mysql_url, app_table_overrides="customers=legacy_20261030_171628_customers")
    with pytest.raises(ValueError, match="_test"):
        relocation.apply(s)
    try:
        dev = Settings(_env_file=None, app_env="development", database_url=None, app_table_overrides="customers=legacy_20261030_171628_customers")
        relocation.apply(dev)
        sql = str(select(Customer.__table__.c.id).compile(dialect=mysql.dialect()))
        assert "legacy_20261030_171628_customers.id" in sql
    finally:
        relocation.reset()
    assert "FROM customers" in str(select(Customer.__table__.c.id).compile(dialect=mysql.dialect()))
