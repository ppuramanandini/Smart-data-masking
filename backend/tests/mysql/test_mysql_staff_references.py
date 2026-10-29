"""Real MySQL: CSV staff references must name an ACTIVE user with the column's role (Stage B, Prompt 2).

Mapping (app.services.csv_import.STAFF_ROLES): ticket assignee -> support, loan officer -> loan,
CRM-note author -> support, KYC verifier -> admin. Empty cells stay allowed (nullable columns). Checked at
upload and again inside the import transaction; any bad row rejects the whole file.
"""

from __future__ import annotations

import pytest
from sqlalchemy import insert, text

from app.models import Customer
from app.models.enums import RoleCode
from tests.mysql.admin_env import ADMIN, csv, make_env

TICKET_HEADER = "ticket_ref,customer_id,assigned_to_user_id,subject,description,status,priority"
LOAN_HEADER = "loan_ref,customer_id,officer_user_id,loan_type,principal_amount,interest_rate,term_months,annual_income,status,applied_at"
KYC_HEADER = "document_ref,customer_id,document_type,document_number,status,submitted_at,verified_by_user_id"
NOTE_HEADER = "customer_id,author_user_id,note_text"


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    with e.engine.begin() as c:
        e.customer = c.execute(insert(Customer.__table__).values(  # type: ignore[attr-defined]
            customer_ref="CUS-5001", full_name="Seed", phone="1", email="s@x.test", account_number="1",
            balance=0, segment="retail", risk_level="low")).inserted_primary_key[0]  # fmt: skip
    yield e
    e.close()


def staff(env, role: RoleCode, tag: str = "", active: bool = True) -> int:  # noqa: ANN001
    uid = env.user(role, tag)[0]
    if not active:
        with env.engine.begin() as c:
            c.execute(text("UPDATE users SET is_active = 0 WHERE id = :i"), {"i": uid})
    return uid


def ticket(env, assignee: int | str, ref: str = "TKT-S1") -> str:  # noqa: ANN001
    return f"{ref},{env.customer},{assignee},Card blocked,Customer cannot pay,open,high"


def codes(r) -> list[tuple[int | None, str | None, str]]:  # noqa: ANN001
    return [(e["row"], e["column"], e["code"]) for e in r.json().get("errors", [])]


# ======================================================================== eligibility per column


@pytest.mark.parametrize(
    ("resource", "header", "line", "ok_role", "bad_role", "column"),
    [
        ("support_tickets", TICKET_HEADER, "TKT-S1,{c},{u},Card blocked,Customer cannot pay,open,high",
         RoleCode.SUPPORT, RoleCode.FRAUD, "assigned_to_user_id"),
        ("loans", LOAN_HEADER, "LN-S1,{c},{u},home,500000,8.5,120,900000,under_review,2026-10-01",
         RoleCode.LOAN, RoleCode.ANALYST, "officer_user_id"),
        ("kyc_documents", KYC_HEADER, "KYC-S1,{c},pan,ABCPE1234F,verified,2026-10-01,{u}",
         RoleCode.ADMIN, RoleCode.FRAUD, "verified_by_user_id"),
        ("crm_notes", NOTE_HEADER, "{c},{u},Customer asked about the loan",
         RoleCode.SUPPORT, RoleCode.LOAN, "author_user_id"),
    ],
)  # fmt: skip
def test_each_staff_column_accepts_its_role_and_rejects_others(env, resource, header, line, ok_role, bad_role, column):
    admin = env.login()
    good = staff(env, ok_role, "ok")
    bad = staff(env, bad_role, "bad")
    r = env.upload(admin, resource, csv(header, line.format(c=env.customer, u=bad)))
    assert r.status_code == 422 and codes(r) == [(1, column, "ineligible_staff_role")]
    assert "Test" not in r.text  # no name, email or other user data in the error
    assert env.scalar(f"SELECT COUNT(*) FROM {resource}") == 0
    r = env.upload(admin, resource, csv(header, line.format(c=env.customer, u=good)))
    assert r.status_code == 201, r.text
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{r.json()['dataset']['id']}/import").status_code == 200
    assert env.scalar(f"SELECT {column} FROM {resource}") == good


def test_inactive_and_nonexistent_staff_are_rejected(env):
    admin = env.login()
    inactive = staff(env, RoleCode.SUPPORT, "gone", active=False)
    r = env.upload(admin, "support_tickets", csv(TICKET_HEADER, ticket(env, inactive), ticket(env, 999999, "TKT-S2")))
    assert r.status_code == 422
    assert codes(r) == [(1, "assigned_to_user_id", "inactive_staff_user"), (2, "assigned_to_user_id", "unknown_reference")]
    assert all(e["message"] for e in r.json()["errors"])


def test_a_wrong_role_beats_inactive_and_admins_are_not_universal_staff(env):
    admin = env.login()
    other_admin = staff(env, RoleCode.ADMIN, "x")
    r = env.upload(admin, "support_tickets", csv(TICKET_HEADER, ticket(env, other_admin)))
    assert codes(r) == [(1, "assigned_to_user_id", "ineligible_staff_role")]  # an administrator is not a support agent


def test_empty_staff_cells_are_allowed_where_the_column_is_nullable(env):
    admin = env.login()
    body = csv(TICKET_HEADER, ticket(env, ""))
    r = env.upload(admin, "support_tickets", body)
    assert r.status_code == 201, r.text
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{r.json()['dataset']['id']}/import")
    assert env.scalar("SELECT assigned_to_user_id FROM support_tickets") is None


def test_one_invalid_staff_row_rejects_the_whole_file(env):
    admin = env.login()
    good = staff(env, RoleCode.SUPPORT, "ok")
    bad = staff(env, RoleCode.ANALYST, "bad")
    rows = [ticket(env, good, f"TKT-A{i}") for i in range(5)] + [ticket(env, bad, "TKT-BAD")]
    r = env.upload(admin, "support_tickets", csv(TICKET_HEADER, *rows))
    assert r.status_code == 422 and codes(r) == [(6, "assigned_to_user_id", "ineligible_staff_role")]
    assert env.scalar("SELECT COUNT(*) FROM support_tickets") == 0
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0


@pytest.mark.parametrize("change", ["deactivate", "change_role"])
def test_staff_eligibility_is_rechecked_inside_the_import(env, change):
    admin = env.login()
    good = staff(env, RoleCode.SUPPORT, "ok")
    body = csv(TICKET_HEADER, ticket(env, good, "TKT-R1"), ticket(env, "", "TKT-R2"))
    ds = env.upload(admin, "support_tickets", body).json()["dataset"]["id"]
    # Between validation and approval the user leaves the support team (or the bank).
    patch = {"is_active": False} if change == "deactivate" else {"role": "fraud"}
    assert env.unsafe(admin, "PATCH", f"{ADMIN}/users/{good}", json=patch).status_code == 200
    r = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds}/import")
    expected = "inactive_staff_user" if change == "deactivate" else "ineligible_staff_role"
    assert r.status_code == 422 and codes(r) == [(1, "assigned_to_user_id", expected)]
    assert env.scalar("SELECT COUNT(*) FROM support_tickets") == 0  # row 2 (valid) was not imported either
    assert env.scalar("SELECT status FROM datasets WHERE id = :i", i=ds) == "import_failed"
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows WHERE dataset_id = :i", i=ds) == 2  # kept for a retry


def test_import_format_publishes_the_staff_rules(env):
    fmt = env.login().get(f"{ADMIN}/datasets/import-format").json()
    cols = {(r["resource"], c["name"]): c for r in fmt["resources"] for c in r["columns"]}
    assert cols[("support_tickets", "assigned_to_user_id")]["allowed_roles"] == ["support"]
    assert cols[("loans", "officer_user_id")]["allowed_roles"] == ["loan"]
    assert cols[("kyc_documents", "verified_by_user_id")]["allowed_roles"] == ["admin"]
    assert cols[("crm_notes", "author_user_id")]["allowed_roles"] == ["support"]
    assert cols[("support_tickets", "customer_id")]["allowed_roles"] == []
