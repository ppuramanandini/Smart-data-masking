"""Alembic environment.

URL resolution order:
1. ``config.attributes["database_url"]`` (set programmatically by the test suite)
2. ``DATABASE_URL`` from the environment / backend/.env (via ``app.core.config.Settings``)

Offline mode (``alembic upgrade head --sql``) needs no database or credentials: it renders MySQL DDL
to stdout using a dialect-only URL when DATABASE_URL is not set.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context

import app.models  # noqa: F401  (registers all tables on Base.metadata)
from app.core.config import Settings, parse_mysql_url
from app.db.base import Base
from app.db.session import build_engine

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata

OFFLINE_DIALECT_URL = "mysql+pymysql://"


def _resolve_url() -> str | None:
    explicit = config.attributes.get("database_url")
    if explicit:
        parse_mysql_url(explicit, field="database_url")
        return explicit
    settings = Settings()
    return settings.database_url.get_secret_value() if settings.database_url else None


def _common_options() -> dict:
    return {
        "target_metadata": target_metadata,
        "compare_type": True,
        "compare_server_default": False,
        "render_as_batch": False,
    }


def run_migrations_offline() -> None:
    url = _resolve_url() or OFFLINE_DIALECT_URL
    context.configure(url=url, literal_binds=True, dialect_opts={"paramstyle": "named"}, **_common_options())
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _resolve_url()
    if url is None:
        raise SystemExit(
            "DATABASE_URL is not set. Copy backend/.env.example to backend/.env and fill it in, "
            "or set the DATABASE_URL environment variable."
        )
    connectable = build_engine(url, Settings(_env_file=None), null_pool=True)
    try:
        with connectable.connect() as connection:
            context.configure(connection=connection, **_common_options())
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
