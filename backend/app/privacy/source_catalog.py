"""The nine imported source-dataset tables (B1 Smart Data Masking PII v1.0) as privacy resources.

Each table becomes the privacy resource ``src_<table>`` with one field per known column (field name = the column name in
lower case; the real column name is kept for display). Every column is classified here (kind + sensitivity), so the
privacy engine can validate masking strategies; a column found in the database but NOT listed here is unclassified and
therefore denied (default deny). These tables have no foreign keys to the application's tables and are read-only here.

Access gates reuse the EXISTING dataset permissions (no new permission for any role):

* a role needs the listed read permission (e.g. ``customers:read`` for ``src_customers``) AND a record scope;
* administrators, analysts, fraud investigators and loan officers get all rows of a dataset they hold the gate for;
* customer support agents get NO record scope: their scope is "customers assigned to me", which cannot be applied to
  these tables (their customer ids are not the application's customers), so the safe answer is "no rows".

Fields still need explicit policy rules (Policy Studio) for every role: with no rule everything is denied.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.auth.permissions import Permission as P
from app.models.enums import RoleCode

PREFIX = "src_"
SCOPED_ROLES = frozenset({RoleCode.ADMIN, RoleCode.ANALYST, RoleCode.FRAUD, RoleCode.LOAN})

# (kind, sensitivity) per column; kinds are app.privacy.catalog.FieldKind values, sensitivities Sensitivity values.
H, M, L, N = "high", "medium", "low", None


@dataclass(frozen=True)
class SourceTable:
    name: str
    label: str
    gate: P
    columns: dict[str, tuple[str, str | None]]

    @property
    def resource(self) -> str:
        return PREFIX + self.name


SOURCE_TABLES: dict[str, SourceTable] = {t.name: t for t in (
    SourceTable("branches", "Branches", P.ACCOUNTS_READ, {
        "branch_code": ("code", N), "ifsc": ("code", N), "branch_nm": ("text", N), "addr": ("text", N), "city": ("text", N),
        "state": ("text", N), "pincode": ("code", N), "branch_phone": ("phone", N), "branch_email": ("email", N),
        "region": ("code", N), "opened_on": ("datetime", N),
    }),
    SourceTable("customers", "Customers", P.CUSTOMERS_READ, {
        "customer_id": ("code", L), "cust_nm": ("name", H), "gender": ("code", L), "dob_dt": ("datetime", H),
        "mob_no": ("phone", H), "emailid": ("email", M), "addr_line1": ("text", H), "addr_line2": ("text", H),
        "city": ("text", L), "state": ("text", N), "pincode": ("code", L), "pita_nm": ("name", H), "alt_mob": ("phone", H),
        "occupation": ("text", L), "segment": ("code", N), "risk_cat": ("code", N), "home_branch": ("code", N),
        "customer_since": ("datetime", N), "preferred_lang": ("code", N), "last_login_ts": ("datetime", L),
    }),
    SourceTable("kyc_records", "KYC Records", P.KYC_DOCUMENTS_READ, {
        "kyc_id": ("code", N), "customer_id": ("code", L), "pan_no": ("account", H), "aadhaar_no": ("account", H),
        "ovd_type": ("code", N), "kyc_status": ("code", N), "kyc_mode": ("code", N), "verified_on": ("datetime", N),
        "verified_by": ("text", L), "next_review_dt": ("datetime", N), "kyc_meta": ("free_text", M),
    }),
    SourceTable("international_customers", "International Customers", P.CUSTOMERS_READ, {
        "customer_id": ("code", L), "ssn": ("account", H), "us_addr": ("text", H), "us_city": ("text", L),
        "us_state": ("code", N), "us_zip": ("code", L), "us_phone": ("phone", H), "residency_status": ("code", N),
        "fatca_flag": ("flag", N), "tax_form": ("code", N), "tin_country": ("code", N), "fatca_reported_on": ("datetime", N),
    }),
    SourceTable("accounts", "Accounts", P.ACCOUNTS_READ, {
        "account_no": ("account", H), "customer_id": ("code", L), "branch_code": ("code", N), "ifsc": ("code", N),
        "acct_type": ("code", N), "curr_bal": ("number", L), "open_dt": ("datetime", N), "acct_status": ("code", N),
        "nominee_nm": ("name", H), "nominee_rel": ("code", L), "od_limit_inr": ("number", N), "int_rate_pct": ("number", N),
        "extra_info": ("free_text", M), "last_txn_dt": ("datetime", N),
    }),
    SourceTable("cards", "Cards", P.ACCOUNTS_READ, {
        "CARD_REF": ("code", N), "CUSTOMER_ID": ("code", L), "LINKED_ACCT": ("account", H), "CARD_NO": ("account", H),
        "CARD_NETWORK": ("code", N), "CARD_TYPE": ("code", N), "CARD_VARIANT": ("code", N), "NAME_ON_CARD": ("name", H),
        "EXP_MM": ("number", M), "EXP_YYYY": ("number", M), "CREDIT_LIMIT": ("number", L), "OUTSTANDING_AMT": ("number", L),
        "CARD_STATUS": ("code", N), "ISSUED_ON": ("datetime", N),
    }),
    SourceTable("transactions", "Transactions", P.TRANSACTIONS_READ, {
        "txn_id": ("code", N), "account_no": ("account", H), "txn_ts": ("datetime", N), "amount_inr": ("number", N),
        "dr_cr": ("code", N), "channel": ("code", N), "counterparty": ("text", L), "narration": ("free_text", M),
        "ref_no": ("code", L), "rrn": ("code", L), "bal_after": ("number", L), "txn_status": ("code", N),
    }),
    SourceTable("support_tickets", "Support Tickets", P.SUPPORT_TICKETS_READ, {
        "ticket_id": ("code", N), "customer_id": ("code", L), "created_ts": ("datetime", N), "channel": ("code", N),
        "category": ("code", N), "priority": ("code", N), "ticket_text": ("free_text", M), "notes": ("free_text", M),
        "status": ("code", N), "resolved_ts": ("datetime", N), "assigned_to": ("text", L),
    }),
    SourceTable("loan_applications", "Loan Applications", P.LOANS_READ, {
        "app_id": ("code", N), "customer_id": ("code", L), "loan_type": ("code", N), "applied_on": ("datetime", N),
        "amt_requested_inr": ("number", N), "tenure_mths": ("number", N), "declared_income_inr": ("number", M),
        "employer_nm": ("text", L), "emp_type": ("code", N), "credit_score": ("number", M), "decision": ("code", N),
        "sanctioned_amt_inr": ("number", N), "roi_pct": ("number", N), "col_7": ("text", M), "remarks": ("free_text", M),
    }),
)}  # fmt: skip
BY_RESOURCE: dict[str, SourceTable] = {t.resource: t for t in SOURCE_TABLES.values()}


def field_of(column: str) -> str:
    return column.lower()
