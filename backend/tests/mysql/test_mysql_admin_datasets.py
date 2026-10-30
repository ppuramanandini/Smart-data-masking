"""Real MySQL: dataset registry, CSV upload validation, PII scan, two-phase import, retries, rollback (Task 04)."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import insert

from app.models import Customer
from app.models.enums import RoleCode
from app.privacy import Principal
from app.privacy.strategies import FULL_MASK
from app.services import datasets as datasets_module
from tests.mysql.admin_env import (
    ADMIN,
    API,
    CUSTOMER_HEADER,
    NON_ADMIN,
    RAW_CUSTOMER,
    csv,
    customer_line,
    customers_csv,
    make_env,
)


@pytest.fixture
def env(mysql_url, mysql_engine):
    e = make_env(mysql_url, mysql_engine)
    yield e
    e.close()


def no_raw(text: str) -> None:
    leaked = [v for v in RAW_CUSTOMER if v in text]
    assert not leaked, leaked


def all_audit_text(env) -> str:  # noqa: ANN001
    return repr(env.rows("SELECT * FROM audit_events"))


# ======================================================================== access control


@pytest.mark.parametrize("role", NON_ADMIN)
def test_non_admin_roles_cannot_use_dataset_endpoints(env, role):
    c = env.login(role)
    assert c.get(f"{ADMIN}/datasets").status_code == 403
    assert c.get(f"{ADMIN}/datasets/import-format").status_code == 403
    assert env.upload(c, "customers", customers_csv()).status_code == 403
    assert env.unsafe(c, "POST", f"{ADMIN}/datasets/1/import").status_code == 403
    assert env.scalar("SELECT COUNT(*) FROM datasets") == 0
    denied = [e for e in env.audit("access_denied") if e["permission"] == "datasets:manage"]
    assert len(denied) == 4


def test_upload_requires_a_session_and_the_csrf_token(env):
    anon = env.client()
    assert env.upload(anon, "customers", customers_csv(), csrf=False).status_code == 401
    admin = env.login()
    r = env.upload(admin, "customers", customers_csv(), csrf=False)
    assert r.status_code == 403 and r.json()["code"] == "csrf_failed"
    assert env.scalar("SELECT COUNT(*) FROM datasets") == 0


# ======================================================================== upload


def test_valid_upload_is_registered_scanned_staged_and_previewed_masked(env):
    admin = env.login()
    body = customers_csv(3)
    r = env.upload(admin, "customers", body, name="October customers", filename="october.csv")
    assert r.status_code == 201, r.text
    ds = r.json()["dataset"]
    assert ds["status"] == "validated" and ds["validation_status"] == "passed" and ds["pii_scan_status"] == "completed"
    assert (ds["row_count"], ds["column_count"], ds["resource"]) == (3, 9, "customers")
    assert ds["columns"] == CUSTOMER_HEADER.split(",") and ds["errors"] == [] and ds["error_count"] == 0
    assert ds["content_sha256"] == hashlib.sha256(body.encode()).hexdigest()
    assert ds["original_filename"] == "october.csv" and ds["created_by_user_id"] == env.users["admin"][0]
    findings = {(f["column"], f["category"], f["match_type"]): f for f in ds["pii_findings"]}
    assert findings[("email", "email", "schema")]["rows_affected"] == 3
    assert findings[("account_number", "account_number", "schema")]["sensitivity"] == "high"
    preview = r.json()["preview"]
    assert len(preview["rows"]) == 3 and preview["rows"][0]["full_name"] == FULL_MASK
    assert preview["rows"][0]["customer_ref"] == "CUS-7001" and preview["rows"][0]["segment"] == "retail"
    no_raw(r.text)
    # Staged, not imported.
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows WHERE dataset_id = :i", i=ds["id"]) == 3
    assert env.scalar("SELECT COUNT(*) FROM customers") == 0
    (event,) = env.audit("dataset_uploaded")
    assert (event["outcome"], event["resource"], event["record_id"], event["reason"]) == ("success", "customers", str(ds["id"]), "validated")
    assert event["actor_user_id"] == env.users["admin"][0] and event["actor_role"] == "admin"
    no_raw(all_audit_text(env))
    # Scan summary is persisted with counts only.
    stored = env.rows("SELECT column_name, category, rows_affected FROM dataset_pii_findings WHERE dataset_id = :i", i=ds["id"])
    assert ("email", "email", 3) in [tuple(s) for s in stored]
    no_raw(repr(stored))


def test_detail_list_and_preview_endpoints(env):
    admin = env.login()
    first = env.upload(admin, "customers", customers_csv(2)).json()["dataset"]["id"]
    second = env.upload(admin, "customers", customers_csv(2, start=10)).json()["dataset"]["id"]
    page = admin.get(f"{ADMIN}/datasets", params={"limit": 1}).json()
    assert [d["id"] for d in page["items"]] == [second] and page["has_more"] is True
    page2 = admin.get(f"{ADMIN}/datasets", params={"limit": 1, "offset": 1}).json()
    assert [d["id"] for d in page2["items"]] == [first] and page2["has_more"] is False
    assert admin.get(f"{ADMIN}/datasets", params={"status": "imported"}).json()["items"] == []
    detail = admin.get(f"{ADMIN}/datasets/{first}").json()
    assert detail["pii_findings"] and detail["status"] == "validated"
    preview = admin.get(f"{ADMIN}/datasets/{first}/preview")
    assert preview.status_code == 200 and len(preview.json()["rows"]) == 2
    no_raw(preview.text + repr(page) + repr(detail))
    assert admin.get(f"{ADMIN}/datasets/999999").status_code == 404
    assert admin.get(f"{ADMIN}/datasets/0").status_code == 422


@pytest.mark.parametrize(
    "params",
    [{"status": "bogus"}, {"limit": 0}, {"limit": 101}, {"offset": -1}, {"resource": "users"}, {"role": "admin"}],
)
def test_invalid_list_filters_are_rejected(env, params):
    r = env.login().get(f"{ADMIN}/datasets", params=params)
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"


def test_rejected_upload_is_registered_with_safe_problems_and_nothing_staged(env):
    admin = env.login()
    body = csv(CUSTOMER_HEADER, customer_line(1, segment="gold"), customer_line(2, balance="-5"), customer_line(3))
    r = env.upload(admin, "customers", body)
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"
    body_json = r.json()
    assert body_json["error_count"] == 2
    assert [(e["row"], e["column"], e["code"]) for e in body_json["errors"]] == [(1, "segment", "invalid_choice"), (2, "balance", "out_of_range")]
    assert all(e["message"] for e in body_json["errors"])
    no_raw(r.text)
    assert "gold" not in r.text and "-5" not in r.text
    ds = admin.get(f"{ADMIN}/datasets/{body_json['ref_id']}").json()
    assert ds["status"] == "rejected" and ds["validation_status"] == "failed" and ds["pii_scan_status"] == "not_run"
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0
    assert env.scalar("SELECT dedupe_key FROM datasets WHERE id = :i", i=ds["id"]) is None
    (event,) = env.audit("dataset_uploaded")
    assert (event["outcome"], event["reason"]) == ("failure", "validation_failed")
    # The same (bad) file may be uploaded again after fixing nothing: rejected uploads do not block retries.
    assert env.upload(admin, "customers", body).status_code == 422


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("customer_ref,full_name\r\nCUS-1,Meera Iyer\r\n".encode("utf-16"), "binary_content"),
        ("customer_ref\r\nCUS-1\xe9\r\n".encode("latin-1"), "invalid_encoding"),
        (b"PK\x03\x04\x14\x00\x06\x00\x08\x00\x00\x00!\x00", "binary_content"),
        (b"", "empty_file"),
        (csv(CUSTOMER_HEADER).encode(), "no_data_rows"),
        (csv(CUSTOMER_HEADER + ",password_hash", customer_line(1) + ",x").encode(), "unknown_column"),
        (csv(CUSTOMER_HEADER, '"unterminated,' + customer_line(1)).encode(), "malformed_csv"),
    ],
)
def test_malformed_files_are_rejected_without_staging(env, body, code):
    admin = env.login()
    r = env.upload(admin, "customers", body)
    assert r.status_code == 422 and r.json()["errors"][0]["code"] == code
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0
    assert env.scalar("SELECT status FROM datasets") == "rejected"


def test_oversized_upload_is_refused_before_it_is_read(mysql_url, mysql_engine):
    env = make_env(mysql_url, mysql_engine, dataset_max_upload_bytes=1024)
    try:
        admin = env.login()
        r = env.upload(admin, "customers", customers_csv(40))
        assert r.status_code == 413 and r.json()["code"] == "file_too_large"
        assert env.scalar("SELECT COUNT(*) FROM datasets") == 0
        (event,) = env.audit("dataset_uploaded")
        assert (event["outcome"], event["reason"]) == ("failure", "too_large")
    finally:
        env.close()


def test_too_many_rows_is_rejected(mysql_url, mysql_engine):
    env = make_env(mysql_url, mysql_engine, dataset_max_rows=2)
    try:
        r = env.upload(env.login(), "customers", customers_csv(3))
        assert r.status_code == 422 and "too_many_rows" in [e["code"] for e in r.json()["errors"]]
    finally:
        env.close()


@pytest.mark.parametrize("content_type", ["application/json", "multipart/form-data; boundary=x", "text/csv; charset=latin-1", "text/plain"])
def test_wrong_media_type_is_refused(env, content_type):
    admin = env.login()
    r = env.upload(admin, "customers", customers_csv(), content_type=content_type)
    assert r.status_code == 415 and env.scalar("SELECT COUNT(*) FROM datasets") == 0
    assert env.audit("dataset_uploaded")[0]["reason"] == "unsupported_media_type"


@pytest.mark.parametrize(
    "params",
    [{"resource": "users"}, {"resource": "auth_sessions"}, {"resource": "customers; DROP TABLE users"}, {"display_name": ""},
     {"filename": "../../secret.csv"}, {"filename": "book.xlsx"}, {"database": "nishjay_dev"}],
)  # fmt: skip
def test_upload_parameters_cannot_choose_tables_paths_or_databases(env, params):
    admin = env.login()
    query = {"resource": "customers", "display_name": "x"} | params
    r = env.unsafe(admin, "POST", f"{ADMIN}/datasets", params=query, content=customers_csv().encode(), headers={"Content-Type": "text/csv"})
    assert r.status_code == 422 and env.scalar("SELECT COUNT(*) FROM datasets") == 0


def test_references_and_existing_unique_values_are_checked_at_upload(env):
    admin = env.login()
    with env.engine.begin() as c:
        c.execute(insert(Customer.__table__).values(
            customer_ref="CUS-7001", full_name="Existing", phone="1", email="e@x.test", account_number="1",
            balance=0, segment="retail", risk_level="low"))  # fmt: skip
    r = env.upload(admin, "customers", customers_csv(2))
    assert r.status_code == 422 and [(e["row"], e["code"]) for e in r.json()["errors"]] == [(1, "already_exists")]
    tx = csv("txn_ref,customer_id,txn_type,channel,amount,status,occurred_at", "TXN-U1,999999,debit,upi,10.00,completed,2026-10-01 09:00")
    r = env.upload(admin, "transactions", tx)
    assert r.status_code == 422 and r.json()["errors"][0]["code"] == "unknown_reference"


# ======================================================================== import


def test_import_writes_every_row_atomically_and_cleans_staging(env):
    admin = env.login()
    ds_id = env.upload(admin, "customers", customers_csv(3)).json()["dataset"]["id"]
    r = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["replayed"] is False and body["dataset"]["status"] == "imported" and body["dataset"]["imported_rows"] == 3
    assert body["dataset"]["imported_by_user_id"] == env.users["admin"][0] and body["dataset"]["import_attempts"] == 1
    assert env.scalar("SELECT COUNT(*) FROM customers") == 3
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0
    assert env.scalar("SELECT balance FROM customers WHERE customer_ref = 'CUS-7002'") == pytest.approx(1002.25)
    (event,) = env.audit("dataset_imported")
    assert (event["outcome"], event["reason"], event["record_id"]) == ("success", "imported:3", str(ds_id))
    no_raw(r.text + all_audit_text(env))
    # Staging is gone: no preview, no discard.
    assert admin.get(f"{ADMIN}/datasets/{ds_id}/preview").status_code == 409
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/discard").status_code == 409


def test_import_retry_is_idempotent(env):
    admin = env.login()
    ds_id = env.upload(admin, "customers", customers_csv(2)).json()["dataset"]["id"]
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import").json()["replayed"] is False
    again = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import")
    assert again.status_code == 200 and again.json()["replayed"] is True
    assert env.scalar("SELECT COUNT(*) FROM customers") == 2
    assert len(env.audit("dataset_imported")) == 1


def test_same_file_cannot_be_uploaded_twice_while_active(env):
    admin = env.login()
    body = customers_csv(2)
    first = env.upload(admin, "customers", body).json()["dataset"]["id"]
    dup = env.upload(admin, "customers", body)
    assert dup.status_code == 409 and dup.json()["code"] == "duplicate_upload" and dup.json()["ref_id"] == first
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{first}/import")
    dup = env.upload(admin, "customers", body)  # after import: still a duplicate (prevents a double import)
    assert dup.status_code == 409 and dup.json()["ref_id"] == first
    assert env.scalar("SELECT COUNT(*) FROM datasets") == 1
    assert [e["reason"] for e in env.audit("dataset_uploaded")] == ["validated", "duplicate_upload", "duplicate_upload"]


def test_reencoded_copy_of_the_same_rows_is_still_a_duplicate(env):
    admin = env.login()
    body = customers_csv(2)
    first = env.upload(admin, "customers", body).json()["dataset"]["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{first}/import")
    lines = body.strip().split("\r\n")
    for variant in ("﻿" + "\n".join(lines), "\r\n".join([lines[0], lines[2], lines[1]]) + "\r\n"):
        dup = env.upload(admin, "customers", variant)
        assert dup.status_code == 409 and dup.json()["ref_id"] == first
    assert env.scalar("SELECT COUNT(*) FROM customers") == 2


def test_late_failure_write_never_overwrites_a_completed_import(env):
    # Review finding: a failed import records its failure in a new transaction; if a concurrent import
    # committed in between, that record must not turn the dataset back into import_failed.
    admin = env.login()
    ds_id = env.upload(admin, "customers", customers_csv(1)).json()["dataset"]["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import")
    actor = Principal(user_id=env.users["admin"][0], role="admin")
    env.app.state.datasets._record_import_failure(actor, ds_id, [], 1, "late", None)
    ds = admin.get(f"{ADMIN}/datasets/{ds_id}").json()
    assert ds["status"] == "imported" and ds["import_attempts"] == 1
    assert [e["outcome"] for e in env.audit("dataset_imported")] == ["success"]


def test_import_attempts_are_capped_at_the_column_maximum(env):
    admin = env.login()
    ds_id = env.upload(admin, "customers", customers_csv(1)).json()["dataset"]["id"]
    with env.engine.begin() as c:
        c.exec_driver_sql(f"UPDATE datasets SET import_attempts = 32767 WHERE id = {int(ds_id)}")
        c.execute(insert(Customer.__table__).values(
            customer_ref="CUS-7001", full_name="Other", phone="1", email="o@x.test", account_number="1",
            balance=0, segment="retail", risk_level="low"))  # fmt: skip
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import").status_code == 422
    assert env.scalar("SELECT import_attempts FROM datasets WHERE id = :i", i=ds_id) == 32767


def test_discard_releases_the_file_for_a_new_upload(env):
    admin = env.login()
    body = customers_csv(2)
    first = env.upload(admin, "customers", body).json()["dataset"]["id"]
    r = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{first}/discard")
    assert r.status_code == 200 and r.json()["status"] == "discarded" and r.json()["discarded_at"]
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{first}/import").status_code == 409
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{first}/discard").status_code == 409
    second = env.upload(admin, "customers", body)
    assert second.status_code == 201 and second.json()["dataset"]["id"] != first
    assert len(env.audit("dataset_discarded")) == 1


def test_import_failure_rolls_back_everything_and_can_be_retried(env):
    admin = env.login()
    ds_id = env.upload(admin, "customers", customers_csv(3)).json()["dataset"]["id"]
    # Between upload and import someone else inserts a customer with the reference of row 3.
    with env.engine.begin() as c:
        c.execute(insert(Customer.__table__).values(
            customer_ref="CUS-7003", full_name="Other", phone="1", email="o@x.test", account_number="1",
            balance=0, segment="retail", risk_level="low"))  # fmt: skip
    r = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import")
    assert r.status_code == 422 and r.json()["code"] == "import_failed" and r.json()["ref_id"] == ds_id
    assert [(e["row"], e["column"], e["code"]) for e in r.json()["errors"]] == [(3, "customer_ref", "already_exists")]
    # Nothing from the file was imported: rows 1 and 2 were valid but the transaction is all-or-nothing.
    assert env.scalar("SELECT COUNT(*) FROM customers") == 1
    ds = admin.get(f"{ADMIN}/datasets/{ds_id}").json()
    assert ds["status"] == "import_failed" and ds["import_attempts"] == 1
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows WHERE dataset_id = :i", i=ds_id) == 3  # kept for a retry
    (event,) = env.audit("dataset_imported")
    assert (event["outcome"], event["reason"]) == ("failure", "reference_or_unique_check")
    # Fix the conflict, retry: now it imports.
    with env.engine.begin() as c:
        c.exec_driver_sql("DELETE FROM customers WHERE customer_ref = 'CUS-7003'")
    ok = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import")
    assert ok.status_code == 200 and ok.json()["dataset"]["import_attempts"] == 2
    assert env.scalar("SELECT COUNT(*) FROM customers") == 3


def test_constraint_violation_mid_insert_rolls_back_the_partial_batch(env, monkeypatch):
    admin = env.login()
    ds_id = env.upload(admin, "customers", customers_csv(3)).json()["dataset"]["id"]
    with env.engine.begin() as c:
        c.execute(insert(Customer.__table__).values(
            customer_ref="CUS-7003", full_name="Other", phone="1", email="o@x.test", account_number="1",
            balance=0, segment="retail", risk_level="low"))  # fmt: skip
    # Simulate a race the pre-checks cannot see: the INSERT itself hits the UNIQUE index.
    monkeypatch.setattr(datasets_module, "_database_problems", lambda *a, **k: [])
    r = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds_id}/import")
    assert r.status_code == 422 and r.json()["code"] == "import_failed"
    assert env.scalar("SELECT COUNT(*) FROM customers WHERE customer_ref IN ('CUS-7001', 'CUS-7002')") == 0
    assert env.scalar("SELECT status FROM datasets WHERE id = :i", i=ds_id) == "import_failed"
    assert env.audit("dataset_imported")[0]["reason"] == "constraint_violation"


def test_imported_transactions_reference_existing_customers(env):
    admin = env.login()
    cust = env.upload(admin, "customers", customers_csv(1)).json()["dataset"]["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{cust}/import")
    cid = env.scalar("SELECT id FROM customers WHERE customer_ref = 'CUS-7001'")
    tx = csv("txn_ref,customer_id,txn_type,channel,amount,currency,is_flagged,status,occurred_at",
             f"TXN-U1,{cid},debit,upi,10.00,,,completed,2026-10-01T14:30:00+05:30",
             f"TXN-U2,{cid},credit,neft,99.99,USD,true,pending,2026-10-02")  # fmt: skip
    ds = env.upload(admin, "transactions", tx).json()["dataset"]["id"]
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds}/import").status_code == 200
    rows = env.rows("SELECT txn_ref, currency, is_flagged, occurred_at FROM transactions ORDER BY txn_ref")
    assert [(r[0], r[1], bool(r[2]), r[3].isoformat()) for r in rows] == [
        ("TXN-U1", "INR", False, "2026-10-01T09:00:00"),  # server defaults applied; offset converted to UTC
        ("TXN-U2", "USD", True, "2026-10-02T00:00:00"),
    ]


def test_imported_rows_are_read_through_the_privacy_engine(env):
    admin = env.login()
    ds = env.upload(admin, "customers", customers_csv(1)).json()["dataset"]["id"]
    env.unsafe(admin, "POST", f"{ADMIN}/datasets/{ds}/import")
    support = env.login(RoleCode.SUPPORT)
    # Task 07: support agents see only customers assigned to them; assign the imported customer with a task.
    sid = env.user(RoleCode.SUPPORT)[0]
    cid = env.scalar("SELECT id FROM customers")
    r = env.unsafe(admin, "POST", f"{ADMIN}/support-tasks", json={"assignee_user_id": sid, "customer_id": cid, "task_type": "call",
                                                                 "title": "Welcome call", "due_at": "2026-10-30T10:00:00"})  # fmt: skip
    assert r.status_code == 201
    r = support.get(f"{API}/customers")
    assert r.status_code == 403 and r.json()["code"] == "data_access_denied"  # no policy: default deny
    env.unsafe(admin, "POST", f"{ADMIN}/policies", json={"role": "support", "resource": "customers", "field": "email",
                                                         "operation": "read", "effect": "allow", "strategy": "email", "reveal_first": 1})  # fmt: skip
    r = support.get(f"{API}/customers")
    assert r.status_code == 200 and r.json()["items"] == [{"email": "m••••@example.test"}]


def test_audit_failure_fails_closed(env, monkeypatch):
    admin = env.login(raise_server_exceptions=False)

    def broken(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("audit store down")

    monkeypatch.setattr(env.app.state.datasets._audit, "record_in", broken)
    r = env.upload(admin, "customers", customers_csv(2))
    assert r.status_code == 500
    # The registration and the staging rows were rolled back with the failed audit write.
    assert env.scalar("SELECT COUNT(*) FROM datasets") == 0 and env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0


def test_import_format_describes_the_controlled_mapping(env):
    fmt = env.login().get(f"{ADMIN}/datasets/import-format").json()
    assert fmt["max_upload_bytes"] == env.settings.dataset_max_upload_bytes and fmt["max_rows"] == env.settings.dataset_max_rows
    by_name = {r["resource"]: {c["name"]: c for c in r["columns"]} for r in fmt["resources"]}
    assert set(by_name) == {"customers", "transactions", "support_tickets", "loans", "kyc_documents", "crm_notes",
                            "accounts", "fraud_alerts"}  # Task 07: the two new synthetic BFSI datasets are importable too
    assert "id" not in by_name["customers"] and by_name["customers"]["card_number"]["sensitivity"] == "high"
    assert by_name["transactions"]["customer_id"]["references"] == "customers"
    assert by_name["customers"]["segment"]["choices"] == ["retail", "premium", "sme"]


# ======================================================================== Prompt 2: search and PII findings list


def test_dataset_search_is_literal_and_combines_with_filters(env):
    admin = env.login()
    env.upload(admin, "customers", customers_csv(1), name="October_customers 100%", filename="oct.csv")
    env.upload(admin, "customers", customers_csv(1, start=20), name="November", filename="nov.csv")
    names = lambda **p: [d["display_name"] for d in admin.get(f"{ADMIN}/datasets", params=p).json()["items"]]  # noqa: E731
    assert names(q="octo") == ["October_customers 100%"]
    assert names(q="nov.csv") == ["November"]  # file name too
    assert names(q="%") == ["October_customers 100%"]  # wildcards match literally
    assert names(q="_c") == ["October_customers 100%"]
    assert names(q="octo", status="imported") == []
    assert names(pii_scan_status="completed") == ["November", "October_customers 100%"]
    assert admin.get(f"{ADMIN}/datasets", params={"q": "x" * 101}).status_code == 422


def test_pii_findings_list_across_datasets_with_filters_and_no_values(env):
    admin = env.login()
    first = env.upload(admin, "customers", customers_csv(2)).json()["dataset"]["id"]
    page = admin.get(f"{ADMIN}/pii-findings").json()
    assert page["items"] and all(f["dataset_id"] == first for f in page["items"])
    email = next(f for f in page["items"] if (f["column"], f["category"]) == ("email", "email"))
    assert email["rows_affected"] == 2 and email["dataset_name"] == "Test upload" and email["pii_scan_status"] == "completed"
    assert email["dataset_status"] == "validated" and email["pii_scanned_at"]
    no_raw(repr(page))
    assert [f["category"] for f in admin.get(f"{ADMIN}/pii-findings", params={"category": "email"}).json()["items"]] == ["email"]
    assert admin.get(f"{ADMIN}/pii-findings", params={"resource": "loans"}).json()["items"] == []
    assert admin.get(f"{ADMIN}/pii-findings", params={"requires_review": "true"}).json()["items"] == []
    one = admin.get(f"{ADMIN}/pii-findings", params={"limit": 1}).json()
    assert len(one["items"]) == 1 and one["has_more"] is True
    for bad in ({"category": "Email; DROP"}, {"limit": 0}, {"dataset_id": 0}, {"value": "x"}):
        assert admin.get(f"{ADMIN}/pii-findings", params=bad).status_code == 422


@pytest.mark.parametrize("role", NON_ADMIN)
def test_pii_findings_are_admin_only(env, role):
    assert env.login(role).get(f"{ADMIN}/pii-findings").status_code == 403
