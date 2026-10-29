"""FastAPI dependencies shared by route modules."""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import Database
from app.privacy import PrivacyEngine
from app.services.protected_data import ProtectedDataService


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
