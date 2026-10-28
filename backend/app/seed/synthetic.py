"""Deterministic synthetic dataset for NISHJAY. Every person, number and event is FICTIONAL.

Pure Python, no database access, so it can be unit-tested. The same ``seed`` always produces the
same rows. Rows reference each other by business keys (customer_ref, staff email); the loader
resolves those to database ids.

Safety choices for identifiers that look real:
- Emails use the reserved ``example.test`` domain (customers) and ``nishjay.demo`` (staff, matching the frontend).
- Card numbers use the ``400000`` test prefix and pass Luhn (so a future PII scanner can detect them).
- Aadhaar-format numbers deliberately FAIL the Verhoeff checksum, so they cannot be valid Aadhaar numbers.
- PAN-format values use 'Z' as the 4th character, which is not an assigned holder-type code.
- Phone numbers are random +91 mobiles and are NOT checked against allocation. Never use them for contact.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.models.enums import (
    CustomerSegment,
    KycDocumentType,
    KycStatus,
    LoanStatus,
    LoanType,
    RiskLevel,
    RoleCode,
    TicketPriority,
    TicketStatus,
    TransactionChannel,
    TransactionStatus,
    TransactionType,
)

ANCHOR = datetime(2026, 10, 27, 12, 0, 0)  # fixed "now" so output is reproducible
DEFAULT_CUSTOMERS = 150
MIN_CUSTOMERS = 8
MAX_CUSTOMERS = 2000

Row = dict[str, Any]

# --- the 8 customers already shown by the frontend (src/data/mock.ts), kept identical ---
FRONTEND_CUSTOMERS: list[Row] = [
    {"customer_ref": "CUS-1001", "full_name": "Ravi Kumar", "phone": "+91 98765 43210", "email": "ravi.kumar@example.test", "account_number": "1234567890", "card_number": "4111222233334444", "balance": Decimal("184250.00"), "segment": "premium", "risk_level": "low"},
    {"customer_ref": "CUS-1002", "full_name": "Meera Iyer", "phone": "+91 90000 11122", "email": "meera.iyer@example.test", "account_number": "2234567891", "card_number": "5500123412341234", "balance": Decimal("62300.00"), "segment": "retail", "risk_level": "medium"},
    {"customer_ref": "CUS-1003", "full_name": "Arjun Reddy", "phone": "+91 91234 56780", "email": "arjun.reddy@example.test", "account_number": "3234567892", "card_number": "4000123498761234", "balance": Decimal("51200.00"), "segment": "retail", "risk_level": "high"},
    {"customer_ref": "CUS-1004", "full_name": "Kavya Nair", "phone": "+91 99887 76655", "email": "kavya.nair@example.test", "account_number": "4234567893", "card_number": "4111987612345678", "balance": Decimal("940100.00"), "segment": "premium", "risk_level": "low"},
    {"customer_ref": "CUS-1005", "full_name": "Sanjay Patel", "phone": "+91 98123 45678", "email": "sanjay.patel@example.test", "account_number": "5234567894", "card_number": "5500987654321098", "balance": Decimal("27800.00"), "segment": "sme", "risk_level": "medium"},
    {"customer_ref": "CUS-1006", "full_name": "Divya Menon", "phone": "+91 97000 88999", "email": "divya.menon@example.test", "account_number": "6234567895", "card_number": "4000555566667777", "balance": Decimal("73900.00"), "segment": "retail", "risk_level": "low"},
    {"customer_ref": "CUS-1007", "full_name": "Imran Sheikh", "phone": "+91 96543 21098", "email": "imran.sheikh@example.test", "account_number": "7234567896", "card_number": "4111000011112222", "balance": Decimal("305600.00"), "segment": "sme", "risk_level": "high"},
    # Intentional duplicate-looking test record. Never silently de-duplicated.
    {"customer_ref": "CUS-1007-T", "full_name": "Imran Sheikh", "phone": "+91 96543 21098", "email": "imran.sheikh@example.test", "account_number": "7234567896", "card_number": "4111000011112222", "balance": Decimal("305600.00"), "segment": "sme", "risk_level": "high"},
]

ROLE_ROWS: list[Row] = [
    {"code": RoleCode.ADMIN.value, "name": "Administrator", "description": "Privacy controls, policies, scanner, audit and approvals."},
    {"code": RoleCode.SUPPORT.value, "name": "Customer Support Agent", "description": "CRM, tickets, masked profiles, free-text PII masking."},
    {"code": RoleCode.ANALYST.value, "name": "Data Analyst", "description": "Natural-language queries on masked data, inference firewall."},
    {"code": RoleCode.FRAUD.value, "name": "Fraud Investigator", "description": "Cases, suspicious transactions, timelines, linked customers."},
    {"code": RoleCode.LOAN.value, "name": "Loan / Credit Officer", "description": "Applications, repayment history, masked identifiers."},
    {"code": RoleCode.COMPLIANCE.value, "name": "Compliance Officer", "description": "KYC queues, policy violations, audit trails, reports."},
    {"code": RoleCode.DBA.value, "name": "Database Administrator", "description": "MySQL health, schema metadata, diagnostics."},
]

STAFF: list[tuple[str, str, str]] = [  # (email, full_name, role)
    ("admin@nishjay.demo", "Asha Verma", "admin"),
    ("support@nishjay.demo", "Sunita Rao", "support"),
    ("support2@nishjay.demo", "Kiran Joshi", "support"),
    ("support3@nishjay.demo", "Farhan Qureshi", "support"),
    ("analyst@nishjay.demo", "Neha Kulkarni", "analyst"),
    ("fraud@nishjay.demo", "Pranav Das", "fraud"),
    ("fraud2@nishjay.demo", "Leela Thomas", "fraud"),
    ("loan@nishjay.demo", "Vikram Singh", "loan"),
    ("loan2@nishjay.demo", "Ritu Agarwal", "loan"),
    ("compliance@nishjay.demo", "Gopal Krishnan", "compliance"),
    ("compliance2@nishjay.demo", "Anjali Bose", "compliance"),
    ("dba@nishjay.demo", "Rahul Mehta", "dba"),
]

FIRST = ["Aarav", "Aditi", "Akash", "Ananya", "Anil", "Bhavna", "Chetan", "Deepa", "Dev", "Esha", "Gaurav", "Harini", "Ishaan", "Jaya", "Karan", "Lakshmi", "Manoj", "Nandini", "Nikhil", "Pooja", "Rahul", "Rekha", "Rohan", "Sakshi", "Sameer", "Shreya", "Suresh", "Tanvi", "Uday", "Varun", "Yamini", "Zoya", "Faisal", "Gurpreet", "Joseph", "Mary", "Tenzin", "Ayesha"]
LAST = ["Sharma", "Gupta", "Iyer", "Nair", "Reddy", "Patel", "Menon", "Kumar", "Das", "Singh", "Khan", "Pillai", "Banerjee", "Chatterjee", "Joshi", "Desai", "Rao", "Shetty", "Kapoor", "Mishra", "Fernandes", "D'Souza", "Hegde", "Bhat", "Ali", "Gill", "Naidu", "Varghese"]
COUNTERPARTIES = ["Lotus Grocers", "Metro Fuel Station", "Sunrise Pharmacy", "City Power Board", "Bluewave Telecom", "Greenleaf Cafe", "Northstar Insurance", "Harbour Electronics", "Saffron Restaurant", "Rapid Rail Tickets", "Self transfer", "Salary - Acme Pvt Ltd", "Rent - Landlord", "School Fees - Vidya Trust"]
TICKET_SUBJECTS = ["Unable to log in to mobile banking", "Card blocked after failed PIN attempts", "Dispute on card transaction", "Request to update registered phone number", "Statement not received", "UPI payment debited but not credited", "Query on loan EMI amount", "KYC document re-upload request", "Cheque book request", "Address change request"]

_VERHOEFF_D = [[0,1,2,3,4,5,6,7,8,9],[1,2,3,4,0,6,7,8,9,5],[2,3,4,0,1,7,8,9,5,6],[3,4,0,1,2,8,9,5,6,7],[4,0,1,2,3,9,5,6,7,8],[5,9,8,7,6,0,4,3,2,1],[6,5,9,8,7,1,0,4,3,2],[7,6,5,9,8,2,1,0,4,3],[8,7,6,5,9,3,2,1,0,4],[9,8,7,6,5,4,3,2,1,0]]  # fmt: skip
_VERHOEFF_P = [[0,1,2,3,4,5,6,7,8,9],[1,5,7,6,2,8,3,0,9,4],[5,8,0,3,7,9,6,1,4,2],[8,9,1,6,0,4,3,5,2,7],[9,4,5,3,1,2,6,8,7,0],[4,2,8,6,5,7,3,9,0,1],[2,7,9,3,8,0,6,4,1,5],[7,0,4,6,9,1,3,2,5,8]]  # fmt: skip
_VERHOEFF_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_valid(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def _verhoeff_check_digit(body: str) -> int:
    c = 0
    for i, ch in enumerate(reversed(body)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(i + 1) % 8][int(ch)]]
    return _VERHOEFF_INV[c]


def luhn_valid(number: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(number)):
        d = int(ch)
        if i % 2 == 1:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
    return total % 10 == 0


def _luhn_complete(body: str) -> str:
    for d in "0123456789":
        if luhn_valid(body + d):
            return body + d
    raise AssertionError("unreachable")


@dataclass
class Dataset:
    roles: list[Row] = field(default_factory=list)
    users: list[Row] = field(default_factory=list)
    customers: list[Row] = field(default_factory=list)
    transactions: list[Row] = field(default_factory=list)
    support_tickets: list[Row] = field(default_factory=list)
    loans: list[Row] = field(default_factory=list)
    kyc_documents: list[Row] = field(default_factory=list)
    crm_notes: list[Row] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.__dict__.items()}


def _money(rng: random.Random, lo: int, hi: int) -> Decimal:
    return Decimal(rng.randint(lo * 100, hi * 100)) / 100


def generate(n_customers: int = DEFAULT_CUSTOMERS, seed: int = 2026) -> Dataset:
    if not MIN_CUSTOMERS <= n_customers <= MAX_CUSTOMERS:
        raise ValueError(f"n_customers must be between {MIN_CUSTOMERS} and {MAX_CUSTOMERS}")
    rng = random.Random(seed)
    ds = Dataset()
    ds.roles = [dict(r) for r in ROLE_ROWS]
    ds.users = [
        {"email": e, "full_name": n, "role_code": r, "password_hash": None, "is_active": True} for e, n, r in STAFF
    ]
    by_role = {r: [e for e, _, rr in STAFF if rr == r] for r in RoleCode}

    # Customers: the frontend's 8, then generated ones.
    ds.customers = [dict(c) for c in FRONTEND_CUSTOMERS]
    used_emails = {c["email"] for c in ds.customers}
    for i in range(len(FRONTEND_CUSTOMERS), n_customers):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        local = f"{first}.{last}".lower().replace("'", "")
        email = f"{local}@example.test"
        n = 2
        while email in used_emails:
            email = f"{local}{n}@example.test"
            n += 1
        used_emails.add(email)
        segment = rng.choices(list(CustomerSegment), weights=[70, 18, 12])[0]
        hi = {"retail": 250_000, "premium": 2_500_000, "sme": 1_200_000}[segment.value]
        ds.customers.append(
            {
                "customer_ref": f"CUS-{1001 + i}",
                "full_name": f"{first} {last}",
                "phone": f"+91 {rng.randint(70000, 99999)} {rng.randint(10000, 99999)}",
                "email": email,
                "account_number": f"{rng.randint(10**9, 10**10 - 1)}",
                "card_number": _luhn_complete("400000" + "".join(rng.choice("0123456789") for _ in range(9))),
                "balance": _money(rng, 500, hi),
                "segment": segment.value,
                "risk_level": rng.choices(list(RiskLevel), weights=[65, 25, 10])[0].value,
            }
        )

    txn_n = ticket_n = loan_n = kyc_n = 0
    for c in ds.customers:
        ref = c["customer_ref"]
        # Transactions
        for _ in range(rng.randint(6, 14)):
            txn_n += 1
            ttype = rng.choices(list(TransactionType), weights=[35, 65])[0]
            status = rng.choices(list(TransactionStatus), weights=[90, 4, 4, 2])[0]
            amount = _money(rng, 50, 250_000 if ttype is TransactionType.CREDIT else 60_000)
            ds.transactions.append(
                {
                    "txn_ref": f"TXN-{txn_n:07d}",
                    "customer_ref": ref,
                    "txn_type": ttype.value,
                    "channel": rng.choice(list(TransactionChannel)).value,
                    "amount": amount,
                    "currency": "INR",
                    "counterparty": rng.choice(COUNTERPARTIES),
                    "status": status.value,
                    "is_flagged": c["risk_level"] == "high" and rng.random() < 0.25,
                    "occurred_at": ANCHOR - timedelta(minutes=rng.randint(10, 60 * 24 * 90)),
                }
            )
        # Support tickets (~80% of customers have at most one)
        if rng.random() < 0.8:
            ticket_n += 1
            st = rng.choices(list(TicketStatus), weights=[30, 25, 30, 15])[0]
            created = ANCHOR - timedelta(hours=rng.randint(1, 24 * 60))
            last4 = (c["card_number"] or "0000")[-4:]
            ds.support_tickets.append(
                {
                    "ticket_ref": f"TKT-{2000 + ticket_n}",
                    "customer_ref": ref,
                    "assigned_to_email": rng.choice(by_role[RoleCode.SUPPORT]) if st is not TicketStatus.OPEN else None,
                    "subject": rng.choice(TICKET_SUBJECTS),
                    "description": f"Customer reports an issue with card ending {last4}. Contacted on {c['phone']}.",
                    "status": st.value,
                    "priority": rng.choices(list(TicketPriority), weights=[30, 40, 22, 8])[0].value,
                    "resolved_at": created + timedelta(hours=rng.randint(1, 72))
                    if st in (TicketStatus.RESOLVED, TicketStatus.CLOSED)
                    else None,
                }
            )
        # Loans (~45%)
        if rng.random() < 0.45:
            loan_n += 1
            ls = rng.choice(list(LoanStatus))
            applied = ANCHOR - timedelta(days=rng.randint(1, 365))
            decided = ls not in (LoanStatus.APPLIED, LoanStatus.UNDER_REVIEW)
            ds.loans.append(
                {
                    "loan_ref": f"LN-{30000 + loan_n}",
                    "customer_ref": ref,
                    "officer_email": rng.choice(by_role[RoleCode.LOAN]) if ls is not LoanStatus.APPLIED else None,
                    "loan_type": rng.choice(list(LoanType)).value,
                    "principal_amount": _money(rng, 50_000, 5_000_000),
                    "interest_rate": Decimal(rng.randint(750, 1800)) / 100,
                    "term_months": rng.choice([12, 24, 36, 60, 84, 120, 180, 240]),
                    "annual_income": _money(rng, 240_000, 6_000_000),
                    "credit_score": rng.randint(560, 860) if rng.random() < 0.9 else None,
                    "status": ls.value,
                    "applied_at": applied,
                    "decided_at": applied + timedelta(days=rng.randint(1, 20)) if decided else None,
                }
            )
        # KYC: an Aadhaar-format and (usually) a PAN-format document
        for dtype in [KycDocumentType.AADHAAR] + ([KycDocumentType.PAN] if rng.random() < 0.85 else []):
            kyc_n += 1
            if dtype is KycDocumentType.AADHAAR:
                body = str(rng.randint(2, 9)) + "".join(rng.choice("0123456789") for _ in range(10))
                number = body + str((_verhoeff_check_digit(body) + 1) % 10)  # deliberately invalid checksum
            else:
                letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
                number = (
                    "".join(rng.choice(letters) for _ in range(3)) + "Z" + rng.choice(letters)
                    + "".join(rng.choice("0123456789") for _ in range(4)) + rng.choice(letters)
                )  # fmt: skip
            ks = rng.choices(list(KycStatus), weights=[25, 60, 10, 5])[0]
            submitted = ANCHOR - timedelta(days=rng.randint(1, 400))
            ds.kyc_documents.append(
                {
                    "document_ref": f"KYC-{50000 + kyc_n}",
                    "customer_ref": ref,
                    "document_type": dtype.value,
                    "document_number": number,
                    "status": ks.value,
                    "submitted_at": submitted,
                    "verified_at": submitted + timedelta(days=rng.randint(0, 7)) if ks is KycStatus.VERIFIED else None,
                    "verified_by_email": rng.choice(by_role[RoleCode.COMPLIANCE]) if ks is not KycStatus.PENDING else None,
                    "rejection_reason": "Image unreadable" if ks is KycStatus.REJECTED else None,
                }
            )
        # CRM notes: free text with embedded PII on purpose (future NER-masking demo).
        for _ in range(rng.randint(0, 2)):
            template = rng.choices(
                [
                    "Customer called about a delayed refund. Advised 5-7 working days.",
                    f"Verified identity over phone {c['phone']}; customer requested statement by email {c['email']}.",
                    f"Card ending {(c['card_number'] or '0000')[-4:]} reported lost; replacement initiated.",
                    f"Customer read out full card number {c['card_number']} during the call - should have been masked.",
                ],
                weights=[40, 30, 25, 5],
            )[0]
            ds.crm_notes.append(
                {"customer_ref": ref, "author_email": rng.choice(by_role[RoleCode.SUPPORT]), "note_text": template}
            )
    return ds
