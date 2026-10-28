from fastapi import APIRouter, Depends, Response, status

from app import __version__
from app.api.deps import get_database, get_settings_dep
from app.core.config import Settings
from app.db.session import Database
from app.schemas.health import DatabaseHealthResponse, HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
def health(settings: Settings = Depends(get_settings_dep)) -> HealthResponse:
    """Liveness: the API process is up. Does not touch the database."""
    return HealthResponse(status="ok", service="nishjay-backend", version=__version__, environment=settings.app_env)


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    responses={503: {"model": DatabaseHealthResponse, "description": "Database not configured or unreachable"}},
)
def health_db(
    response: Response,
    database: Database = Depends(get_database),
    settings: Settings = Depends(get_settings_dep),
) -> DatabaseHealthResponse:
    """Readiness: runs ``SELECT VERSION()``. Returns 503 when the database is not usable."""
    result = database.check()
    if result.status != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return DatabaseHealthResponse(
        database=result.status,
        # The exact server version is useful locally but is not disclosed in production.
        server_version=result.server_version if settings.app_env != "production" else None,
        latency_ms=result.latency_ms,
        error_type=result.error_type if settings.app_env != "production" else None,
    )
