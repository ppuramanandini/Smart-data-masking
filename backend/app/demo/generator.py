"""Deterministic SYNTHETIC BFSI demo dataset (Task 07). Every person, number and event is fictional.

Pure Python (no database access): the same seed always yields the same rows. Rows reference each other by business
keys (customer_ref, txn_ref); the loader resolves them to database ids. Every key carries the ``D`` demo marker
(``CUS-D0001``, ``ACC-D00001``, ``TXN-D000001``, ...) so demo rows can be recognised and never collide with imported
data. Staff columns (assigned agent, loan officer, KYC verifier) are filled by the loader from EXISTING active users
of the right role, or left empty: the generator never creates users.

Identifier safety (same rules as ``app.seed.synthetic``): emails use the reserved ``example.test`` domain; card
numbers use the ``400000`` test prefix and pass Luhn; Aadhaar-format numbers deliberately FAIL Verhoeff; PAN-format
values use ``Z`` as the holder type (not assigned); phone numbers are random and must never be used for contact.

Realism: customers span segments and risk levels; 1-2 accounts each with segment-dependent balances; ~1,500
transactions over 120 days with log-normal amounts, failed / pending / reversed outcomes, a few high-value transfers,
late-night activity and velocity bursts; fraud alerts derived from those anomalies with varied risk scores; loans in
every status; support cases with mixed priorities (some descriptions mention a card or phone number, to show
free-text sanitising).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from app.core.checksums import luhn_complete, verhoeff_check_digit

ANCHOR = datetime(2026, 10, 28, 12, 0, 0)  # fixed "now": reproducible output
SEED = 2026
TARGETS = {"customers": 100, "transactions": 1500, "loans": 100, "fraud_alerts": 50, "support_tickets": 100}
Row = dict[str, Any]

FIRST = ["Aarav", "Aditi", "Akash", "Ananya", "Anil", "Bhavna", "Chetan", "Deepa", "Dev", "Esha", "Gaurav", "Harini", "Ishaan",
         "Jaya", "Karan", "Lakshmi", "Manoj", "Nandini", "Nikhil", "Pooja", "Rahul", "Rekha", "Rohan", "Sakshi", "Sameer",
         "Shreya", "Suresh", "Tanvi", "Uday", "Varun", "Yamini", "Zoya", "Faisal", "Gurpreet", "Joseph", "Mary", "Tenzin", "Ayesha"]  # fmt: skip
LAST = ["Sharma", "Gupta", "Iyer", "Nair", "Reddy", "Patel", "Menon", "Kumar", "Das", "Singh", "Khan", "Pillai", "Banerjee",
        "Chatterjee", "Joshi", "Desai", "Rao", "Shetty", "Kapoor", "Mishra", "Fernandes", "Hegde", "Bhat", "Gill", "Naidu", "Varghese"]  # fmt: skip
MERCHANTS = {
    "groceries": ["Lotus Grocers", "FreshCart Mart", "Annapurna Stores"], "fuel": ["Metro Fuel Station", "Highway Fuels"],
    "utilities": ["City Power Board", "Bluewave Telecom", "Aqua Water Board"], "dining": ["Greenleaf Cafe", "Saffron Restaurant"],
    "health": ["Sunrise Pharmacy", "CareWell Clinic"], "travel": ["Rapid Rail Tickets", "SkyHigh Airways"],
    "electronics": ["Harbour Electronics", "Circuit World"], "transfer": ["Self transfer", "Rent - Landlord", "School Fees - Vidya Trust"],
}  # fmt: skip
SALARY = ["Salary - Acme Pvt Ltd", "Salary - Orbit Technologies", "Salary - Riverbank Logistics"]
TICKETS = [
    ("Card blocked after failed PIN attempts", "Customer reports card {card} was blocked after three wrong PIN attempts at an ATM."),
    ("Dispute on card transaction", "Customer disputes a debit on card {card}; asks for chargeback. Callback on {phone}."),
    ("UPI payment debited but not credited", "UPI transfer shows debited but beneficiary did not receive it. Reference shared in chat."),
    ("Unable to log in to mobile banking", "Login fails after app update. Customer has reinstalled the app twice."),
    ("Request to update registered phone number", "Customer wants to replace {phone} with a new mobile number; KYC to be verified."),
    ("Statement not received", "Monthly e-statement not delivered for the last two months."),
    ("Query on loan EMI amount", "Customer asks why the EMI increased this month; wants a revised schedule."),
    ("KYC document re-upload request", "KYC document image was unreadable; customer asked to upload again."),
    ("Address change request", "Customer moved to a new city and wants the communication address updated."),
    ("Cheque book request", "Customer requests a 25-leaf cheque book for the current account."),
]  # fmt: skip


@dataclass
class DemoDataset:
    customers: list[Row] = field(default_factory=list)
    accounts: list[Row] = field(default_factory=list)
    transactions: list[Row] = field(default_factory=list)
    fraud_alerts: list[Row] = field(default_factory=list)
    loans: list[Row] = field(default_factory=list)
    support_tickets: list[Row] = field(default_factory=list)
    kyc_documents: list[Row] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {k: len(v) for k, v in self.__dict__.items()}


def _money(value: float) -> Decimal:
    return Decimal(f"{max(value, 1.0):.2f}")


def _pick(rng: random.Random, weighted: list[tuple[Any, int]]) -> Any:
    return rng.choices([v for v, _ in weighted], weights=[w for _, w in weighted])[0]


def _card(rng: random.Random) -> str:
    return luhn_complete("400000" + "".join(str(rng.randint(0, 9)) for _ in range(9)))


def _aadhaar(rng: random.Random) -> str:
    body = str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(10))
    valid = verhoeff_check_digit(body)
    return body + str((int(valid) + 1) % 10)  # deliberately WRONG check digit: never a valid Aadhaar number


def _pan(rng: random.Random) -> str:
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXY"
    return "".join(rng.choice(letters) for _ in range(3)) + "Z" + rng.choice(letters) + f"{rng.randint(0, 9999):04d}" + rng.choice(letters)


def generate(seed: int = SEED) -> DemoDataset:
    rng = random.Random(seed)
    ds = DemoDataset()
    used_numbers: set[str] = set()

    def unique_digits(n: int) -> str:
        while True:
            v = str(rng.randint(1, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(n - 1))
            if v not in used_numbers:
                used_numbers.add(v)
                return v

    # ---- customers
    for i in range(1, TARGETS["customers"] + 1):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        segment = _pick(rng, [("retail", 60), ("premium", 25), ("sme", 15)])
        risk = _pick(rng, [("low", 70), ("medium", 22), ("high", 8)])
        mu = {"retail": 10.5, "premium": 13.0, "sme": 12.2}[segment]
        ds.customers.append({
            "customer_ref": f"CUS-D{i:04d}", "full_name": f"{first} {last}",
            "phone": f"+91 9{rng.randint(1000, 9999)} {rng.randint(10000, 99999)}",
            "email": f"{first.lower()}.{last.lower()}{i}@example.test", "account_number": unique_digits(12),
            "card_number": _card(rng) if rng.random() < 0.85 else None,
            "balance": _money(math.exp(rng.gauss(mu, 0.9))), "segment": segment, "risk_level": risk,
        })  # fmt: skip

    # ---- accounts: 1-2 per customer
    n = 0
    for c in ds.customers:
        for k in range(1 if rng.random() < 0.7 else 2):
            n += 1
            atype = "current" if c["segment"] == "sme" and k == 0 else _pick(rng, [("savings", 60), ("salary", 20), ("fixed_deposit", 12), ("current", 8)])
            status = _pick(rng, [("active", 86), ("dormant", 8), ("frozen", 3), ("closed", 3)])
            mu = {"savings": 10.8, "salary": 11.0, "current": 12.5, "fixed_deposit": 12.8}[atype]
            ds.accounts.append({
                "account_ref": f"ACC-D{n:05d}", "customer_ref": c["customer_ref"], "account_number": unique_digits(14),
                "account_type": atype, "balance": _money(math.exp(rng.gauss(mu, 1.0))) if status != "closed" else Decimal("0.00"),
                "branch_code": f"NSHJ0{rng.randint(1, 40):03d}", "status": status,
                "opened_at": ANCHOR - timedelta(days=rng.randint(60, 3650), minutes=rng.randint(0, 1440)),
            })  # fmt: skip

    # ---- transactions over 120 days, with anomalies
    weights = [math.exp(rng.gauss(0, 0.8)) for _ in ds.customers]
    anomalies: list[tuple[int, str]] = []  # (transaction index, alert type)
    t = 0

    def add_txn(cust: Row, *, when: datetime, amount: Decimal, txn_type: str, channel: str, counterparty: str,
                status: str, flagged: bool) -> int:  # fmt: skip
        nonlocal t
        t += 1
        ds.transactions.append({
            "txn_ref": f"TXN-D{t:06d}", "customer_ref": cust["customer_ref"], "txn_type": txn_type, "channel": channel,
            "amount": amount, "currency": "INR", "counterparty": counterparty, "status": status, "is_flagged": flagged,
            "occurred_at": when,
        })  # fmt: skip
        return t - 1

    while t < TARGETS["transactions"] - 230:  # the last ~15% of the budget is spent on anomalous patterns
        cust = rng.choices(ds.customers, weights=weights)[0]
        when = ANCHOR - timedelta(days=rng.uniform(0, 120))
        when = when.replace(hour=int(rng.triangular(7, 23, 14)), microsecond=0)
        credit = rng.random() < 0.18
        category = rng.choice(list(MERCHANTS))
        counterparty = rng.choice(SALARY) if credit and rng.random() < 0.6 else rng.choice(MERCHANTS[category])
        amount = _money(math.exp(rng.gauss(7.6 if not credit else 10.3, 1.1)))
        channel = _pick(rng, [("upi", 45), ("card", 25), ("imps", 10), ("neft", 10), ("atm", 6), ("rtgs", 2), ("branch", 2)])
        status = _pick(rng, [("completed", 86), ("failed", 7), ("pending", 4), ("reversed", 3)])
        add_txn(cust, when=when, amount=amount, txn_type="credit" if credit else "debit", channel=channel,
                counterparty=counterparty, status=status, flagged=False)  # fmt: skip

    while t < TARGETS["transactions"]:  # unusual patterns
        cust = rng.choice(ds.customers)
        kind = _pick(rng, [("high_value", 4), ("velocity", 3), ("geo_anomaly", 2), ("card_testing", 2), ("new_device", 2), ("merchant_risk", 2)])
        base = ANCHOR - timedelta(days=rng.uniform(0, 90))
        if kind == "velocity":
            for j in range(min(rng.randint(5, 9), TARGETS["transactions"] - t)):
                idx = add_txn(cust, when=base + timedelta(minutes=j * rng.randint(2, 9)), amount=_money(rng.uniform(2000, 15000)),
                              txn_type="debit", channel="upi", counterparty=rng.choice(MERCHANTS["electronics"]), status="completed", flagged=j > 2)  # fmt: skip
            anomalies.append((idx, kind))
        elif kind == "card_testing":
            for j in range(min(rng.randint(4, 7), TARGETS["transactions"] - t)):
                idx = add_txn(cust, when=base + timedelta(seconds=j * rng.randint(20, 90)), amount=_money(rng.uniform(1, 25)),
                              txn_type="debit", channel="card", counterparty=rng.choice(MERCHANTS["dining"]), status=_pick(rng, [("failed", 3), ("completed", 1)]), flagged=True)  # fmt: skip
            anomalies.append((idx, kind))
        else:
            amount = _money(rng.uniform(250000, 1800000)) if kind == "high_value" else _money(math.exp(rng.gauss(9.5, 0.8)))
            when = base.replace(hour=rng.choice([1, 2, 3, 4])) if kind in ("geo_anomaly", "new_device") else base
            idx = add_txn(cust, when=when, amount=amount, txn_type="debit", channel=_pick(rng, [("rtgs", 2), ("imps", 2), ("card", 1)]),
                          counterparty=rng.choice(MERCHANTS["transfer"] + MERCHANTS["travel"]), status=_pick(rng, [("completed", 5), ("pending", 2)]), flagged=True)  # fmt: skip
            anomalies.append((idx, kind))

    # ---- fraud alerts from the anomalies (varied scores; severity follows the score)
    rng.shuffle(anomalies)
    for a, (idx, kind) in enumerate(anomalies[: TARGETS["fraud_alerts"]], start=1):
        txn = ds.transactions[idx]
        score = max(5, min(99, int(rng.gauss({"high_value": 78, "velocity": 70, "card_testing": 84, "geo_anomaly": 62,
                                              "new_device": 55, "merchant_risk": 48}[kind], 12))))  # fmt: skip
        severity = "critical" if score >= 90 else "high" if score >= 75 else "medium" if score >= 50 else "low"
        status = _pick(rng, [("open", 35), ("investigating", 30), ("escalated", 10), ("closed", 25)])
        investigation = ("not_started" if status == "open" else "in_progress" if status in ("investigating", "escalated")
                         else _pick(rng, [("confirmed_fraud", 40), ("false_positive", 60)]))  # fmt: skip
        ds.fraud_alerts.append({
            "alert_ref": f"FRA-D{a:05d}", "txn_ref": txn["txn_ref"], "customer_ref": txn["customer_ref"], "alert_type": kind,
            "risk_score": score, "severity": severity, "status": status, "investigation_status": investigation,
            "detected_at": txn["occurred_at"] + timedelta(minutes=rng.randint(1, 240)),
        })  # fmt: skip

    # ---- loans
    for i in range(1, TARGETS["loans"] + 1):
        cust = rng.choice(ds.customers)
        ltype = _pick(rng, [("personal", 35), ("home", 20), ("auto", 20), ("business", 15), ("education", 10)])
        principal = {"personal": (50000, 1500000), "home": (1500000, 12000000), "auto": (300000, 2500000),
                     "business": (500000, 8000000), "education": (200000, 3000000)}[ltype]  # fmt: skip
        status = _pick(rng, [("applied", 12), ("under_review", 18), ("approved", 15), ("rejected", 15), ("disbursed", 30), ("closed", 10)])
        applied = ANCHOR - timedelta(days=rng.randint(5, 900))
        income = _money(math.exp(rng.gauss(13.4, 0.6)))
        ds.loans.append({
            "loan_ref": f"LN-D{i:04d}", "customer_ref": cust["customer_ref"], "loan_type": ltype,
            "principal_amount": _money(round(rng.uniform(*principal), -3)), "interest_rate": Decimal(f"{rng.uniform(7.2, 18.5):.2f}"),
            "term_months": rng.choice([12, 24, 36, 48, 60, 120, 180, 240]), "annual_income": income,
            "credit_score": None if rng.random() < 0.05 else int(max(300, min(900, rng.gauss(705, 70)))), "status": status,
            "applied_at": applied, "decided_at": None if status in ("applied", "under_review") else applied + timedelta(days=rng.randint(2, 30)),
        })  # fmt: skip

    # ---- support cases
    for i in range(1, TARGETS["support_tickets"] + 1):
        cust = rng.choice(ds.customers)
        subject, template = rng.choice(TICKETS)
        status = _pick(rng, [("open", 30), ("in_progress", 25), ("resolved", 30), ("closed", 15)])
        created = ANCHOR - timedelta(days=rng.uniform(0, 60))
        ds.support_tickets.append({
            "ticket_ref": f"TKT-D{i:04d}", "customer_ref": cust["customer_ref"], "subject": subject,
            "description": template.format(card=cust["card_number"] or "on file", phone=cust["phone"]),
            "status": status, "priority": _pick(rng, [("low", 25), ("medium", 40), ("high", 25), ("urgent", 10)]),
            "resolved_at": created + timedelta(hours=rng.randint(2, 120)) if status in ("resolved", "closed") else None,
        })  # fmt: skip

    # ---- KYC: one document per customer
    for i, c in enumerate(ds.customers, start=1):
        dtype = _pick(rng, [("aadhaar", 45), ("pan", 35), ("passport", 10), ("voter_id", 5), ("driving_licence", 5)])
        number = _aadhaar(rng) if dtype == "aadhaar" else _pan(rng) if dtype == "pan" else f"Z{rng.randint(1000000, 9999999)}"
        status = _pick(rng, [("verified", 70), ("pending", 15), ("rejected", 10), ("expired", 5)])
        submitted = ANCHOR - timedelta(days=rng.randint(10, 1200))
        ds.kyc_documents.append({
            "document_ref": f"KYC-D{i:04d}", "customer_ref": c["customer_ref"], "document_type": dtype, "document_number": number,
            "status": status, "submitted_at": submitted,
            "verified_at": submitted + timedelta(days=rng.randint(1, 7)) if status in ("verified", "expired") else None,
            "rejection_reason": "Document image unreadable; customer asked to upload again." if status == "rejected" else None,
        })  # fmt: skip
    return ds
