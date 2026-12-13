"""Application settings, read from environment variables and an optional ``backend/.env`` file.

Secrets (database URLs contain passwords) are held as ``SecretStr`` so they never appear in
``repr()``, logs or validation error messages (``hide_input_in_errors``).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"

REQUIRED_DRIVER = "mysql+pymysql"
DEFAULT_DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"]


def parse_mysql_url(raw: str, *, field: str) -> URL:
    """Validate that ``raw`` is a MySQL/PyMySQL URL with a database name. Never echoes the URL."""
    try:
        url = make_url(raw)
    except ArgumentError:
        raise ValueError(f"{field} is not a valid SQLAlchemy URL") from None
    if url.drivername != REQUIRED_DRIVER:
        raise ValueError(
            f"{field} must use the '{REQUIRED_DRIVER}' driver (MySQL 8 via PyMySQL); got '{url.drivername}'"
        )
    if not url.database:
        raise ValueError(f"{field} must include a database name, e.g. .../nishjay_dev")
    if not url.host:
        raise ValueError(f"{field} must include a host")
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,  # validation errors must never print a URL containing a password
    )

    app_env: Literal["development", "test", "production"] = "development"

    database_url: SecretStr | None = None
    test_database_url: SecretStr | None = None

    cors_origins: Annotated[list[str], NoDecode] = Field(default_factory=lambda: list(DEFAULT_DEV_ORIGINS))

    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_pool_recycle_seconds: int = Field(default=1800, ge=60, le=28800)
    db_connect_timeout_seconds: int = Field(default=5, ge=1, le=60)

    # --- Authentication & sessions (Task 01C) ---
    # Opaque session token in an HttpOnly cookie. When the cookie is Secure the name gets the
    # "__Host-" prefix (browser-enforced: Secure, Path=/, no Domain).
    session_cookie_name: str = Field(default="nishjay_session", pattern=r"^[A-Za-z0-9_-]{1,40}$")
    # None = automatic: Secure in production, not Secure in development/test (local http://).
    session_cookie_secure: bool | None = None
    session_idle_timeout_minutes: int = Field(default=30, ge=1, le=24 * 60)
    session_absolute_timeout_hours: int = Field(default=8, ge=1, le=7 * 24)

    login_max_failures_per_account: int = Field(default=5, ge=1, le=100)
    login_max_failures_per_ip: int = Field(default=20, ge=1, le=10_000)
    login_failure_window_minutes: int = Field(default=15, ge=1, le=24 * 60)

    password_min_length: int = Field(default=12, ge=8, le=128)
    # Argon2id cost (argon2-cffi RFC 9106 "low memory" profile by default: t=3, m=64 MiB, p=4).
    argon2_time_cost: int = Field(default=3, ge=1, le=10)
    argon2_memory_kib: int = Field(default=65536, ge=1024, le=1_048_576)
    argon2_parallelism: int = Field(default=4, ge=1, le=16)

    # --- Admin CSV uploads (Task 04) ---
    dataset_max_upload_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024)
    dataset_max_rows: int = Field(default=5000, ge=1, le=50_000)

    # --- AI privacy gateway (Task 05). Optional: without a key the assistant reports "model not configured". ---
    # The key stays on the server (never logged, never sent to the browser); only sanitised text reaches the model.
    groq_api_key: SecretStr | None = None
    groq_model: str = Field(default="openai/gpt-oss-20b", pattern=r"^[A-Za-z0-9._:/-]{1,100}$")
    groq_base_url: str = Field(default="https://api.groq.com/openai/v1", pattern=r"^https://[A-Za-z0-9.-]+(/[A-Za-z0-9._/-]*)?$")
    ai_timeout_seconds: int = Field(default=20, ge=1, le=120)

    # --- Data Analyst queries (Task 06) ---
    analyst_max_rows: int = Field(default=1000, ge=10, le=10_000)  # rows returned by one query
    analyst_max_export_rows: int = Field(default=5000, ge=10, le=50_000)
    analyst_query_timeout_ms: int = Field(default=5000, ge=1, le=60_000)  # MySQL MAX_EXECUTION_TIME per statement
    analyst_min_group_size: int = Field(default=5, ge=2, le=100)  # aggregates: smaller groups are suppressed
    analyst_queries_per_10_min: int = Field(default=60, ge=1, le=10_000)

    # --- Fraud investigations (Task 08) ---
    # Where executions and knowledge-document processing run. "auto": a worker thread inside the API process, except
    # under APP_ENV=test (tests drive the worker explicitly); "embedded": always in-process; "external": only a separate
    # `python -m app.fraud.worker` process picks up work. All state is in MySQL, so a restart never loses a queued run.
    investigation_worker: Literal["auto", "embedded", "external"] = "auto"
    investigation_poll_seconds: float = Field(default=1.0, ge=0.1, le=30)
    investigation_timeout_seconds: int = Field(default=120, ge=5, le=3600)  # one execution, start to finish
    investigation_stale_seconds: int = Field(default=90, ge=10, le=3600)  # running without a heartbeat -> interrupted
    investigation_max_retries: int = Field(default=3, ge=0, le=20)
    investigation_max_batch: int = Field(default=50, ge=1, le=500)
    # Optional pause between workflow steps so live progress can be followed in a demo. 0 = none (default).
    investigation_step_delay_ms: int = Field(default=0, ge=0, le=5000)
    # Knowledge base (RAG). Retrieval uses sparse feature-hashed term vectors scored with BM25 (lexical, not neural).
    knowledge_max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=15 * 1024 * 1024)
    knowledge_max_pages: int = Field(default=300, ge=1, le=2000)
    knowledge_chunk_chars: int = Field(default=1200, ge=200, le=8000)
    knowledge_chunk_overlap: int = Field(default=150, ge=0, le=2000)
    knowledge_embedding_provider: Literal["hashing-bm25"] = "hashing-bm25"
    knowledge_embedding_dim: int = Field(default=1 << 18, ge=1 << 10, le=1 << 24)

    # --- Relocated application tables (see app/db/relocation.py). Empty = the models' own names. ---
    # Format: customers=legacy_YYYYMMDD_HHMMSS_customers,accounts=...  Refused for *_test databases.
    app_table_overrides: Annotated[dict[str, str], NoDecode] = Field(default_factory=dict)

    @field_validator("database_url", "test_database_url", "groq_api_key", mode="before")
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("database_url", "test_database_url")
    @classmethod
    def _validate_mysql_url(cls, v: SecretStr | None, info) -> SecretStr | None:
        if v is not None:
            parse_mysql_url(v.get_secret_value(), field=info.field_name.upper())
        return v

    @field_validator("app_table_overrides", mode="before")
    @classmethod
    def _parse_overrides(cls, v: object) -> object:
        if isinstance(v, str):
            out: dict[str, str] = {}
            for part in (p.strip() for p in v.split(",") if p.strip()):
                if "=" not in part:
                    raise ValueError("APP_TABLE_OVERRIDES must be name=target pairs separated by commas")
                key, target = (s.strip() for s in part.split("=", 1))
                out[key] = target
            return out
        return v

    @field_validator("app_table_overrides")
    @classmethod
    def _check_overrides(cls, v: dict[str, str]) -> dict[str, str]:
        from app.db.relocation import validate  # local: relocation imports the models

        return validate(v)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("cors_origins")
    @classmethod
    def _validate_origins(cls, origins: list[str]) -> list[str]:
        for o in origins:
            if "*" in o:
                raise ValueError("CORS_ORIGINS must list explicit origins; wildcards are not allowed")
            parts = urlsplit(o)
            if parts.scheme not in ("http", "https") or not parts.netloc or parts.path not in ("", "/"):
                raise ValueError(f"Invalid CORS origin '{o}': use scheme://host[:port] with no path")
        return [o.rstrip("/") for o in origins]

    @model_validator(mode="after")
    def _cross_checks(self) -> Settings:
        if self.test_database_url is not None:
            test_url = make_url(self.test_database_url.get_secret_value())
            if not test_url.database.endswith("_test"):
                raise ValueError(
                    "TEST_DATABASE_URL database name must end with '_test' "
                    "(integration tests create and drop tables in it)"
                )
            if self.database_url is not None:
                main = make_url(self.database_url.get_secret_value())
                if (main.host, main.port, main.database) == (test_url.host, test_url.port, test_url.database):
                    raise ValueError("TEST_DATABASE_URL must point to a different database than DATABASE_URL")
        if self.app_env == "production" and self.database_url is None:
            raise ValueError("DATABASE_URL is required when APP_ENV=production")
        if self.app_env == "production" and self.session_cookie_secure is False:
            raise ValueError("SESSION_COOKIE_SECURE cannot be false when APP_ENV=production")
        if self.session_idle_timeout_minutes > self.session_absolute_timeout_hours * 60:
            raise ValueError("SESSION_IDLE_TIMEOUT_MINUTES cannot exceed SESSION_ABSOLUTE_TIMEOUT_HOURS")
        # OWASP minimum for Argon2id is m=19 MiB, t=2. Cheaper settings are allowed only for automated tests.
        if self.app_env != "test" and (self.argon2_memory_kib < 19_456 or self.argon2_time_cost < 2):
            raise ValueError("Argon2 cost below the OWASP minimum (19456 KiB, t=2) is only allowed when APP_ENV=test")
        return self

    # --- session cookie helpers ---
    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.app_env == "production"

    @property
    def cookie_name(self) -> str:
        return f"__Host-{self.session_cookie_name}" if self.cookie_secure else self.session_cookie_name

    # --- helpers that never expose the password ---
    @property
    def database_configured(self) -> bool:
        return self.database_url is not None

    def safe_database_label(self) -> str:
        """Human-readable target for logs: driver://host:port/db (no user, no password)."""
        if self.database_url is None:
            return "<not configured>"
        u = make_url(self.database_url.get_secret_value())
        return f"{u.drivername}://{u.host}:{u.port or 3306}/{u.database}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
