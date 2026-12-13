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
     {"filename": "../../secret.csv"}, {"filename": "book.xls"}, {"database": "nishjay_dev"},
     {"resource": "src_users"}, {"resource": "legacy_20261030_171628_customers"}],  # Task 10: .xlsx names are allowed now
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


def test_mismatched_header_is_reported_by_exact_column_names_and_nothing_is_staged(env):
    """Task 10: a file with another schema (the B1 customers.csv header) is rejected with EVERY problem named, so the
    administrator sees exactly which columns do not exist in the target and which required ones are missing."""
    header = ("customer_id,cust_nm,gender,dob_dt,mob_no,emailid,addr_line1,addr_line2,city,state,pincode,pita_nm,alt_mob,"
              "occupation,segment,risk_cat,home_branch,customer_since,preferred_lang,last_login_ts")  # fmt: skip
    row = "CIF-0001,Test Person,M,1990-01-01,+91 90000 00000,t@example.test,1 Road,,Pune,MH,411001,Test Parent,,Engineer,Retail,LOW,BR001,2020-01-01,en,2026-10-01 10:00:00"
    admin = env.login()
    r = env.upload(admin, "customers", csv(header, row, row.replace("CIF-0001", "CIF-0002")).encode())
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"
    problems = [(p["code"], p["column"]) for p in r.json()["errors"]]
    assert ("unknown_column", "customer_id") == problems[0] and ("unknown_column", "last_login_ts") in problems
    assert ("missing_required_column", "account_number") in problems and ("missing_required_column", "balance") in problems
    assert len(problems) == r.json()["error_count"] == 26
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0 and env.scalar("SELECT status FROM datasets") == "rejected"
    stored = env.scalar("SELECT errors FROM datasets")
    assert "Test Person" not in stored and "90000" not in stored  # names of columns only, never cell values


def test_any_csv_can_be_uploaded_for_pii_review_and_is_never_imported(env):
    """Task 10: the PII-review target accepts a file of any schema (here the B1 customers.csv header), keeps every column
    and row in staging, scans it and shows a masked preview; it can be discarded but never imported anywhere."""
    header = ("customer_id,cust_nm,gender,dob_dt,mob_no,emailid,addr_line1,addr_line2,city,state,pincode,pita_nm,alt_mob,"
              "occupation,segment,risk_cat,home_branch,customer_since,preferred_lang,last_login_ts")  # fmt: skip
    rows = [f"CIF-{i:04d},Test Person {i},M,1990-01-01,+91 90000 0{i:04d},t{i}@example.test,1 Road,,Pune,MH,411001,Parent,,Engineer,"
            f"Salaried,LOW,BR001,2020-01-01,en,2026-10-01 10:00:00" for i in range(1, 6)]  # fmt: skip
    admin = env.login()
    r = env.upload(admin, "pii_review", csv(header, *rows).encode(), name="B1 customers (review)")
    assert r.status_code == 201, r.text
    d = r.json()["dataset"]
    assert (d["status"], d["validation_status"], d["pii_scan_status"]) == ("validated", "passed", "completed")
    assert d["resource"] == "pii_review" and d["row_count"] == 5 and d["column_count"] == 20 and d["columns"] == header.split(",")
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows WHERE dataset_id = :i", i=d["id"]) == 5
    staged = env.scalar("SELECT payload FROM dataset_staging_rows WHERE dataset_id = :i ORDER BY `row_number` LIMIT 1", i=d["id"])
    assert "Test Person 1" in staged and "last_login_ts" in staged  # every column and value kept
    detail = admin.get(f"{ADMIN}/datasets/{d['id']}").json()
    assert {(f["column_name"] if "column_name" in f else f["column"], f["category"]) for f in detail["pii_findings"]} >= {("mob_no", "phone"), ("emailid", "email")}
    preview = admin.get(f"{ADMIN}/datasets/{d['id']}/preview").json()
    assert preview["columns"] == header.split(",") and "Test Person" not in str(preview) and "example.test" not in str(preview)
    imp = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{d['id']}/import")
    assert imp.status_code == 409 and imp.json()["code"] == "not_importable"
    assert env.scalar("SELECT COUNT(*) FROM customers") == 0  # nothing reached any application table
    again = env.upload(admin, "pii_review", csv(header, *rows).encode(), name="again")
    assert again.status_code == 409 and again.json()["ref_id"] == d["id"]  # the same rows are not staged twice
    assert [x["id"] for x in admin.get(f"{ADMIN}/datasets", params={"resource": "pii_review"}).json()["items"]] == [d["id"]]
    assert env.unsafe(admin, "POST", f"{ADMIN}/datasets/{d['id']}/discard").status_code == 200
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0
    support = env.login(RoleCode.SUPPORT)
    assert env.upload(support, "pii_review", csv(header, *rows).encode()).status_code == 403  # administrators only


# ======================================================================== Task 10: source datasets, automatic detection, Excel

B1_HEADER = ("customer_id,cust_nm,gender,dob_dt,mob_no,emailid,addr_line1,addr_line2,city,state,pincode,pita_nm,alt_mob,"
             "occupation,segment,risk_cat,home_branch,customer_since,preferred_lang,last_login_ts")  # fmt: skip
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def b1_rows(n: int, start: int = 1) -> list[list[str]]:
    return [[f"CIF-{i:04d}", f"Test Person {i}", "M", "1990-01-01", f"+91 90000 0{i:04d}", f"t{i}@example.test", "1 Road", "",
             "Pune", "MH", "411001", "Parent", "", "Engineer", "Salaried", "LOW", "BR001", "2020-01-01", "en",
             "2026-10-01 10:00:00"] for i in range(start, start + n)]  # fmt: skip


def b1_csv(n: int = 5, start: int = 1) -> bytes:
    return csv(B1_HEADER, *(",".join(r) for r in b1_rows(n, start))).encode()


def test_import_format_lists_the_source_datasets_and_both_file_types(env):
    fmt = env.login().get(f"{ADMIN}/datasets/import-format").json()
    assert XLSX in fmt["media_types"] and "text/csv" in fmt["media_types"]
    sources = {s["resource"]: s for s in fmt["sources"]}
    assert len(sources) == 9 and sources["src_customers"]["columns"] == B1_HEADER.split(",")
    assert sources["src_cards"]["label"] == "Cards" and sources["src_cards"]["table"] == "cards"


def test_a_b1_file_is_detected_stored_as_its_source_dataset_and_never_imported(env):
    """Task 10: "Detect automatically" stores the B1 customers layout as the imported source dataset src_customers:
    validated against exactly its columns, PII-scanned with its classification, staged with a masked preview. The
    source table itself is read-only, so the dataset is never imported anywhere."""
    admin = env.login()
    r = env.upload(admin, "auto", b1_csv(5), name="B1 customers", filename="customers.csv")
    assert r.status_code == 201, r.text
    d = r.json()["dataset"]
    assert (d["resource"], d["status"], d["validation_status"], d["pii_scan_status"]) == ("src_customers", "validated", "passed", "completed")
    assert d["row_count"] == 5 and d["column_count"] == 20 and d["columns"] == B1_HEADER.split(",") and d["error_count"] == 0
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows WHERE dataset_id = :i", i=d["id"]) == 5
    detail = admin.get(f"{ADMIN}/datasets/{d['id']}").json()
    assert {("mob_no", "phone"), ("emailid", "email")} <= {(f["column"], f["category"]) for f in detail["pii_findings"]}
    for preview in (r.json()["preview"]["rows"], admin.get(f"{ADMIN}/datasets/{d['id']}/preview").json()["rows"]):
        assert "Test Person" not in str(preview) and "example.test" not in str(preview) and "90000" not in str(preview)
        assert preview[0]["segment"] == "Salaried" and preview[0]["cust_nm"] == FULL_MASK
    imp = env.unsafe(admin, "POST", f"{ADMIN}/datasets/{d['id']}/import")
    assert imp.status_code == 409 and imp.json()["code"] == "not_importable"
    assert env.scalar("SELECT COUNT(*) FROM customers") == 0
    assert [x["id"] for x in admin.get(f"{ADMIN}/datasets", params={"resource": "src_customers"}).json()["items"]] == [d["id"]]
    assert [e["resource"] for e in env.audit("dataset_uploaded") if e["outcome"] == "success"] == ["src_customers"]
    again = env.upload(admin, "src_customers", b1_csv(5), name="again")  # the same rows, the target chosen explicitly
    assert again.status_code == 409 and again.json()["code"] == "duplicate_upload" and again.json()["ref_id"] == d["id"]


def test_detect_automatically_keeps_importable_files_importable_and_stores_anything_else_for_review(env):
    admin = env.login()
    app_file = env.upload(admin, "auto", customers_csv(2))
    assert app_file.status_code == 201 and app_file.json()["dataset"]["resource"] == "customers"
    other = env.upload(admin, "auto", csv("region,quarter,score", "North,Q1,7").encode())
    assert other.status_code == 201 and other.json()["dataset"]["resource"] == "pii_review"


def test_a_chosen_source_dataset_reports_wrong_columns_by_exact_name(env):
    admin = env.login()
    r = env.upload(admin, "src_customers", customers_csv(2), name="wrong layout")
    assert r.status_code == 422 and r.json()["code"] == "validation_failed"
    found = {(e["column"], e["code"]) for e in r.json()["errors"]}
    assert ("customer_ref", "unknown_column") in found and ("cust_nm", "missing_required_column") in found
    assert env.scalar("SELECT resource FROM datasets WHERE id = :i", i=r.json()["ref_id"]) == "src_customers"
    assert env.scalar("SELECT COUNT(*) FROM dataset_staging_rows") == 0


def test_an_excel_workbook_goes_through_the_same_checks_as_a_csv(env):
    from tests.xlsx_builder import date_cell, make_xlsx

    admin = env.login()
    rows = b1_rows(3)
    book = make_xlsx([B1_HEADER.split(","), *rows])
    first = env.upload(admin, "auto", book, name="B1 workbook", filename="customers.xlsx", content_type=XLSX)
    assert first.status_code == 201, first.text
    d = first.json()["dataset"]
    assert (d["resource"], d["status"], d["row_count"], d["original_filename"]) == ("src_customers", "validated", 3, "customers.xlsx")
    assert d["content_sha256"] == hashlib.sha256(book).hexdigest() and d["size_bytes"] == len(book)
    # The same rows as a CSV are the same dataset (rows are compared, not bytes or formats).
    same = env.upload(admin, "auto", csv(B1_HEADER, *(",".join(r) for r in rows)).encode())
    assert same.status_code == 409 and same.json()["ref_id"] == d["id"]
    # Excel's own cell types: dates and numbers arrive as ISO dates and plain digits.
    typed = [[*r[:3], date_cell(32874), 919000000004, *r[5:]] for r in b1_rows(1, start=4)]
    r = env.upload(admin, "src_customers", make_xlsx([B1_HEADER.split(","), *typed]), filename="typed.xlsx", content_type=XLSX)
    assert r.status_code == 201, r.text
    staged = env.scalar("SELECT payload FROM dataset_staging_rows WHERE dataset_id = :i", i=r.json()["dataset"]["id"])
    assert '"dob_dt": "1990-01-01"' in staged and '"mob_no": "919000000004"' in staged


@pytest.mark.parametrize(
    ("body", "code"),
    [(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64, "legacy_xls"), (b"name,phone\r\nA,1\r\n", "invalid_xlsx")],
    ids=["xls", "csv-as-xlsx"],
)
def test_an_unreadable_workbook_is_rejected_with_its_reason(env, body, code):
    admin = env.login()
    r = env.upload(admin, "auto", body, filename="book.xlsx", content_type=XLSX)
    assert r.status_code == 422 and [e["code"] for e in r.json()["errors"]] == [code]
    assert env.scalar("SELECT resource FROM datasets WHERE id = :i", i=r.json()["ref_id"]) == "pii_review"  # nothing detected


def test_a_macro_workbook_is_refused_and_other_spreadsheet_types_are_not_accepted(env):
    from tests.xlsx_builder import make_xlsx

    admin = env.login()
    macro = env.upload(admin, "auto", make_xlsx([["a"], ["1"]], extra={"xl/vbaProject.bin": b"x"}), filename="m.xlsx", content_type=XLSX)
    assert macro.status_code == 422 and macro.json()["errors"][0]["code"] == "xlsx_active_content"
    xls = env.upload(admin, "auto", b"\xd0\xcf\x11\xe0", filename=None, content_type="application/vnd.ms-excel")
    assert xls.status_code == 415 and "xlsx" in xls.json()["detail"]
