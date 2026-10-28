from decimal import Decimal

import pytest

from app.models import enums
from app.seed.synthetic import FRONTEND_CUSTOMERS, generate, luhn_valid, verhoeff_valid


@pytest.fixture(scope="module")
def ds():
    return generate(150, 2026)


def test_checksum_helpers():
    assert luhn_valid("4111111111111111") and not luhn_valid("4111111111111112")
    assert verhoeff_valid("2363") and not verhoeff_valid("2364")


def test_deterministic(ds):
    assert generate(150, 2026) == ds
    assert generate(150, 7).customers != ds.customers


@pytest.mark.parametrize("n", [7, 2001])
def test_customer_bounds(n):
    with pytest.raises(ValueError):
        generate(n)


def test_counts_and_frontend_records(ds):
    assert len(ds.customers) == 150
    assert not hasattr(ds, "roles")  # roles come from migration 0002, never from the seed
    assert ds.customers[:8] == FRONTEND_CUSTOMERS
    refs = [c["customer_ref"] for c in ds.customers]
    assert "CUS-1007-T" in refs  # intentional duplicate-looking record is kept


@pytest.mark.parametrize(
    "table,key",
    [("customers", "customer_ref"), ("transactions", "txn_ref"), ("support_tickets", "ticket_ref"),
     ("loans", "loan_ref"), ("kyc_documents", "document_ref"), ("users", "email")],
)  # fmt: skip
def test_business_keys_unique(ds, table, key):
    values = [r[key] for r in getattr(ds, table)]
    assert len(values) == len(set(values))


def test_referential_integrity(ds):
    customers = {c["customer_ref"] for c in ds.customers}
    staff = {u["email"] for u in ds.users}
    roles = {r.value for r in enums.RoleCode}
    assert {u["role_code"] for u in ds.users} <= roles
    for table, staff_key in [("transactions", None), ("support_tickets", "assigned_to_email"), ("loans", "officer_email"),
                             ("kyc_documents", "verified_by_email"), ("crm_notes", "author_email")]:  # fmt: skip
        for r in getattr(ds, table):
            assert r["customer_ref"] in customers
            if staff_key and r[staff_key] is not None:
                assert r[staff_key] in staff


def test_no_user_can_log_in(ds):
    assert all(u["password_hash"] is None for u in ds.users)


def test_identifier_safety(ds):
    generated = ds.customers[8:]
    assert all(c["email"].endswith("@example.test") for c in ds.customers)
    for c in generated:
        assert c["card_number"].startswith("400000") and luhn_valid(c["card_number"])
        assert c["phone"].startswith("+91 ")
    for d in ds.kyc_documents:
        if d["document_type"] == "aadhaar":
            assert len(d["document_number"]) == 12 and d["document_number"].isdigit()
            assert not verhoeff_valid(d["document_number"]), "Aadhaar-format numbers must fail Verhoeff"
        else:
            assert d["document_type"] == "pan" and len(d["document_number"]) == 10 and d["document_number"][3] == "Z"


def test_enum_values_and_value_ranges(ds):
    assert {c["segment"] for c in ds.customers} <= {e.value for e in enums.CustomerSegment}
    assert {t["status"] for t in ds.transactions} <= {e.value for e in enums.TransactionStatus}
    assert all(t["amount"] > 0 for t in ds.transactions)
    assert all(c["balance"] >= 0 for c in ds.customers)
    for loan in ds.loans:
        assert loan["principal_amount"] > 0 and Decimal("0") <= loan["interest_rate"] <= Decimal("60")
        assert loan["credit_score"] is None or 300 <= loan["credit_score"] <= 900
        decided = loan["status"] not in ("applied", "under_review")
        assert (loan["decided_at"] is not None) == decided


def test_status_timestamps_consistent(ds):
    for t in ds.support_tickets:
        assert (t["resolved_at"] is not None) == (t["status"] in ("resolved", "closed"))
    for d in ds.kyc_documents:
        assert (d["verified_at"] is not None) == (d["status"] == "verified")
        assert (d["rejection_reason"] is not None) == (d["status"] == "rejected")


def test_crm_notes_include_free_text_pii_for_future_masking_demo(ds):
    assert any("full card number" in n["note_text"] for n in ds.crm_notes)


def test_staff_only_for_the_five_approved_roles(ds):
    assert {u["role_code"] for u in ds.users} == {r.value for r in enums.RoleCode}
    assert not any(u["role_code"] in ("compliance", "dba") for u in ds.users)
    assert len(ds.users) == 9
