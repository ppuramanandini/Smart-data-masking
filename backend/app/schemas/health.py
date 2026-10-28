from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    environment: str


class DatabaseHealthResponse(BaseModel):
    """Connectivity only. Never contains the URL, user name, host or driver error text."""

    database: Literal["ok", "unreachable", "not_configured"]
    dialect: Literal["mysql"] = "mysql"
    server_version: str | None = None
    latency_ms: float | None = None
    error_type: str | None = None
