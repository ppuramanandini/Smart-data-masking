"""Shared set-up for the Task 05 Customer Support integration tests (real MySQL, dedicated *_test database).

Synthetic customers and an explicit support policy are written straight into the test database; tasks are
assigned through the real Admin API so that path is exercised too.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.models.enums import RoleCode
from tests.mysql.admin_env import ADMIN, API, Env

SUPPORT = f"{API}/support"

# Raw synthetic values: none of them may ever appear in a response, audit row or log unless a grant allows it.
CUSTOMERS = [
    {"customer_ref": "CUS-5001", "full_name": "Ravi Kumar", "phone": "+91 98765 43210", "email": "ravi.kumar@example.test",
     "account_number": "123456789012", "card_number": "4111111111111111", "balance": "52000.50"},
    {"customer_ref": "CUS-5002", "full_name": "Anita Desai", "phone": "+91 91234 56789", "email": "anita.desai@example.test",
     "account_number": "998877665544", "card_number": "5500005555555559", "balance": "1200.00"},
    {"customer_ref": "CUS-5003", "full_name": "Kiran Rao", "phone": "+91 90000 11122", "email": "kiran.rao@example.test",
     "account_number": "112233445566", "card_number": None, "balance": "10.00"},
]  # fmt: skip
RAW = ["Ravi", "Kumar", "98765", "43210", "ravi.kumar", "4111111111111111", "123456789012", "52000", "Anita", "5500005555555559"]

# The administrator's policy for support in these tests (no rule = denied, e.g. balance and account_number).
SUPPORT_RULES = [
    ("customers", "id", "none", None, None), ("customers", "customer_ref", "none", None, None),
    ("customers", "full_name", "name", 1, None), ("customers", "phone", "phone", None, 4),
    ("customers", "email", "email", 1, None), ("customers", "card_number", "account", None, 4),
    ("customers", "segment", "none", None, None), ("customers", "risk_level", "none", None, None),
    ("support_tickets", "id", "none", None, None), ("support_tickets", "ticket_ref", "none", None, None),
    ("support_tickets", "customer_id", "none", None, None), ("support_tickets", "subject", "none", None, None),
    ("support_tickets", "description", "sanitize", None, None), ("support_tickets", "status", "none", None, None),
    ("crm_notes", "id", "none", None, None), ("crm_notes", "customer_id", "none", None, None),
    ("crm_notes", "note_text", "sanitize", None, None),
    ("transactions", "id", "none", None, None), ("transactions", "customer_id", "none", None, None),
    ("transactions", "amount", "full", None, None), ("transactions", "status", "none", None, None),
]  # fmt: skip


def seed(env: Env) -> dict[str, Any]:
    ids = []
    with env.engine.begin() as c:
        for cust in CUSTOMERS:
            ids.append(c.execute(text(
                "INSERT INTO customers (customer_ref, full_name, phone, email, account_number, card_number, balance, segment, risk_level)"
                " VALUES (:customer_ref, :full_name, :phone, :email, :account_number, :card_number, :balance, 'retail', 'low')"), cust
            ).lastrowid)  # fmt: skip
        for resource, field, strategy, first, last in SUPPORT_RULES:
            c.execute(text(
                "INSERT INTO privacy_policy_rules (role_code, resource, field_name, operation, effect, strategy, reveal_first, reveal_last)"
                " VALUES ('support', :r, :f, 'read', 'allow', :s, :a, :b)"), {"r": resource, "f": field, "s": strategy, "a": first, "b": last}
            )  # fmt: skip
        c.execute(text(
            "INSERT INTO support_tickets (ticket_ref, customer_id, subject, description, status, priority)"
            " VALUES ('TKT-9001', :c, 'Card blocked', 'Customer says card 4111111111111111 was blocked; call +91 98765 43210', 'open', 'high')"
        ), {"c": ids[0]})  # fmt: skip
        ticket = c.execute(text("SELECT id FROM support_tickets WHERE ticket_ref = 'TKT-9001'")).scalar_one()
    return {"customers": ids, "ticket": ticket}


def assign(env: Env, admin: TestClient, agent_id: int, customer_id: int, *, task_type: str = "call", due: datetime | None = None,
           title: str = "Call about blocked card", ticket_id: int | None = None, priority: str = "high") -> int:  # fmt: skip
    body = {"assignee_user_id": agent_id, "customer_id": customer_id, "task_type": task_type, "priority": priority,
            "title": title, "due_at": (due or env.clock.t + timedelta(hours=2)).isoformat(), "ticket_id": ticket_id}  # fmt: skip
    r = env.unsafe(admin, "POST", f"{ADMIN}/support-tasks", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def agent(env: Env, tag: str = "") -> tuple[TestClient, int]:
    uid, _ = env.user(RoleCode.SUPPORT, tag)
    return env.login(RoleCode.SUPPORT, tag), uid
