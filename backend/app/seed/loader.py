"""Write a synthetic ``Dataset`` into MySQL. Insert-only: never drops, truncates, updates or overwrites.

Refuses to run unless:
- the schema is migrated to the current Alembic head (which also provisions the five approved roles), and
- every business table (customers ... crm_notes) is empty.
Existing users are never modified: a seeded staff email that already exists (for example an
administrator created with ``python -m app.cli create-admin``) is reused as-is. Seeded staff get no
password. Everything is inserted in ONE transaction, so a failure leaves the database unchanged.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Connection, Engine, func, inspect, select

from app.core.config import BACKEND_DIR
from app.models import CrmNote, Customer, KycDocument, Loan, Role, SupportTicket, Transaction, User
from app.seed.synthetic import Dataset

from app.models.enums import RoleCode

BUSINESS_TABLES = [Customer, Transaction, SupportTicket, Loan, KycDocument, CrmNote]
COUNTED_TABLES = [User, *BUSINESS_TABLES]


class SeedRefused(RuntimeError):
    def __init__(self, message: str, exit_code: int) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def alembic_head(ini_path: Path = BACKEND_DIR / "alembic.ini") -> str:
    heads = ScriptDirectory.from_config(Config(str(ini_path))).get_heads()
    if len(heads) != 1:
        raise RuntimeError(f"Expected exactly one Alembic head, found {heads}")
    return heads[0]


def preflight(conn: Connection) -> None:
    if not inspect(conn).has_table("alembic_version"):
        raise SeedRefused("Database is not migrated. Run: python -m alembic upgrade head", exit_code=4)
    current = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalars().all()
    head = alembic_head()
    if current != [head]:
        raise SeedRefused(
            f"Database schema revision {current or 'none'} is not the current head '{head}'. "
            "Run: python -m alembic upgrade head",
            exit_code=4,
        )
    roles = set(conn.execute(select(Role.code)).scalars())
    if roles != {r.value for r in RoleCode}:
        raise SeedRefused(
            "The roles table does not hold exactly the five approved roles. Run: python -m alembic upgrade head",
            exit_code=4,
        )
    non_empty = {
        m.__tablename__: n
        for m in BUSINESS_TABLES
        if (n := conn.execute(select(func.count()).select_from(m.__table__)).scalar_one())
    }
    if non_empty:
        detail = ", ".join(f"{t}={n}" for t, n in non_empty.items())
        raise SeedRefused(
            f"Refusing to seed: tables already contain data ({detail}). "
            "The seed command never overwrites or deletes existing rows.",
            exit_code=3,
        )


def _ids(conn: Connection, column, key_column) -> dict:
    return dict(conn.execute(select(key_column, column)).all())


def load(engine: Engine, ds: Dataset) -> dict[str, int]:
    """Insert the dataset in a single transaction. Returns row counts written."""
    with engine.begin() as conn:
        preflight(conn)

        role_id = _ids(conn, Role.id, Role.code)
        existing = set(conn.execute(select(User.email)).scalars())
        new_users = [
            {k: v for k, v in u.items() if k != "role_code"} | {"role_id": role_id[u["role_code"]]}
            for u in ds.users
            if u["email"] not in existing
        ]
        if new_users:
            conn.execute(User.__table__.insert(), new_users)
        user_id = _ids(conn, User.id, User.email)

        conn.execute(Customer.__table__.insert(), ds.customers)
        cust_id = _ids(conn, Customer.id, Customer.customer_ref)

        def resolve(rows, mapping):
            out = []
            for r in rows:
                r = dict(r)
                r["customer_id"] = cust_id[r.pop("customer_ref")]
                for src, dst in mapping.items():
                    email = r.pop(src)
                    r[dst] = user_id[email] if email else None
                out.append(r)
            return out

        conn.execute(Transaction.__table__.insert(), resolve(ds.transactions, {}))
        if ds.support_tickets:
            conn.execute(SupportTicket.__table__.insert(), resolve(ds.support_tickets, {"assigned_to_email": "assigned_to_user_id"}))
        if ds.loans:
            conn.execute(Loan.__table__.insert(), resolve(ds.loans, {"officer_email": "officer_user_id"}))
        conn.execute(KycDocument.__table__.insert(), resolve(ds.kyc_documents, {"verified_by_email": "verified_by_user_id"}))
        if ds.crm_notes:
            conn.execute(CrmNote.__table__.insert(), resolve(ds.crm_notes, {"author_email": "author_user_id"}))

        return {m.__tablename__: conn.execute(select(func.count()).select_from(m.__table__)).scalar_one() for m in COUNTED_TABLES}
