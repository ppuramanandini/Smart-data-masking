"""/api/v1/source-datasets: the nine imported source-dataset tables, read through the privacy engine (Task 09).

* ``GET /api/v1/source-datasets``: the datasets the caller may open, each with its real columns (in table order) and the
  caller's effective decision per column (allowed, masking strategy, explanation; unclassified columns are denied).
* ``GET /api/v1/source-datasets/{dataset}/records?limit=&offset=``: one page, ordered by the table's primary key, with
  only the allowed columns, masked on the server, plus the total row count.
* ``GET /api/v1/source-datasets/{dataset}/records/{key}``: one record by primary key (the key must be visible unmasked).

Any signed-in role may call these; each dataset is gated by the caller's EXISTING dataset permission and record scope,
and every field by the saved policy (default deny). Reads and refusals are audited as ``data_access``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.encoders import jsonable_encoder

from app.api.deps import admin_api_error
from app.auth.dependencies import require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.privacy import Principal
from app.services.protected_data import DataAccessError
from app.services.source_data import MAX_LIMIT, SourceDataService
from app.services.workspace_errors import AdminError

PREFIX = "/api/v1/source-datasets"
router = APIRouter(prefix=PREFIX, tags=["source datasets"])
Me = Annotated[SessionContext, Depends(require_permission(Permission.SESSION_READ))]
Name = Annotated[str, Path(pattern=r"^[a-z_]{1,40}$")]


def _svc(request: Request) -> SourceDataService:
    return request.app.state.source_data


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return jsonable_encoder(fn(*args, **kwargs))
    except AdminError as exc:
        raise admin_api_error(exc) from None
    except DataAccessError as exc:
        raise ApiError(exc.status_code, exc.code, exc.detail) from None


@router.get("")
def datasets(ctx: Me, svc: SourceDataService = Depends(_svc)) -> list[dict[str, Any]]:
    return _call(svc.datasets, Principal.from_session(ctx))


@router.get("/{dataset}/records")
def records(
    dataset: Name, request: Request, ctx: Me, limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 25,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0, svc: SourceDataService = Depends(_svc),
) -> dict[str, Any]:  # fmt: skip
    return _call(svc.page, Principal.from_session(ctx), dataset, limit=limit, offset=offset, request=request)


@router.get("/{dataset}/records/{key}")
def record(
    dataset: Name, key: Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")], request: Request, ctx: Me,
    svc: SourceDataService = Depends(_svc),
) -> dict[str, Any]:  # fmt: skip
    return _call(svc.record, Principal.from_session(ctx), dataset, key, request=request)
