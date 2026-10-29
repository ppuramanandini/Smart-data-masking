"""FastAPI dependencies shared by route modules."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import ApiError
from app.db.session import Database
from app.privacy import PrivacyEngine
from app.services.admin_errors import AdminError
from app.services.datasets import DatasetService
from app.services.monitoring import MonitoringService
from app.services.policy_admin import PolicyAdminService
from app.services.protected_data import ProtectedDataService
from app.services.user_admin import UserAdminService


def get_datasets(request: Request) -> DatasetService:
    return request.app.state.datasets


def get_policy_admin(request: Request) -> PolicyAdminService:
    return request.app.state.policy_admin


def get_user_admin(request: Request) -> UserAdminService:
    return request.app.state.user_admin


def get_monitoring(request: Request) -> MonitoringService:
    return request.app.state.monitoring


def admin_api_error(exc: AdminError, **extra: object) -> ApiError:
    """An Admin service error as an API response: fixed detail, code, optional ``errors`` and ``ref_id``."""
    body: dict[str, object] = dict(extra)
    if exc.errors is not None:
        body.setdefault("errors", exc.errors)
    if exc.ref_id is not None:
        body["ref_id"] = exc.ref_id
    return ApiError(exc.status_code, exc.code, exc.detail, extra=body)


def get_privacy(request: Request) -> PrivacyEngine:
    """The application's privacy engine. Routes that return business data must pass it through this."""
    return request.app.state.privacy


def get_protected_data(request: Request) -> ProtectedDataService:
    """Privacy-protected business-data reads (Task 03): the only way routes reach the business tables."""
    return request.app.state.protected_data


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_database(request: Request) -> Database:
    return request.app.state.database


def get_db(request: Request) -> Iterator[Session]:
    """Per-request SQLAlchemy session (rolled back on error, always closed).

    Not used by any route yet; future feature routes depend on it.
    """
    yield from get_database(request).session_scope()
