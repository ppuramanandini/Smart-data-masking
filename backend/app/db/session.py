"""Database engine and session handling.

The engine is created lazily, so the API starts (and ``/health`` answers) even when no database is
configured. Connection errors are reduced to an error *class name* before they are logged or
returned: driver messages can contain user names and host details.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.core.config import Settings

log = logging.getLogger("nishjay.db")


class DatabaseNotConfiguredError(RuntimeError):
    """Raised when database access is attempted but DATABASE_URL is not set."""


def build_engine(url: SecretStr | str, settings: Settings, *, null_pool: bool = False) -> Engine:
    """Create a MySQL engine. ``null_pool=True`` (migrations, CLI tools) opens one connection per use."""
    raw = url.get_secret_value() if isinstance(url, SecretStr) else url
    pool_opts: dict = (
        {"poolclass": NullPool}
        if null_pool
        else {
            "pool_pre_ping": True,  # transparently replace connections MySQL has closed (wait_timeout)
            "pool_recycle": settings.db_pool_recycle_seconds,
            "pool_size": settings.db_pool_size,
            "max_overflow": settings.db_pool_size,
        }
    )
    return create_engine(
        raw,
        **pool_opts,
        hide_parameters=True,  # never put bound values (possible PII) into exception text or logs
        connect_args={
            "connect_timeout": settings.db_connect_timeout_seconds,
            # Timestamps are stored as UTC regardless of the Windows/MySQL server time zone.
            "init_command": "SET time_zone = '+00:00'",
        },
    )


@dataclass(frozen=True)
class DbCheck:
    status: Literal["ok", "unreachable", "not_configured"]
    server_version: str | None = None
    latency_ms: float | None = None
    error_type: str | None = None


class Database:
    """Owns one lazily created engine + session factory for an application instance."""

    def __init__(self, settings: Settings, url: SecretStr | None = None) -> None:
        self._settings = settings
        self._url = url if url is not None else settings.database_url
        self._engine: Engine | None = None
        self._sessionmaker: sessionmaker[Session] | None = None

    @property
    def configured(self) -> bool:
        return self._url is not None

    @property
    def engine(self) -> Engine:
        if self._url is None:
            raise DatabaseNotConfiguredError("DATABASE_URL is not set")
        if self._engine is None:
            self._engine = build_engine(self._url, self._settings)
        return self._engine

    @property
    def engine_created(self) -> bool:
        return self._engine is not None

    def sessionmaker(self) -> sessionmaker[Session]:
        if self._sessionmaker is None:
            self._sessionmaker = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        return self._sessionmaker

    def session_scope(self) -> Iterator[Session]:
        """Yield a session; roll back if the caller raises; always close."""
        session = self.sessionmaker()()
        try:
            yield session
        except BaseException:
            session.rollback()
            raise
        finally:
            session.close()

    def check(self) -> DbCheck:
        if not self.configured:
            return DbCheck(status="not_configured")
        started = time.perf_counter()
        try:
            with self.engine.connect() as conn:
                version = conn.execute(text("SELECT VERSION()")).scalar_one()
        except SQLAlchemyError as exc:
            err = type(getattr(exc, "orig", None) or exc).__name__
            log.warning("Database connectivity check failed (%s) for %s", err, self._settings.safe_database_label())
            return DbCheck(status="unreachable", error_type=err)
        return DbCheck(
            status="ok",
            server_version=str(version),
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
        )

    def dispose(self) -> None:
        if self._engine is not None:
            self._engine.dispose()
            self._engine = None
            self._sessionmaker = None
