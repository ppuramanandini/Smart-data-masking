from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.auth.passwords import MAX_PASSWORD_LENGTH


class LoginRequest(BaseModel):
    # extra="forbid": a client-supplied "role" (or anything else) is rejected, never interpreted.
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    role_label: str


class SessionOut(BaseModel):
    """Never contains the session token or a password hash. The CSRF token is returned so the SPA can
    keep it in memory and echo it in the X-CSRF-Token header; it is useless without the HttpOnly cookie."""

    user: UserOut
    permissions: list[str]
    csrf_token: str
    idle_expires_at: datetime
    absolute_expires_at: datetime


class AuditEventOut(BaseModel):
    id: int
    occurred_at: datetime
    event_type: str
    outcome: str
    actor_user_id: int | None
    actor_role: str | None
    target_user_id: int | None
    reason: str | None
    permission: str | None
    request_id: str | None
    http_method: str | None
    path: str | None
    resource: str | None = None
    operation: str | None = None
    record_id: str | None = None


class RevokeSessionsOut(BaseModel):
    user_id: int
    revoked: int
