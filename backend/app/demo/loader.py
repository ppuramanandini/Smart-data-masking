"""Load the synthetic BFSI demo dataset (Task 07). Explicit, previewable, insert-only and idempotent.

* ``plan``: counts per table of rows the generator produces, rows already present (same demo key) and rows that
  would be inserted, plus which existing staff accounts would be referenced. Writes nothing.
* ``apply``: inserts ONLY the rows whose demo key (``CUS-D0001``, ``TXN-D000001``, ...) is not present yet, in
  foreign-key order, one transaction per table. Never updates, never deletes, never touches users, roles or
  policies. Re-running it inserts nothing. Refused when ``APP_ENV=production`` or when the schema is not at the
  head revision. Each table that received rows gets one ``dataset_imported`` audit event attributed to the
  administrator named by the operator (``reason demo_seed:<rows>``).

Staff references use EXISTING active users only: support cases are assigned round-robin to active support agents,
loans to active loan officers, verified KYC documents to an active administrator. With none of a role, the column
stays empty (unassigned).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, Engine, inspect, insert, select

from app.auth.audit import AuditWriter
from app.core.config import Settings
from app.models.banking import Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.bfsi import Account, FraudAlert
from app.models.enums import AuditEventType, AuditOutcome, RoleCode
from app.models.identity import Role, User
from app.demo.generator import DemoDataset, generate

ORDER: tuple[tuple[str, Any, str], ...] = (  # (dataset key, table, demo-key column), parents first
    ("customers", Customer.__table__, "customer_ref"),
    ("accounts", Account.__table__, "account_ref"),
    ("transactions", Transaction.__table__, "txn_ref"),
    ("fraud_alerts", FraudAlert.__table__, "alert_ref"),
    ("loans", Loan.__table__, "loan_ref"),
    ("support_tickets", SupportTicket.__table__, "ticket_ref"),
    ("kyc_documents", KycDocument.__table__, "document_ref"),
)


class DemoRefused(Exception):
    def __init__(self, message: str, exit_code: int = 2) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass
class TablePlan:
    table: str
    generated: int
    existing: int
    to_insert: int


def _staff(conn: Connection, role: RoleCode) -> list[int]:
    rows = conn.execute(
        select(User.id).join(Role, Role.id == User.role_id).where(Role.code == role.value, User.is_active.is_(True)).order_by(User.id)
    ).all()
    return [r.id for r in rows]


def _check_schema(engine: Engine) -> None:
    from app.seed.loader import alembic_head  # the code's head revision (no database access)

    tables = set(inspect(engine).get_table_names())
    if not {"accounts", "fraud_alerts", "alembic_version"} <= tables:
        raise DemoRefused("The database is not migrated. Run: python -m alembic upgrade head", 4)
    with engine.connect() as conn:
        rev = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
    if rev != alembic_head():
        raise DemoRefused(f"The database is at revision {rev}, not the code's head. Run: python -m alembic upgrade head", 4)


def plan(engine: Engine, data: DemoDataset | None = None) -> dict[str, Any]:
    _check_schema(engine)
    data = data or generate()
    tables: list[TablePlan] = []
    with engine.connect() as conn:
        for key, table, ref in ORDER:
            rows = getattr(data, key)
            refs = [r[ref] for r in rows]
            present = set(conn.execute(select(table.c[ref]).where(table.c[ref].in_(refs))).scalars()) if refs else set()
            tables.append(TablePlan(key, len(rows), len(present), len(rows) - len(present)))
        staff = {r.value: len(_staff(conn, r)) for r in (RoleCode.SUPPORT, RoleCode.LOAN, RoleCode.ADMIN)}
    return {"database": engine.url.database, "tables": tables, "staff": staff}


def _resolve(conn: Connection, table: Any, ref_col: str, refs: Sequence[str]) -> dict[str, int]:
    if not refs:
        return {}
    return {r[0]: r[1] for r in conn.execute(select(table.c[ref_col], table.c.id).where(table.c[ref_col].in_(list(refs))))}


def apply(engine: Engine, settings: Settings, audit: AuditWriter, *, actor_email: str, confirm: bool, data: DemoDataset | None = None) -> dict[str, int]:
    if settings.app_env == "production":
        raise DemoRefused("Refusing to load synthetic demo data when APP_ENV=production.", 2)
    if not confirm:
        raise DemoRefused("Nothing was written. Review the plan, then re-run with --yes to insert the missing demo rows.", 2)
    _check_schema(engine)
    data = data or generate()
    with engine.connect() as conn:
        actor = conn.execute(
            select(User.id).join(Role, Role.id == User.role_id).where(User.email == actor_email.strip().lower(), Role.code == "admin", User.is_active.is_(True))
        ).first()
        support, loan, admins = _staff(conn, RoleCode.SUPPORT), _staff(conn, RoleCode.LOAN), _staff(conn, RoleCode.ADMIN)
    if actor is None:
        raise DemoRefused("--actor-email must name an active administrator (the load is audited under that account).", 3)
    inserted: dict[str, int] = {}
    for key, table, ref in ORDER:
        rows = getattr(data, key)
        with engine.begin() as conn:
            present = set(conn.execute(select(table.c[ref]).where(table.c[ref].in_([r[ref] for r in rows]))).scalars())
            todo = [dict(r) for r in rows if r[ref] not in present]
            if todo:
                customers = _resolve(conn, Customer.__table__, "customer_ref", sorted({r["customer_ref"] for r in todo if "customer_ref" in r}))
                txns = _resolve(conn, Transaction.__table__, "txn_ref", sorted({r["txn_ref"] for r in todo if r.get("txn_ref") and key == "fraud_alerts"}))
                for i, r in enumerate(todo):
                    if "customer_ref" in r and key != "customers":
                        r["customer_id"] = customers[r.pop("customer_ref")]
                    if key == "fraud_alerts":
                        r["transaction_id"] = txns.get(r.pop("txn_ref"))
                    if key == "support_tickets":
                        r["assigned_to_user_id"] = support[i % len(support)] if support and r["status"] != "closed" else None
                    if key == "loans":
                        r["officer_user_id"] = loan[i % len(loan)] if loan and r["status"] != "applied" else None
                    if key == "kyc_documents":
                        r["verified_by_user_id"] = admins[0] if admins and r["status"] in ("verified", "expired") else None
                conn.execute(insert(table), todo)
                audit.record_in(
                    conn, AuditEventType.DATASET_IMPORTED, AuditOutcome.SUCCESS, actor_user_id=actor.id, actor_role="admin",
                    resource=table.name, operation="seed", reason=f"demo_seed:{len(todo)}",
                )  # fmt: skip
            inserted[key] = len(todo)
    return inserted
