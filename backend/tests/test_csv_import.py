"""CSV validation, controlled column mapping, PII scan aggregation and preview masking (Task 04). No database."""

from datetime import datetime
from pathlib import Path
from decimal import Decimal

import pytest
from sqlalchemy import CheckConstraint

from app.models.datasets import IMPORT_RESOURCES
from app.privacy.catalog import CATALOG
from app.privacy.strategies import FULL_MASK
from app.services import csv_import as ci

CUSTOMER_HEADER = "customer_ref,full_name,phone,email,account_number,card_number,balance,segment,risk_level"
CUSTOMER_ROW = "CUS-9001,Ravi Kumar,+91 98765 43210,ravi.kumar@example.test,123456789012,4111111111111111,1500.50,retail,low"
RAW_VALUES = ["Ravi", "Kumar", "98765", "43210", "ravi.kumar", "123456789012", "4111111111111111", "1500.50"]


def csv_bytes(*lines: str) -> bytes:
    return ("\r\n".join(lines) + "\r\n").encode("utf-8")


def parse(resource: str, *lines: str, max_rows: int = 100) -> ci.ParsedCsv:
    return ci.parse_csv(csv_bytes(*lines), ci.IMPORT_SPECS[resource], max_rows=max_rows)


def codes(parsed: ci.ParsedCsv) -> list[tuple[int | None, str | None, str]]:
    return [(p.row, p.column, p.code) for p in parsed.problems]


def rejected(resource: str, data: bytes) -> ci.Problem:
    with pytest.raises(ci.CsvRejected) as exc:
        ci.parse_csv(data, ci.IMPORT_SPECS[resource], max_rows=100)
    return exc.value.problem


# ======================================================================== controlled mapping


def test_import_targets_are_exactly_the_catalog_resources():
    app_resources = {r for r in CATALOG if not r.startswith('src_')}  # Task 09: src_* are read-only source datasets
    assert set(ci.IMPORT_SPECS) == set(IMPORT_RESOURCES) == app_resources


@pytest.mark.parametrize("resource", sorted(ci.IMPORT_SPECS))
def test_importable_columns_are_the_catalog_fields_minus_id(resource):
    assert set(ci.IMPORT_SPECS[resource].columns) == set(CATALOG[resource]) - {"id"}


def test_limits_mirror_every_value_check_constraint():
    # Every CHECK on a business table that restricts a value has an import rule, so a file cannot pass
    # validation and then fail on a constraint the validator did not know about.
    checked = 0
    for resource, spec in ci.IMPORT_SPECS.items():
        for c in spec.table.constraints:
            if isinstance(c, CheckConstraint) and "IN (" not in str(c.sqltext) and " IN " not in str(c.sqltext):
                column = next(name for name in spec.columns if name in str(c.sqltext))
                assert (resource, column) in ci._LIMITS, (resource, c.name)
                checked += 1
    assert checked == 8  # balance, amount, principal, interest rate, term, credit score; Task 07: account balance, risk score


def test_every_staff_reference_has_an_eligibility_rule():
    staff = {(r, c.name): c.staff_roles for r, s in ci.IMPORT_SPECS.items() for c in s.columns.values() if c.references == "users"}
    assert staff == {
        ("support_tickets", "assigned_to_user_id"): ("support",),
        ("loans", "officer_user_id"): ("loan",),
        ("crm_notes", "author_user_id"): ("support",),
        ("kyc_documents", "verified_by_user_id"): ("admin",),
    }
    # The mapping matches the project's synthetic-data definition of these columns (app/seed/synthetic.py).
    source = (Path(__file__).resolve().parents[1] / "app" / "seed" / "synthetic.py").read_text(encoding="utf-8")
    for needle in ('"assigned_to_email": rng.choice(by_role[RoleCode.SUPPORT])', '"officer_email": rng.choice(by_role[RoleCode.LOAN])',
                   '"verified_by_email": rng.choice(by_role[RoleCode.ADMIN])', '"author_email": rng.choice(by_role[RoleCode.SUPPORT])'):  # fmt: skip
        assert needle in source


def test_a_staff_column_without_a_rule_fails_closed(monkeypatch):
    monkeypatch.setattr(ci, "STAFF_ROLES", {})
    with pytest.raises(TypeError, match="no staff-role rule"):
        ci._import_spec(ci.SupportTicket.__table__)


def test_foreign_keys_and_unique_columns_come_from_the_model():
    tx = ci.IMPORT_SPECS["transactions"].columns
    assert tx["customer_id"].references == "customers" and tx["txn_ref"].unique
    assert ci.IMPORT_SPECS["support_tickets"].columns["assigned_to_user_id"].references == "users"
    assert not tx["currency"].required and tx["currency"].has_default  # server default 'INR'


# ======================================================================== whole-file checks


def test_valid_file_is_parsed_into_canonical_text():
    parsed = parse("customers", CUSTOMER_HEADER, CUSTOMER_ROW)
    assert parsed.valid and parsed.row_count == 1 and parsed.columns == CUSTOMER_HEADER.split(",")
    _, row = parsed.rows[0]
    assert row["balance"] == "1500.50" and row["segment"] == "retail"


def test_bom_upper_case_headers_and_blank_rows_are_accepted():
    data = b"\xef\xbb\xbf" + csv_bytes(CUSTOMER_HEADER.upper(), CUSTOMER_ROW.replace("retail", "RETAIL"), ",,,,,,,,", "")
    parsed = ci.parse_csv(data, ci.IMPORT_SPECS["customers"], max_rows=10)
    assert parsed.valid and parsed.row_count == 1 and parsed.rows[0][1]["segment"] == "retail"


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"", "empty_file"),
        (b"  \r\n ", "empty_file"),
        (b"PK\x03\x04\x14\x00\x06\x00", "binary_content"),  # an .xlsx renamed to .csv
        ("customer_ref\r\nCUS-1\xe9\r\n".encode("latin-1"), "invalid_encoding"),
        (csv_bytes(CUSTOMER_HEADER), "no_data_rows"),
        (csv_bytes(",,", CUSTOMER_ROW), "missing_header"),
        (csv_bytes(CUSTOMER_HEADER, 'CUS-1,"unclosed,+91 9,a@b.test,1,,1,retail,low'), "malformed_csv"),
    ],
)
def test_malformed_files_are_rejected_safely(data, code):
    assert rejected("customers", data).code == code


def test_unknown_header_is_rejected_without_echoing_it():
    p = rejected("customers", csv_bytes(CUSTOMER_HEADER + ",ravi.kumar@example.test", CUSTOMER_ROW + ",x"))
    assert (p.code, p.column) == ("unknown_column", "#10")


def test_header_cannot_target_columns_outside_the_allowlist():
    # id, timestamps and SQL-looking names are not importable columns.
    for extra in ("id", "created_at", "updated_at", "balance`; DROP TABLE users; --", "users.password_hash"):
        assert rejected("customers", csv_bytes(f"{CUSTOMER_HEADER},{extra}", CUSTOMER_ROW + ",1")).code == "unknown_column"


def test_duplicate_and_missing_required_columns():
    assert rejected("customers", csv_bytes(CUSTOMER_HEADER + ",email", CUSTOMER_ROW + ",x@y.test")).code == "duplicate_column"
    p = rejected("customers", csv_bytes("customer_ref,full_name", "CUS-1,Ravi"))
    assert (p.code, p.column) == ("missing_required_column", "phone")


def test_too_many_columns():
    header = ",".join(f"c{i}" for i in range(ci.MAX_COLUMNS + 1))
    assert rejected("customers", csv_bytes(header, header)).code == "too_many_columns"


def test_row_limit_and_field_count():
    rows = [CUSTOMER_ROW.replace("CUS-9001", f"CUS-90{i:02}") for i in range(3)]
    assert ("too_many_rows" in [c for _, _, c in codes(parse("customers", CUSTOMER_HEADER, *rows, max_rows=2))])
    parsed = parse("customers", CUSTOMER_HEADER, CUSTOMER_ROW + ",extra")
    assert codes(parsed) == [(1, None, "wrong_field_count")]


# ======================================================================== cell checks


def _customer(**overrides: str) -> str:
    values = dict(zip(CUSTOMER_HEADER.split(","), CUSTOMER_ROW.split(","), strict=True)) | overrides
    return ",".join(values.values())


@pytest.mark.parametrize(
    ("overrides", "column", "code"),
    [
        ({"segment": "gold"}, "segment", "invalid_choice"),
        ({"balance": "-1"}, "balance", "out_of_range"),
        ({"balance": "1.234"}, "balance", "too_many_decimals"),
        ({"balance": "1e5"}, "balance", "invalid_decimal"),
        ({"balance": "10000000000000"}, "balance", "out_of_range"),
        ({"full_name": ""}, "full_name", "required"),
        ({"customer_ref": "C" * 21}, "customer_ref", "too_long"),
        ({"full_name": "=HYPERLINK(\"http://evil\")"}, "full_name", "formula_like_value"),
        ({"full_name": "@SUM(A1)"}, "full_name", "formula_like_value"),
        ({"full_name": "+HYPERLINK(\"http://evil\")"}, "full_name", "formula_like_value"),
        ({"full_name": "-2+3+cmd|' /C calc'!A0"}, "full_name", "formula_like_value"),
        ({"customer_ref": "CUS-9001​"}, "customer_ref", "control_characters"),  # zero-width lookalike
        ({"full_name": "Ravi﻿Kumar"}, "full_name", "control_characters"),
        ({"full_name": "Ravi\x07Kumar"}, "full_name", "control_characters"),
        ({"full_name": "Ravi‮Kumar"}, "full_name", "control_characters"),
        ({"full_name": '"Ravi\nKumar"'}, "full_name", "line_break_not_allowed"),
    ],
)
def test_cell_problems_name_row_column_and_code(overrides, column, code):
    assert codes(parse("customers", CUSTOMER_HEADER, _customer(**overrides))) == [(1, column, code)]


@pytest.mark.parametrize(
    ("resource", "header", "row", "expected"),
    [
        ("transactions", "txn_ref,customer_id,txn_type,channel,amount,status,occurred_at",
         "T-1,1,debit,upi,0,completed,2026-10-01 09:00", ("amount", "out_of_range")),
        ("transactions", "txn_ref,customer_id,txn_type,channel,amount,status,occurred_at",
         "T-1,0,debit,upi,5,completed,2026-10-01 09:00", ("customer_id", "out_of_range")),
        ("transactions", "txn_ref,customer_id,txn_type,channel,amount,status,occurred_at",
         "T-1,1,debit,upi,5,completed,yesterday", ("occurred_at", "invalid_datetime")),
        ("transactions", "txn_ref,customer_id,txn_type,channel,amount,currency,status,occurred_at",
         "T-1,1,debit,upi,5,inr,completed,2026-10-01", ("currency", "invalid_format")),
        ("transactions", "txn_ref,customer_id,txn_type,channel,amount,is_flagged,status,occurred_at",
         "T-1,1,debit,upi,5,maybe,completed,2026-10-01", ("is_flagged", "invalid_boolean")),
        ("loans", "loan_ref,customer_id,loan_type,principal_amount,interest_rate,term_months,annual_income,status,applied_at",
         "L-1,1,home,100,60.01,12,1,applied,2026-10-01", ("interest_rate", "out_of_range")),
        ("loans", "loan_ref,customer_id,loan_type,principal_amount,interest_rate,term_months,annual_income,status,applied_at",
         "L-1,1,home,100,8,481,1,applied,2026-10-01", ("term_months", "out_of_range")),
        ("loans", "loan_ref,customer_id,loan_type,principal_amount,interest_rate,term_months,annual_income,credit_score,status,applied_at",
         "L-1,1,home,100,8,12,1,299,applied,2026-10-01", ("credit_score", "out_of_range")),
        ("loans", "loan_ref,customer_id,loan_type,principal_amount,interest_rate,term_months,annual_income,status,applied_at",
         "L-1,1,home,100,8,1.5,1,applied,2026-10-01", ("term_months", "invalid_integer")),
    ],
)  # fmt: skip
def test_types_ranges_and_check_constraints(resource, header, row, expected):
    assert [(c, code) for _, c, code in codes(parse(resource, header, row))] == [expected]


def test_phone_and_signed_numbers_are_not_mistaken_for_formulas():
    parsed = parse("customers", CUSTOMER_HEADER, _customer(phone="+91 (98765) 43-210"))
    assert parsed.valid
    nfc = ci.convert(ci.IMPORT_SPECS["customers"].columns["full_name"], "José")  # decomposed accent
    assert nfc == "José"


def test_free_text_may_span_lines_and_datetimes_become_utc():
    parsed = parse("crm_notes", "customer_id,note_text", '1,"Called the customer.\nWill follow up."')
    assert parsed.valid and "\n" in parsed.rows[0][1]["note_text"]
    spec = ci.IMPORT_SPECS["transactions"].columns["occurred_at"]
    assert ci.convert(spec, "2026-10-01T14:30:00+05:30") == datetime(2026, 10, 1, 9, 0, 0)


def test_unique_columns_are_unique_within_the_file_ignoring_case():
    parsed = parse("customers", CUSTOMER_HEADER, CUSTOMER_ROW, _customer(customer_ref="cus-9001"))
    assert codes(parsed) == [(2, "customer_ref", "duplicate_in_file")]


def test_problems_never_contain_cell_values():
    rows = [_customer(segment="gold", balance="-1"), _customer(customer_ref="CUS-9002", full_name="=x"), CUSTOMER_ROW + ",z"]
    parsed = parse("customers", CUSTOMER_HEADER, *rows)
    text = repr(parsed.problems) + repr([p.as_dict() for p in parsed.problems])
    assert parsed.total_problems == 4
    assert not [v for v in RAW_VALUES + ["gold", "=x"] if v in text]


def test_problem_list_is_capped_but_counted():
    rows = [_customer(customer_ref=f"CUS-{i:05}", segment="gold") for i in range(ci.MAX_REPORTED_PROBLEMS + 10)]
    parsed = parse("customers", CUSTOMER_HEADER, *rows)
    assert len(parsed.problems) == ci.MAX_REPORTED_PROBLEMS and parsed.total_problems == ci.MAX_REPORTED_PROBLEMS + 10


def test_convert_row_leaves_server_defaults_to_the_database_and_refuses_unknown_columns():
    spec = ci.IMPORT_SPECS["transactions"]
    payload = {"txn_ref": "T-1", "customer_id": "1", "txn_type": "debit", "channel": "upi", "amount": "5.00",
               "currency": None, "is_flagged": None, "status": "completed", "occurred_at": "2026-10-01 09:00:00"}  # fmt: skip
    values = ci.convert_row(spec, payload)
    assert "currency" not in values and "is_flagged" not in values and values["amount"] == Decimal("5.00")
    with pytest.raises(ci.CellError):
        ci.convert_row(spec, payload | {"id": "7"})


# ======================================================================== PII scan and preview


def test_scan_reports_schema_classified_columns_with_counts_and_no_values():
    rows = [r for _, r in parse("customers", CUSTOMER_HEADER, CUSTOMER_ROW, _customer(customer_ref="CUS-9002", card_number="")).rows]
    findings = {(f.column, f.category, f.match_type): f for f in ci.scan_rows("customers", rows)}
    assert findings[("email", "email", "schema")].rows_affected == 2
    assert findings[("card_number", "account_number", "schema")].rows_affected == 1  # empty cell: no value, no finding
    assert ("segment", "personal_data", "schema") not in findings  # not classified as personal data
    assert not [v for v in RAW_VALUES if v in repr(findings)]


def test_scan_finds_identifiers_inside_free_text_and_flags_ambiguous_ones():
    header = "ticket_ref,customer_id,subject,description,status,priority"
    row = 'TKT-1,1,Card,"Mail meera@example.test or call +91 99887 76655; account 123456789",open,high'
    findings = {(f.column, f.category, f.match_type): f for f in ci.scan_rows("support_tickets", [r for _, r in parse("support_tickets", header, row).rows])}
    assert findings[("description", "email", "pattern")].occurrences == 1
    assert findings[("description", "phone", "pattern")].occurrences == 1
    assert findings[("description", "account_number", "pattern")].requires_review  # a bare digit run is a guess
    assert ("description", "personal_data", "schema") in findings  # the column itself is classified


def test_scan_is_pattern_based_and_does_not_find_names():
    # Detector limitation (documented): personal names in free text have no fixed shape and are NOT found.
    header = "customer_id,note_text"
    findings = ci.scan_rows("crm_notes", [r for _, r in parse("crm_notes", header, "1,Spoke with Ravi Kumar about the loan").rows])
    assert {f.match_type for f in findings} == {"schema"}  # only the column classification, no content finding


def test_preview_masks_personal_data_and_sanitises_text():
    rows = [r for _, r in parse("customers", CUSTOMER_HEADER, CUSTOMER_ROW).rows]
    (shown,) = ci.preview("customers", CUSTOMER_HEADER.split(","), rows)
    assert shown["full_name"] == shown["email"] == shown["card_number"] == shown["balance"] == FULL_MASK
    assert shown["segment"] == "retail" and shown["customer_ref"] == "CUS-9001"
    note = [r for _, r in parse("crm_notes", "customer_id,note_text", "1,Ravi Kumar ravi.kumar@example.test").rows]
    assert ci.preview("crm_notes", ["customer_id", "note_text"], note)[0]["note_text"] == FULL_MASK  # HIGH sensitivity
    # Classified text is masked outright: the detector would miss names (review finding).
    assert ci.preview_value("support_tickets", "description", "Meera Iyer called") == FULL_MASK
    assert ci.preview_value("transactions", "counterparty", "Meera Iyer") == FULL_MASK
    subject = ci.preview_value("support_tickets", "subject", "Call +91 98765 43210 please")  # unclassified text
    assert "98765" not in subject and "[PHONE]" in subject


def test_content_digest_ignores_encoding_details_but_not_content():
    lines = [CUSTOMER_HEADER, CUSTOMER_ROW, _customer(customer_ref="CUS-9002")]
    spec = ci.IMPORT_SPECS["customers"]
    crlf = ci.parse_csv(csv_bytes(*lines), spec, max_rows=10)
    variants = [
        b"\xef\xbb\xbf" + "\n".join(lines).encode(),  # BOM, LF, no final newline
        csv_bytes(lines[0], lines[2], lines[1]),  # rows reordered
        csv_bytes(*lines).replace(b"retail", b"RETAIL"),  # canonicalised enum case
    ]
    for data in variants:
        assert ci.content_digest(ci.parse_csv(data, spec, max_rows=10).rows) == ci.content_digest(crlf.rows)
    other = ci.parse_csv(csv_bytes(lines[0], lines[1]), spec, max_rows=10)
    assert ci.content_digest(other.rows) != ci.content_digest(crlf.rows)


def test_preview_is_limited_to_a_few_rows():
    rows = [{"customer_id": "1", "note_text": "x"}] * 20
    assert len(ci.preview("crm_notes", ["customer_id", "note_text"], rows)) == ci.PREVIEW_ROWS


# ---- header problems by exact name; compatible spellings (Task 10)

B1_HEADER = ("customer_id,cust_nm,gender,dob_dt,mob_no,emailid,addr_line1,addr_line2,city,state,pincode,pita_nm,alt_mob,"
             "occupation,segment,risk_cat,home_branch,customer_since,preferred_lang,last_login_ts")  # fmt: skip


def test_every_header_problem_is_reported_by_its_exact_name():
    with pytest.raises(ci.CsvRejected) as exc:
        ci.parse_csv(csv_bytes(B1_HEADER, ",".join(["x"] * 20)), ci.IMPORT_SPECS["customers"], max_rows=10)
    got = [(p.code, p.column) for p in exc.value.problems]
    unknown = [c for c in B1_HEADER.split(",") if c != "segment"]  # segment IS a target column
    assert got == [("unknown_column", c) for c in unknown] + [
        ("missing_required_column", c) for c in ("customer_ref", "full_name", "phone", "email", "account_number", "balance", "risk_level")
    ]
    assert exc.value.problem == exc.value.problems[0]  # existing callers still get the first problem


@pytest.mark.parametrize("header", ["ravi.kumar@example.test", "+91 98765 43210", "Ravi Kumar", "4111111111111111", "x;DROP TABLE users"])
def test_a_header_that_may_be_data_is_still_never_echoed(header):
    with pytest.raises(ci.CsvRejected) as exc:
        ci.parse_csv(csv_bytes(f"{CUSTOMER_HEADER},{header}", CUSTOMER_ROW + ",x"), ci.IMPORT_SPECS["customers"], max_rows=10)
    assert [(p.code, p.column) for p in exc.value.problems] == [("unknown_column", "#10")]


def test_compatible_spellings_of_the_same_column_are_accepted():
    header = "Customer Ref,FULL-NAME, phone ,Email,account_number,Card Number,balance,segment,Risk-Level"
    parsed = ci.parse_csv(csv_bytes(header, CUSTOMER_ROW), ci.IMPORT_SPECS["customers"], max_rows=10)
    assert parsed.columns == ["customer_ref", "full_name", "phone", "email", "account_number", "card_number", "balance", "segment", "risk_level"]
    assert parsed.total_problems == 0 and len(parsed.rows) == 1


# ---- PII review target: any well-formed CSV (Task 10)


def test_review_keeps_every_column_and_row_and_scans_values():
    rows = ["CIF-1,Asha Verma,+91 98765 43210,asha@example.test,Retail", "CIF-2,Ravi Rao,,,Salaried"]
    parsed = ci.parse_review_csv(csv_bytes("customer_id,Cust Name,mob_no,emailid,segment", *rows), max_rows=10)
    assert parsed.columns == ["customer_id", "Cust Name", "mob_no", "emailid", "segment"]  # kept as written
    assert parsed.total_problems == 0 and [r for _, r in parsed.rows][0]["Cust Name"] == "Asha Verma"
    assert [r for _, r in parsed.rows][1]["mob_no"] is None  # an empty cell is NULL, not dropped
    found = {(f.column, f.category) for f in ci.scan_review_rows(r for _, r in parsed.rows)}
    assert found == {("mob_no", "phone"), ("emailid", "email")}  # pattern-based: the name column is NOT detected
    preview = ci.preview_review(parsed.columns, (r for _, r in parsed.rows))
    assert all(v in (None, ci.FULL_MASK) for row in preview for v in row.values())  # nothing unmasked in the preview


@pytest.mark.parametrize(("data", "code"), [
    (csv_bytes("ravi@example.test,+91 98765 43210", "a,b"), "header_contains_data"),  # header-less file: never stored
    (csv_bytes("name,Name", "a,b"), "duplicate_column"),
    (csv_bytes("a,,c", "1,2,3"), "empty_column_name"),
    (csv_bytes("a,b", "=HYPERLINK(1),x"), None),  # row problem below
])  # fmt: skip
def test_review_still_applies_the_safety_rules(data, code):
    if code is None:
        parsed = ci.parse_review_csv(data, max_rows=10)
        assert [(p.row, p.code) for p in parsed.problems] == [(1, "formula_like_value")] and not parsed.valid
        return
    with pytest.raises(ci.CsvRejected) as exc:
        ci.parse_review_csv(data, max_rows=10)
    assert exc.value.problem.code == code
    assert "ravi@example.test" not in str([p.as_dict() for p in exc.value.problems])


# ---------------------------------------------------------------------------------------- imported source datasets (Task 10)

B1_ROW = "CIF-1,Test Person,M,1990-01-01,+91 90000 00001,t1@example.test,1 Road,,Pune,MH,411001,Parent,,Engineer,Salaried,LOW,BR001,2020-01-01,en,2026-10-01 10:00:00"
CARDS_HEADER = "CARD_REF,CUSTOMER_ID,LINKED_ACCT,CARD_NO,CARD_NETWORK,CARD_TYPE,CARD_VARIANT,NAME_ON_CARD,EXP_MM,EXP_YYYY,CREDIT_LIMIT,OUTSTANDING_AMT,CARD_STATUS,ISSUED_ON"


def test_source_resources_mirror_the_catalog_and_the_migration():
    from importlib import util

    from app.models.datasets import SOURCE_RESOURCES
    from app.privacy.source_catalog import SOURCE_TABLES

    assert SOURCE_RESOURCES == tuple(t.resource for t in SOURCE_TABLES.values())
    path = Path(__file__).parents[1] / "alembic" / "versions" / "20261031_0011_dataset_source_targets.py"
    spec = util.spec_from_file_location("m0011", path)
    module = util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    assert module.SOURCES == SOURCE_RESOURCES


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (CUSTOMER_HEADER, "customers"),  # a business table: only its columns, all required ones
        ("customer_ref,full_name,phone,email,account_number,balance,segment,risk_level", "customers"),  # optional card_number left out
        (B1_HEADER, "src_customers"),  # exactly the columns of an imported source dataset
        (B1_HEADER.upper().replace("_", " "), "src_customers"),  # compatible spellings
        (CARDS_HEADER, "src_cards"),
        (B1_HEADER.replace(",last_login_ts", ""), "pii_review"),  # one column short: no dataset matches
        (B1_HEADER + ",extra", "pii_review"),
        ("customer_id,customer_id", "pii_review"),
        ("a,,b", "pii_review"),
        ("Ravi Kumar,ravi@example.test", "pii_review"),
    ],
)  # fmt: skip
def test_detect_automatically_picks_the_dataset_the_header_names(header, expected):
    assert ci.detect_resource(csv_bytes(header, "x")) == expected


@pytest.mark.parametrize("data", [b"", b"\x00\x01binary", "naïve".encode("latin-1"), b'"unclosed,quote\r\n'])
def test_detect_automatically_falls_back_to_the_review_for_unreadable_files(data):
    assert ci.detect_resource(data) == "pii_review"  # the review parser then reports the real problem


def test_a_source_dataset_file_is_validated_against_exactly_its_columns():
    ok = ci.parse_source_csv(csv_bytes(B1_HEADER, B1_ROW), "src_customers", max_rows=10)
    assert ok.valid and ok.columns == B1_HEADER.split(",") and ok.rows[0][1]["cust_nm"] == "Test Person"
    assert ok.rows[0][1]["addr_line2"] is None  # empty cells are allowed
    cards = ci.parse_source_csv(csv_bytes(CARDS_HEADER, ",".join(["x"] * 14)), "src_cards", max_rows=10)
    assert cards.valid and cards.columns[0] == "card_ref"  # field names of the catalog (lower case)
    with pytest.raises(ci.CsvRejected) as exc:
        ci.parse_source_csv(csv_bytes(B1_HEADER.replace("cust_nm", "customer_name").replace(",last_login_ts", "")), "src_customers", max_rows=10)
    assert [(p.column, p.code) for p in exc.value.problems] == [
        ("customer_name", "unknown_column"), ("cust_nm", "missing_required_column"), ("last_login_ts", "missing_required_column")]
    with pytest.raises(ValueError):
        ci.parse_source_csv(csv_bytes(B1_HEADER, B1_ROW), "customers", max_rows=10)  # only the nine source datasets


def test_a_source_dataset_file_still_follows_the_safety_rules():
    bad = B1_ROW.replace("Engineer", "=HYPERLINK(1)")
    parsed = ci.parse_source_csv(csv_bytes(B1_HEADER, B1_ROW, bad), "src_customers", max_rows=10)
    assert codes(parsed) == [(2, "occupation", "formula_like_value")]


def test_a_source_dataset_is_scanned_and_previewed_with_its_column_classification():
    parsed = ci.parse_source_csv(csv_bytes(B1_HEADER, B1_ROW), "src_customers", max_rows=10)
    findings = {(f.column, f.category) for f in ci.scan_rows("src_customers", (r for _, r in parsed.rows))}
    assert {("mob_no", "phone"), ("emailid", "email")} <= findings and any(c == "cust_nm" for c, _ in findings)
    preview = ci.preview("src_customers", parsed.columns, (r for _, r in parsed.rows))[0]
    assert preview["cust_nm"] == preview["mob_no"] == preview["dob_dt"] == FULL_MASK  # personal data masked
    assert preview["segment"] == "Salaried" and preview["state"] == "MH"  # not personal data
