"""Shared helpers for the Task 04 Admin integration tests (real MySQL, dedicated *_test database)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.cli import create_user
from app.core.config import Settings
from app.main import create_app
from app.models.enums import RoleCode
from tests.conftest import FakeClock, test_settings

PW = "correct horse battery staple"
VITE = "http://localhost:5173"
API = "/api/v1"
ADMIN = f"{API}/admin"
# Children first (foreign keys). Only this project's tables, only in the *_test database.
TABLES = (
    # Task 08 (children first; fraud_cases before fraud_alerts)
    "knowledge_chunks", "knowledge_files", "knowledge_documents", "fraud_case_resolutions", "investigation_batch_items",
    "investigation_checks", "investigation_events", "investigation_executions", "investigation_batches", "fraud_case_events",
    "fraud_cases",
    "analyst_exports", "analyst_query_runs", "analyst_saved_queries",  # Task 06
    "fraud_alerts", "accounts",  # Task 07 (children of customers / transactions: deleted before them)
    "support_task_notes", "notifications", "temporary_access_requests", "support_tasks",  # Task 05
    "dataset_staging_rows", "dataset_pii_findings", "datasets", "crm_notes", "kyc_documents", "loans",
    "support_tickets", "transactions", "customers", "privacy_policy_rules", "audit_events", "login_attempts",
    "auth_sessions", "users",
)  # fmt: skip
NON_ADMIN = [RoleCode.SUPPORT, RoleCode.ANALYST, RoleCode.FRAUD, RoleCode.LOAN]


def clean(engine: Engine) -> None:
    assert (engine.url.database or "").endswith("_test")
    with engine.begin() as c:
        for t in TABLES:
            c.exec_driver_sql(f"DELETE FROM {t}")


@dataclass
class Env:
    engine: Engine
    app: Any
    clock: FakeClock
    settings: Settings
    clients: list[TestClient] = field(default_factory=list)
    users: dict[str, tuple[int, str]] = field(default_factory=dict)

    def user(self, role: RoleCode, tag: str = "") -> tuple[int, str]:
        key = f"{role.value}{tag}"
        if key not in self.users:
            email = f"{key}.{len(self.users)}@nishjay.test"
            uid = create_user(self.engine, self.settings, email=email, name=f"Test {key}", role=role, password=PW, clock=self.clock)
            self.users[key] = (uid, email)
        return self.users[key]

    def client(self, **kw: Any) -> TestClient:
        c = TestClient(self.app, **kw)
        c.__enter__()
        self.clients.append(c)
        return c

    def login(self, role: RoleCode = RoleCode.ADMIN, tag: str = "", email: str | None = None, **kw: Any) -> TestClient:
        if email is None:
            _, email = self.user(role, tag)
        c = self.client(**kw)
        r = c.post(f"{API}/auth/login", json={"email": email, "password": PW}, headers={"Origin": VITE})
        assert r.status_code == 200, r.text
        c.csrf = r.json()["csrf_token"]  # type: ignore[attr-defined]
        return c

    @staticmethod
    def unsafe(c: TestClient, method: str, path: str, *, csrf: bool = True, **kw: Any):  # noqa: ANN205
        headers = {"Origin": VITE, **kw.pop("headers", {})}
        if csrf:
            headers["X-CSRF-Token"] = c.csrf  # type: ignore[attr-defined]
        return c.request(method, path, headers=headers, **kw)

    def upload(
        self, c: TestClient, resource: str, body: bytes | str, *, name: str = "Test upload", filename: str | None = "data.csv",
        content_type: str = "text/csv", csrf: bool = True,
    ):  # noqa: ANN201  # fmt: skip
        params = {"resource": resource, "display_name": name} | ({"filename": filename} if filename else {})
        data = body.encode("utf-8") if isinstance(body, str) else body
        return self.unsafe(c, "POST", f"{ADMIN}/datasets", params=params, content=data,
                           headers={"Content-Type": content_type}, csrf=csrf)  # fmt: skip

    def rows(self, sql: str, **params: Any) -> list[Any]:
        with self.engine.connect() as c:
            return c.execute(text(sql), params).all()

    def scalar(self, sql: str, **params: Any) -> Any:
        with self.engine.connect() as c:
            return c.execute(text(sql), params).scalar()

    def audit(self, event_type: str) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            q = text("SELECT * FROM audit_events WHERE event_type = :t ORDER BY id")
            return [dict(r) for r in c.execute(q, {"t": event_type}).mappings()]

    def close(self) -> None:
        for c in self.clients:
            c.__exit__(None, None, None)


def make_env(mysql_url: str, mysql_engine: Engine, **overrides: Any) -> Env:
    clean(mysql_engine)
    settings = test_settings(database_url=mysql_url, **overrides)
    clock = FakeClock()
    return Env(mysql_engine, create_app(settings, clock=clock), clock, settings)


def csv(*lines: str) -> str:
    return "\r\n".join(lines) + "\r\n"


CUSTOMER_HEADER = "customer_ref,full_name,phone,email,account_number,card_number,balance,segment,risk_level"


def customer_line(i: int, **overrides: str) -> str:
    values = {
        "customer_ref": f"CUS-7{i:03}", "full_name": f"Meera Iyer{i}", "phone": f"+91 99887 7{i:04}",
        "email": f"meera.iyer{i}@example.test", "account_number": f"99887766{i:04}", "card_number": "5500005555555559",
        "balance": f"{1000 + i}.25", "segment": "retail", "risk_level": "low",
    } | overrides  # fmt: skip
    return ",".join(values.values())


def customers_csv(n: int = 3, start: int = 1) -> str:
    return csv(CUSTOMER_HEADER, *(customer_line(i) for i in range(start, start + n)))


# Raw values that must never appear in any response, audit row or log of the upload/preview/scan steps.
RAW_CUSTOMER = ["Meera", "Iyer", "99887", "meera.iyer", "5500005555555559", "998877660001"]
