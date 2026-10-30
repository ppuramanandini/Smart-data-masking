"""Real MySQL: the Task 03 business-data endpoints through a real login, session cookie and database.

Every policy rule inserted here is a TEST FIXTURE for one scenario (the migrations seed none). All people
and numbers are synthetic.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, insert, select, text
from sqlalchemy.exc import OperationalError

from app.cli import create_user
from app.main import create_app
from app.models import CrmNote, Customer, KycDocument, Loan, PrivacyPolicyRule, SupportTicket, Transaction
from app.models.enums import RoleCode
from app.privacy import Principal
from app.privacy.demo_policies import DESCRIPTION, DemoRefused, load_demo_policies
from app.privacy.strategies import FULL_MASK, MASK, REDACTED
from app.services.protected_data import AccessDenied
from tests.conftest import FakeClock, test_settings

PW = "correct horse battery staple"
VITE = "http://localhost:5173"
API = "/api/v1"
PATHS = ["customers", "transactions", "support-tickets", "loans", "kyc-documents", "crm-notes"]

C1 = {
    "customer_ref": "CUS-7001", "full_name": "Meera Iyer", "phone": "+91 99887 76655", "email": "meera.iyer@example.org",
    "account_number": "998877665544", "card_number": "5500005555555559", "balance": Decimal("88250.40"),
    "segment": "premium", "risk_level": "medium",
}  # fmt: skip
C2 = {
    "customer_ref": "CUS-7002", "full_name": "Arjun Rao", "phone": "+91 91234 56789", "email": "arjun.rao@example.org",
    "account_number": "112233445566", "card_number": "4000001111111118", "balance": Decimal("1200.00"),
    "segment": "retail", "risk_level": "high",
}  # fmt: skip
NOTE_1 = "Verified identity over phone +91 99887 76655; customer requested statement by email meera.iyer@example.org."
NOTE_2 = "Customer read out full card number 4000001111111118 during the call - should have been masked."
TICKET_DESC = "Customer reports an issue with card ending 5559. Contacted on +91 99887 76655."
AADHAAR = "234567890123"
PAN = "ABCZE1234F"
# Values that must never appear in any response, error, audit row or log unless a rule says NONE.
RAW = ["Meera", "Iyer", "Arjun", "99887", "76655", "91234 56789", "meera.iyer", "arjun.rao", "998877665544",
       "112233445566", "5500005555555559", "4000001111111118", AADHAAR, PAN]  # fmt: skip

TABLES = ("crm_notes", "kyc_documents", "loans", "support_tickets", "transactions", "customers",
          "privacy_policy_rules", "audit_events", "login_attempts", "auth_sessions", "users")  # fmt: skip


def _clean(engine) -> None:  # noqa: ANN001
    with engine.begin() as c:
        for t in TABLES:
            c.exec_driver_sql(f"DELETE FROM {t}")


def rule(role, resource, field_name, strategy=None, first=None, last=None, *, effect="allow", operation="read"):  # noqa: ANN001, ANN201
    return {"role_code": role, "resource": resource, "field_name": field_name, "operation": operation,
            "effect": effect, "strategy": strategy,
            "reveal_first": first, "reveal_last": last, "is_active": True}  # fmt: skip


def open_rules(role, resource, fields, **special):  # noqa: ANN001, ANN003, ANN201
    """NONE for each listed field unless overridden: ``special={field: (strategy, first, last) | None}``."""
    out = []
    for f in fields.split():
        spec = special.get(f, ("none",))
        out.append(rule(role, resource, f, effect="deny") if spec is None else rule(role, resource, f, *spec))
    return out


SUPPORT_CUSTOMERS = open_rules(
    "support", "customers", "id customer_ref full_name phone email account_number card_number balance segment",
    full_name=("name", 1), phone=("phone", None, 4), email=("email", 1), account_number=("account", None, 4),
    card_number=("redact",), balance=None,
)  # no rule for risk_level at all
TICKET_FIELDS = "id ticket_ref customer_id assigned_to_user_id subject description status priority resolved_at"
LOAN_FIELDS = "id loan_ref customer_id officer_user_id loan_type principal_amount interest_rate term_months annual_income credit_score status applied_at decided_at"


@dataclass
class Env:
    engine: object
    app: object
    clock: FakeClock
    settings: object
    clients: list[TestClient] = field(default_factory=list)
    ids: dict[str, int] = field(default_factory=dict)

    def user(self, role: RoleCode, tag: str = "") -> int:
        email = f"{role.value}{tag}.{len(self.ids)}@nishjay.test"
        uid = create_user(self.engine, self.settings, email=email, name=f"Test {role.value}", role=role, password=PW, clock=self.clock)
        self.ids[f"{role.value}{tag}"] = uid
        self.ids[f"email:{role.value}{tag}"] = email  # type: ignore[assignment]
        return uid

    def anon(self) -> TestClient:
        c = TestClient(self.app)
        c.__enter__()
        self.clients.append(c)
        return c

    def login(self, role: RoleCode, tag: str = "") -> TestClient:
        key = f"{role.value}{tag}"
        if key not in self.ids:
            self.user(role, tag)
        c = self.anon()
        r = c.post(f"{API}/auth/login", json={"email": self.ids[f"email:{key}"], "password": PW}, headers={"Origin": VITE})
        assert r.status_code == 200, r.text
        c.csrf = r.json()["csrf_token"]  # type: ignore[attr-defined]
        return c

    def rules(self, rules) -> None:  # noqa: ANN001
        with self.engine.begin() as c:
            c.execute(insert(PrivacyPolicyRule.__table__), list(rules))

    def seed(self) -> None:
        """Two customers and related rows; staff: support A/B, loan A/B (created first: foreign keys)."""
        for role, tag in ((RoleCode.SUPPORT, "A"), (RoleCode.SUPPORT, "B"), (RoleCode.LOAN, "A"), (RoleCode.LOAN, "B")):
            if f"{role.value}{tag}" not in self.ids:
                self.user(role, tag)
        t0 = datetime(2026, 10, 1, 9, 0, 0)
        with self.engine.begin() as c:
            ins = lambda table, **v: c.execute(insert(table).values(**v)).inserted_primary_key[0]  # noqa: E731
            c1 = self.ids["c1"] = ins(Customer.__table__, **C1)
            c2 = self.ids["c2"] = ins(Customer.__table__, **C2)
            for i, (cid, amount) in enumerate([(c1, "100.00"), (c1, "250.50"), (c2, "75.25")]):
                ins(Transaction.__table__, txn_ref=f"TXN-T{i}", customer_id=cid, txn_type="debit", channel="upi",
                    amount=Decimal(amount), currency="INR", counterparty="Lotus Grocers", status="completed",
                    is_flagged=False, occurred_at=t0)  # fmt: skip
            tk = dict(subject="Card blocked", description=TICKET_DESC, status="open", priority="high")
            self.ids["t_a"] = ins(SupportTicket.__table__, ticket_ref="TKT-T1", customer_id=c1, assigned_to_user_id=self.ids["supportA"], **tk)
            self.ids["t_b"] = ins(SupportTicket.__table__, ticket_ref="TKT-T2", customer_id=c2, assigned_to_user_id=self.ids["supportB"], **tk)
            self.ids["t_none"] = ins(SupportTicket.__table__, ticket_ref="TKT-T3", customer_id=c1, assigned_to_user_id=None, **tk)
            ln = dict(loan_type="home", principal_amount=Decimal("500000"), interest_rate=Decimal("8.50"), term_months=120,
                      annual_income=Decimal("900000"), credit_score=780, status="under_review", applied_at=t0)  # fmt: skip
            self.ids["l_a"] = ins(Loan.__table__, loan_ref="LN-T1", customer_id=c1, officer_user_id=self.ids["loanA"], **ln)
            self.ids["l_b"] = ins(Loan.__table__, loan_ref="LN-T2", customer_id=c2, officer_user_id=self.ids["loanB"], **ln)
            self.ids["l_none"] = ins(Loan.__table__, loan_ref="LN-T3", customer_id=c2, officer_user_id=None, **ln)
            self.ids["k1"] = ins(KycDocument.__table__, document_ref="KYC-T1", customer_id=c1, document_type="aadhaar",
                                 document_number=AADHAAR, status="pending", submitted_at=t0)  # fmt: skip
            self.ids["k2"] = ins(KycDocument.__table__, document_ref="KYC-T2", customer_id=c2, document_type="pan",
                                 document_number=PAN, status="rejected", submitted_at=t0,
                                 rejection_reason="PAN ABCZE1234F did not match +91 91234 56789")  # fmt: skip
            self.ids["n1"] = ins(CrmNote.__table__, customer_id=c1, author_user_id=self.ids["supportA"], note_text=NOTE_1)
            self.ids["n2"] = ins(CrmNote.__table__, customer_id=c2, author_user_id=self.ids["supportB"], note_text=NOTE_2)

    def audit(self, event_type: str = "data_access") -> list[dict]:
        with self.engine.connect() as c:
            return [dict(r) for r in c.execute(text("SELECT * FROM audit_events WHERE event_type=:t ORDER BY id"), {"t": event_type}).mappings()]


@pytest.fixture
def env(mysql_url, mysql_engine):
    _clean(mysql_engine)
    settings = test_settings(database_url=mysql_url)
    clock = FakeClock()
    e = Env(mysql_engine, create_app(settings, clock=clock), clock, settings)
    yield e
    for c in e.clients:
        c.__exit__(None, None, None)
    _clean(mysql_engine)


def no_raw(body: str, allowed: tuple[str, ...] = ()) -> None:
    leaked = [r for r in RAW if r in body and r not in allowed]
    assert not leaked, leaked


# ======================================================================== authentication and dataset gate


@pytest.mark.parametrize("path", [f"{API}/{p}" for p in PATHS] + [f"{API}/{p}/1" for p in PATHS])
def test_unauthenticated_requests_are_401(env, path):  # noqa: ANN001
    r = env.anon().get(path)
    assert r.status_code == 401 and r.json()["code"] == "not_authenticated"


def test_revoked_and_expired_sessions_cannot_read(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    assert c.get(f"{API}/customers").status_code == 200
    cookie = c.cookies.get("nishjay_session")
    assert c.post(f"{API}/auth/logout", headers={"X-CSRF-Token": c.csrf, "Origin": VITE}).status_code == 204
    replay = env.anon()
    replay.cookies.set("nishjay_session", cookie)
    assert replay.get(f"{API}/customers").status_code == 401  # revoked
    c2 = env.login(RoleCode.SUPPORT, "A")
    env.clock.advance(hours=9)  # past the absolute timeout
    assert c2.get(f"{API}/customers").status_code == 401


def test_role_without_dataset_permission_is_403_and_audited(env):
    env.seed()
    c = env.login(RoleCode.ANALYST)
    r = c.get(f"{API}/crm-notes")
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    [ev] = env.audit("access_denied")
    assert ev["permission"] == "crm_notes:read" and ev["actor_role"] == "analyst"
    assert c.get(f"{API}/crm-notes/{env.ids['n1']}").status_code == 403


def test_empty_policy_table_denies_everything(env):
    env.seed()
    for role in RoleCode:
        c = env.login(role)
        for p in PATHS:
            r = c.get(f"{API}/{p}")
            assert r.status_code == 403, (role, p)
            no_raw(r.text)
    reasons = {(e["actor_role"], e["resource"], e["reason"]) for e in env.audit()}
    assert ("support", "customers", "no_policy") in reasons and all(r == "no_policy" for _, _, r in reasons)


# ======================================================================== field-level masking


def test_list_masks_each_field_and_omits_denied_ones(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    r = env.login(RoleCode.SUPPORT, "A").get(f"{API}/customers")
    assert r.status_code == 200
    body = r.json()
    first = body["items"][0]
    assert set(first) == {"id", "customer_ref", "full_name", "phone", "email", "account_number", "card_number", "segment"}
    assert first == {
        "id": env.ids["c1"], "customer_ref": "CUS-7001", "full_name": f"M{MASK} I{MASK}", "phone": FULL_MASK + "6655",
        "email": f"m{MASK}@example.org", "account_number": MASK + "5544", "card_number": REDACTED, "segment": "premium",
    }  # fmt: skip
    assert "balance" not in r.text and "risk_level" not in r.text  # denied / no rule: absent, not null
    assert body["fields"]["phone"] == "phone" and body["fields"]["id"] == "none" and "balance" not in body["fields"]
    no_raw(r.text)


def test_detail_returns_one_masked_record(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    r = c.get(f"{API}/customers/{env.ids['c1']}")  # Task 07: support agents only see customers assigned to them (a task or a ticket). A has ticket TKT-T1 for c1
    assert r.status_code == 200
    item = r.json()["item"]
    assert item["customer_ref"] == "CUS-7001" and item["phone"] == FULL_MASK + "6655"
    no_raw(r.text)
    [ev] = env.audit()
    assert ev["record_id"] == str(env.ids["c1"]) and ev["outcome"] == "success"
    other = c.get(f"{API}/customers/{env.ids['c2']}")  # c2 is assigned to agent B only
    assert other.status_code == 404 and other.json()["code"] == "not_found" and "CUS-7002" not in other.text


def test_detail_needs_id_visible_unmasked(env):
    env.seed()
    env.rules([r for r in SUPPORT_CUSTOMERS if r["field_name"] != "id"] + [rule("support", "customers", "id", "full")])
    c = env.login(RoleCode.SUPPORT, "A")
    assert c.get(f"{API}/customers").status_code == 200
    r = c.get(f"{API}/customers/{env.ids['c1']}")
    assert r.status_code == 403 and r.json()["code"] == "filter_not_permitted"


def test_policy_change_takes_effect_without_restart(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    assert "phone" in c.get(f"{API}/customers").json()["items"][0]
    with env.engine.begin() as conn:
        conn.execute(text("UPDATE privacy_policy_rules SET is_active = FALSE WHERE field_name = 'phone'"))
    assert "phone" not in c.get(f"{API}/customers").json()["items"][0]  # no cached decision


# ======================================================================== record scope and id manipulation


def test_support_sees_own_and_unassigned_tickets_only(env):
    env.seed()
    env.rules(open_rules("support", "support_tickets", TICKET_FIELDS, description=("sanitize",)))
    c = env.login(RoleCode.SUPPORT, "A")
    refs = [t["ticket_ref"] for t in c.get(f"{API}/support-tickets").json()["items"]]
    assert refs == ["TKT-T1", "TKT-T3"]
    other = c.get(f"{API}/support-tickets/{env.ids['t_b']}")
    missing = c.get(f"{API}/support-tickets/999999")
    assert other.status_code == missing.status_code == 404
    assert other.json() == missing.json() == {"detail": "Record not found.", "code": "not_found"}
    assert c.get(f"{API}/support-tickets/{env.ids['t_none']}").status_code == 200
    # A filter cannot widen the scope either.
    c2 = env.ids["c2"]
    assert c.get(f"{API}/support-tickets", params={"customer_id": c2}).json()["items"] == []
    not_found = [e for e in env.audit() if e["reason"] == "not_found"]
    assert {e["record_id"] for e in not_found} == {str(env.ids["t_b"]), "999999"}
    assert all(e["outcome"] == "denied" for e in not_found)


def test_loan_officer_scope_and_analyst_view(env):
    env.seed()
    env.rules(open_rules("loan", "loans", LOAN_FIELDS))
    env.rules(open_rules("analyst", "loans", LOAN_FIELDS, loan_ref=("full",), customer_id=None, officer_user_id=None))
    officer = env.login(RoleCode.LOAN, "A")
    assert [x["loan_ref"] for x in officer.get(f"{API}/loans").json()["items"]] == ["LN-T1", "LN-T3"]
    assert officer.get(f"{API}/loans/{env.ids['l_b']}").status_code == 404
    analyst = env.login(RoleCode.ANALYST)
    items = analyst.get(f"{API}/loans").json()["items"]
    assert len(items) == 3 and all(i["loan_ref"] == FULL_MASK and "customer_id" not in i for i in items)


def test_kyc_documents_are_masked(env):
    env.seed()
    env.rules(open_rules("fraud", "kyc_documents", "id document_ref customer_id document_type document_number status submitted_at verified_at verified_by_user_id rejection_reason",
                         document_number=("account", None, 4), verified_by_user_id=None, rejection_reason=("sanitize",)))  # fmt: skip
    r = env.login(RoleCode.FRAUD).get(f"{API}/kyc-documents")
    assert r.status_code == 200
    items = {i["document_ref"]: i for i in r.json()["items"]}
    assert items["KYC-T1"]["document_number"] == MASK + "0123"
    assert items["KYC-T2"]["rejection_reason"] == "PAN [PAN] did not match [PHONE]"
    no_raw(r.text)


def test_transactions_filter_by_visible_customer_id(env):
    env.seed()
    env.rules(open_rules("fraud", "transactions", "id txn_ref customer_id amount status is_flagged occurred_at"))
    c = env.login(RoleCode.FRAUD)
    r = c.get(f"{API}/transactions", params={"customer_id": env.ids["c1"], "status": "completed", "is_flagged": "false"})
    assert r.status_code == 200 and [i["txn_ref"] for i in r.json()["items"]] == ["TXN-T0", "TXN-T1"]
    assert all(set(i) == {"id", "txn_ref", "customer_id", "amount", "status", "is_flagged", "occurred_at"} for i in r.json()["items"])


# ======================================================================== free text


def test_crm_notes_are_sanitized_and_the_stored_text_is_unchanged(env):
    env.seed()
    env.rules(open_rules("support", "crm_notes", "id customer_id author_user_id note_text", note_text=("sanitize",)))
    r = env.login(RoleCode.SUPPORT, "A").get(f"{API}/crm-notes")
    assert r.status_code == 200
    notes = [i["note_text"] for i in r.json()["items"]]
    # Task 07: support agents only see customers assigned to them (a task or a ticket). Agent A works on c1 only, so c2's note is not listed.
    assert notes == ["Verified identity over phone [PHONE]; customer requested statement by email [EMAIL]."]
    r2 = env.login(RoleCode.SUPPORT, "B").get(f"{API}/crm-notes")
    assert [i["note_text"] for i in r2.json()["items"]] == [
        "Customer read out full card number [CARD] during the call - should have been masked.",
    ]
    assert r.json()["fields"]["note_text"] == "sanitize"
    no_raw(r.text)
    with env.engine.connect() as conn:
        stored = conn.execute(select(CrmNote.note_text).order_by(CrmNote.id)).scalars().all()
    assert stored == [NOTE_1, NOTE_2]  # reads never write


def test_free_text_without_a_rule_is_omitted(env):
    env.seed()
    env.rules(open_rules("support", "crm_notes", "id customer_id"))
    r = env.login(RoleCode.SUPPORT, "A").get(f"{API}/crm-notes")
    assert r.status_code == 200 and all("note_text" not in i for i in r.json()["items"])


def test_ticket_description_sanitized(env):
    env.seed()
    env.rules(open_rules("support", "support_tickets", TICKET_FIELDS, description=("sanitize",)))
    r = env.login(RoleCode.SUPPORT, "A").get(f"{API}/support-tickets/{env.ids['t_a']}")
    assert r.json()["item"]["description"] == "Customer reports an issue with card ending 5559. Contacted on [PHONE]."


# ======================================================================== client tampering, filters, injection


@pytest.mark.parametrize(
    "params",
    [{"role": "admin"}, {"user_id": "1"}, {"unmask": "true"}, {"view": "none"}, {"fields": "card_number"},
     {"strategy": "none"}, {"raw": "1"}, {"limit": "10", "debug": "SECRETVALUE123"}],
)  # fmt: skip
def test_unknown_query_parameters_are_rejected_without_echo(env, params):  # noqa: ANN001
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    for path in (f"{API}/customers", f"{API}/customers/{env.ids['c1']}"):
        r = c.get(path, params=params)
        assert r.status_code == 422 and r.json()["code"] == "invalid_request", path
        assert "SECRETVALUE123" not in r.text
        no_raw(r.text)


def test_identity_headers_and_cookies_are_ignored(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    baseline = c.get(f"{API}/customers").json()
    c.cookies.set("role", "admin")
    tampered = c.get(f"{API}/customers", headers={"X-User-Role": "admin", "X-User-Id": "1", "X-Role": "admin"}).json()
    assert tampered == baseline
    assert {e["actor_role"] for e in env.audit()} == {"support"}


def test_filter_on_field_not_visible_unmasked_is_403(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)  # risk_level has no rule
    c = env.login(RoleCode.SUPPORT, "A")
    r = c.get(f"{API}/customers", params={"risk_level": "high"})
    assert r.status_code == 403 and r.json() == {"detail": "You cannot filter on that field.", "code": "filter_not_permitted"}
    assert env.audit()[-1]["reason"] == "filter_not_permitted"
    # Task 07: support agents only see customers assigned to them (a task or a ticket). Give A a ticket for c2 (retail) too.
    with env.engine.begin() as conn:
        conn.execute(insert(SupportTicket.__table__).values(ticket_ref="TKT-T9", customer_id=env.ids["c2"], assigned_to_user_id=env.ids["supportA"],
                                                            subject="x", description="y", status="open", priority="low"))  # fmt: skip
    ok = c.get(f"{API}/customers", params={"segment": "retail"}).json()["items"]
    assert [i["customer_ref"] for i in ok] == ["CUS-7002"]


@pytest.mark.parametrize(
    "path, params",
    [("customers", {"limit": "0"}), ("customers", {"limit": "101"}), ("customers", {"offset": "-1"}),
     ("customers", {"offset": "10001"}), ("customers", {"segment": "premium' OR '1'='1"}),
     ("transactions", {"customer_id": "1 OR 1=1"}), ("transactions", {"customer_id": str(2**63)}),
     ("transactions", {"is_flagged": "maybe"}), ("customers/1 OR 1=1", {}), ("customers/1;DROP TABLE customers", {}),
     ("customers/0", {}), ("customers/-5", {}), ("customers/abc", {})],
)  # fmt: skip
def test_invalid_parameters_get_a_safe_422_and_change_nothing(env, path, params):  # noqa: ANN001
    env.seed()
    env.rules(SUPPORT_CUSTOMERS + open_rules("support", "transactions", "id customer_id is_flagged"))
    c = env.login(RoleCode.SUPPORT, "A")
    r = c.get(f"{API}/{path}", params=params)
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["code"] == "invalid_request" and body["detail"] == "Invalid request parameters."
    assert "OR '1'" not in r.text and "DROP" not in r.text and "SELECT" not in r.text.upper()
    with env.engine.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM customers")).scalar_one() == 2


def test_pagination_is_bounded_and_stable(env):
    env.seed()
    with env.engine.begin() as conn:
        conn.execute(insert(Customer.__table__), [
            C2 | {"customer_ref": f"CUS-8{i:03d}", "email": f"p{i}@example.org"} for i in range(118)
        ])  # fmt: skip
        # Task 07: support agents only see customers assigned to them (a task or a ticket). Assign every customer to agent A with a ticket.
        ids = conn.execute(select(Customer.__table__.c.id)).scalars().all()
        conn.execute(insert(SupportTicket.__table__), [
            {"ticket_ref": f"TKT-P{n:03d}", "customer_id": cid, "assigned_to_user_id": env.ids["supportA"], "subject": "x",
             "description": "y", "status": "open", "priority": "low"} for n, cid in enumerate(ids)
        ])  # fmt: skip
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    default = c.get(f"{API}/customers").json()
    assert len(default["items"]) == 25 and default["limit"] == 25 and default["has_more"]
    full = c.get(f"{API}/customers", params={"limit": 100}).json()
    assert len(full["items"]) == 100 and full["has_more"]
    rest = c.get(f"{API}/customers", params={"limit": 100, "offset": 100}).json()
    assert len(rest["items"]) == 20 and not rest["has_more"]
    ids = [i["id"] for i in full["items"] + rest["items"]]
    assert ids == sorted(ids) and len(set(ids)) == 120


def test_no_state_changing_methods(env):
    c = env.login(RoleCode.SUPPORT, "A")
    for method in ("post", "put", "patch", "delete"):
        r = getattr(c, method)(f"{API}/customers", headers={"X-CSRF-Token": c.csrf, "Origin": VITE})
        assert r.status_code == 405, method


# ======================================================================== fail closed


class BrokenRepository:
    def load(self, *_):  # noqa: ANN002, ANN201
        raise OperationalError("SELECT ... FROM privacy_policy_rules", {}, Exception("user=nishjay_app password=x"))


def test_policy_store_outage_returns_503_without_data(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    env.app.state.privacy._repository = BrokenRepository()
    r = c.get(f"{API}/customers")
    assert r.status_code == 503 and r.json() == {"detail": "This data is not available right now.", "code": "data_unavailable"}
    no_raw(r.text)
    assert "password" not in r.text and "SELECT" not in r.text
    ev = env.audit()[-1]
    assert (ev["outcome"], ev["reason"]) == ("failure", "policy_unavailable")


def test_database_failure_during_fetch_returns_503(env, monkeypatch):  # noqa: ANN001
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")

    def boom(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise OperationalError("SELECT customers.full_name ...", {}, Exception("Meera Iyer"))

    monkeypatch.setattr(env.app.state.protected_data, "_select", boom)
    r = c.get(f"{API}/customers")
    assert r.status_code == 503 and r.json()["code"] == "data_unavailable"
    no_raw(r.text)
    assert (env.audit()[-1]["outcome"], env.audit()[-1]["reason"]) == ("failure", "data_unavailable")


def test_invalid_persisted_policy_fails_closed(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS + [rule("support", "customers", "no_such_column", "none")])
    r = env.login(RoleCode.SUPPORT, "A").get(f"{API}/customers")
    assert r.status_code == 503 and r.json()["code"] == "data_unavailable"
    no_raw(r.text)
    assert env.audit()[-1]["reason"] == "invalid_policy"


def test_masking_exception_redacts_that_field(env, monkeypatch):  # noqa: ANN001
    import app.privacy.engine as engine_module

    real = engine_module.apply_strategy

    def flaky(strategy, value, **kw):  # noqa: ANN001, ANN003, ANN202
        if value == "Meera Iyer":
            raise RuntimeError("cannot mask Meera Iyer")
        return real(strategy, value, **kw)

    monkeypatch.setattr(engine_module, "apply_strategy", flaky)
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    r = env.login(RoleCode.SUPPORT, "A").get(f"{API}/customers/{env.ids['c1']}")
    assert r.status_code == 200 and r.json()["item"]["full_name"] == REDACTED
    no_raw(r.text)
    assert env.audit()[-1]["reason"] == "masking_failed"


def test_audit_failure_returns_no_data(env, monkeypatch):  # noqa: ANN001
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")

    def fail(*_a, **_k):  # noqa: ANN002, ANN003, ANN202
        raise OperationalError("INSERT INTO audit_events", {}, Exception("disk full"))

    monkeypatch.setattr(env.app.state.privacy._audit, "record", fail)
    r = c.get(f"{API}/customers")
    assert r.status_code == 503 and r.json()["code"] == "data_unavailable"
    no_raw(r.text)
    assert "disk full" not in r.text


def test_export_is_never_inferred_from_read_rules(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    uid = env.user(RoleCode.SUPPORT, "X")
    with pytest.raises(AccessDenied):
        env.app.state.protected_data.list(Principal(uid, "support"), "customers", operation="export")
    assert env.audit()[-1]["operation"] == "export" and env.audit()[-1]["outcome"] == "denied"


# ======================================================================== audit and logs


def test_audit_rows_carry_safe_metadata_only(env):
    env.seed()
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    c.get(f"{API}/customers", headers={"X-Request-ID": "req-task03-0001"})
    c.get(f"{API}/customers", params={"risk_level": "high"})
    c.get(f"{API}/customers/999999")
    rows = env.audit()
    assert len(rows) == 3  # one event per request
    first = rows[0]
    assert first["actor_user_id"] == env.ids["supportA"] and first["actor_role"] == "support"
    assert (first["resource"], first["operation"], first["outcome"], first["request_id"], first["path"]) == (
        "customers", "read", "success", "req-task03-0001", f"{API}/customers",
    )  # fmt: skip
    with env.engine.connect() as conn:
        dump = " ".join(str(v) for row in conn.execute(text("SELECT * FROM audit_events")).all() for v in row)
    no_raw(dump)


def test_logs_contain_no_raw_values(env, caplog, monkeypatch):  # noqa: ANN001
    env.seed()
    env.rules(SUPPORT_CUSTOMERS + open_rules("support", "crm_notes", "id note_text", note_text=("sanitize",)))
    c = env.login(RoleCode.SUPPORT, "A")
    with caplog.at_level(logging.DEBUG):
        c.get(f"{API}/customers")
        c.get(f"{API}/crm-notes")
        c.get(f"{API}/customers", params={"segment": "nope' OR 1=1"})
        env.app.state.privacy._repository = BrokenRepository()
        c.get(f"{API}/customers")
    no_raw(caplog.text)
    assert "password=x" not in caplog.text


def test_query_count_does_not_grow_with_page_size(env):
    env.seed()
    with env.engine.begin() as conn:
        conn.execute(insert(Customer.__table__), [C2 | {"customer_ref": f"CUS-9{i:03d}"} for i in range(60)])
    env.rules(SUPPORT_CUSTOMERS)
    c = env.login(RoleCode.SUPPORT, "A")
    statements: list[str] = []
    listener = lambda *args: statements.append(args[2])  # noqa: E731
    app_engine = env.app.state.database.engine
    event.listen(app_engine, "before_cursor_execute", listener)
    try:
        c.get(f"{API}/customers", params={"limit": 5})
        small = len(statements)
        statements.clear()
        c.get(f"{API}/customers", params={"limit": 60})
        large = len(statements)
    finally:
        event.remove(app_engine, "before_cursor_execute", listener)
    assert small == large  # policy load + one SELECT + audit, whatever the page size (no N+1)
    selects = [s for s in statements if "FROM customers" in s]
    assert len(selects) == 1 and "risk_level" not in selects[0] and "balance" not in selects[0]  # denied columns never read


# ======================================================================== demo policies end to end


EXPECTED_ACCESS = {
    RoleCode.ADMIN: {"customers", "kyc-documents"},
    RoleCode.SUPPORT: {"customers", "transactions", "support-tickets", "crm-notes"},
    RoleCode.ANALYST: {"customers", "transactions", "loans"},
    RoleCode.FRAUD: {"customers", "transactions", "kyc-documents"},
    RoleCode.LOAN: {"customers", "loans", "kyc-documents"},
}


def test_demo_policies_end_to_end(env):
    env.seed()
    assert load_demo_policies(env.engine, env.settings) > 0
    with env.engine.connect() as conn:
        descriptions = set(conn.execute(select(PrivacyPolicyRule.description)).scalars())
    assert descriptions == {DESCRIPTION}
    high = ["998877665544", "112233445566", "5500005555555559", "4000001111111118", AADHAAR, PAN, NOTE_1, NOTE_2]
    for role, allowed in EXPECTED_ACCESS.items():
        c = env.login(role, "A" if role in (RoleCode.SUPPORT, RoleCode.LOAN) else "")
        for p in PATHS:
            r = c.get(f"{API}/{p}")
            assert r.status_code == (200 if p in allowed else 403), (role, p, r.text)
            assert not [h for h in high if h in r.text], (role, p)
            if r.status_code == 200 and r.json()["items"]:
                first = r.json()["items"][0]
                if "id" in first:
                    assert c.get(f"{API}/{p}/{first['id']}").status_code == 200, (role, p)
    with pytest.raises(DemoRefused) as exc:
        load_demo_policies(env.engine, env.settings)  # never on a non-empty table
    assert exc.value.exit_code == 3
