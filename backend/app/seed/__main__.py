"""CLI: ``python -m app.seed [--customers N] [--random-seed S] [--dry-run]``

Inserts deterministic SYNTHETIC data into the database named by DATABASE_URL.
Run migrations first (``python -m alembic upgrade head``). Never overwrites existing rows.

Exit codes: 0 ok · 2 configuration problem · 3 tables not empty · 4 schema not migrated · 5 database error
"""

from __future__ import annotations

import argparse
import sys

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import Settings
from app.db.session import build_engine
from app.seed.loader import SeedRefused, load
from app.seed.synthetic import DEFAULT_CUSTOMERS, MAX_CUSTOMERS, MIN_CUSTOMERS, generate


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m app.seed", description=__doc__.split("\n\n")[0])
    p.add_argument("--customers", type=int, default=DEFAULT_CUSTOMERS, help=f"{MIN_CUSTOMERS}-{MAX_CUSTOMERS} (default {DEFAULT_CUSTOMERS})")
    p.add_argument("--random-seed", type=int, default=2026, help="same seed = same data (default 2026)")
    p.add_argument("--dry-run", action="store_true", help="generate and print counts without touching the database")
    args = p.parse_args(argv)

    try:
        dataset = generate(args.customers, args.random_seed)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print("Synthetic dataset (fictional people and numbers):")
    for table, n in dataset.counts().items():
        print(f"  {table:<16} {n:>6}")
    if args.dry_run:
        print("Dry run: nothing written.")
        return 0

    try:
        settings = Settings()
    except ValidationError as exc:
        print(f"error: invalid configuration:\n{exc}", file=sys.stderr)
        return 2
    if settings.app_env == "production":
        print("error: refusing to load synthetic data when APP_ENV=production", file=sys.stderr)
        return 2
    if settings.database_url is None:
        print("error: DATABASE_URL is not set (see backend/.env.example)", file=sys.stderr)
        return 2

    print(f"Target: {settings.safe_database_label()}")
    engine = build_engine(settings.database_url, settings, null_pool=True)
    try:
        written = load(engine, dataset)
    except SeedRefused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return exc.exit_code
    except SQLAlchemyError as exc:
        print(f"error: database operation failed ({type(getattr(exc, 'orig', None) or exc).__name__}); nothing was written", file=sys.stderr)
        return 5
    finally:
        engine.dispose()

    print("Seed complete. Rows now in database:")
    for table, n in written.items():
        print(f"  {table:<16} {n:>6}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
