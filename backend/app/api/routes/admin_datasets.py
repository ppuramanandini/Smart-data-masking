"""/api/v1/admin/datasets: CSV upload, PII scan summary, preview, import and discard (Administrator only).

Upload contract (no multipart): ``POST /api/v1/admin/datasets?resource=<table>&display_name=<name>
[&filename=<name>.csv|.xlsx]`` with the raw file as the body and ``Content-Type: text/csv`` (``charset=utf-8``
or no charset) or, since Task 10, the Excel workbook type (first visible worksheet; see ``app.services.xlsx_import``).
``resource=auto`` picks the target from the header row (a business table, an imported source dataset, else the
PII review). The body is refused before it is read when ``Content-Length`` exceeds the limit, and
reading stops as soon as the limit is passed when it is not declared (413). See
``app.services.datasets`` for the two-phase workflow, retry and duplicate rules.

Responses: 201 + the dataset and a masked preview when the file passed validation; 422
``validation_failed`` with the registered (rejected) dataset id and its problem list otherwise.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status
from starlette.concurrency import run_in_threadpool

from app.api.deps import admin_api_error, get_datasets
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.models.enums import DatasetStatus
from app.privacy import Principal
from app.privacy.catalog import field_spec
from app.privacy.source_catalog import SOURCE_TABLES, field_of
from app.schemas.admin import (
    MAX_ID,
    DatasetOut,
    DatasetPage,
    DatasetQuery,
    ImportColumnOut,
    ImportFormatOut,
    ImportOut,
    ImportResourceOut,
    PiiFindingPage,
    PiiFindingQuery,
    PiiFindingRowOut,
    PreviewOut,
    SourceFormatOut,
    UploadOut,
    UploadQuery,
)
from app.services.admin_errors import AdminError
from app.services.csv_import import IMPORT_SPECS
from app.services.datasets import DatasetService, ImportFailed
from app.services.xlsx_import import XLSX_MEDIA_TYPE

router = APIRouter(prefix="/api/v1/admin", tags=["admin: datasets"])
CSV_MEDIA_TYPES = ("text/csv", "application/csv")
MEDIA = {**dict.fromkeys(CSV_MEDIA_TYPES, "csv"), XLSX_MEDIA_TYPE: "xlsx"}
DatasetId = Annotated[int, Path(ge=1, le=MAX_ID)]
MANAGE = Permission.DATASETS_MANAGE
ERRORS = {
    401: {"description": "Not signed in"},
    403: {"description": "Not an administrator, or CSRF / Origin check failed"},
    404: {"description": "No such dataset"},
    409: {"description": "Duplicate upload, or the dataset's status does not allow the action"},
    413: {"description": "File larger than DATASET_MAX_UPLOAD_BYTES"},
    415: {"description": "Not text/csv (UTF-8) or an Excel .xlsx workbook"},
    422: {"description": "Validation or import failed (row, column and code only; never cell values)"},
    503: {"description": "Database unavailable; nothing was changed"},
}


def _media(header: str) -> str | None:
    """``csv`` / ``xlsx`` for an accepted Content-Type, else None."""
    parts = [p.strip().lower() for p in header.split(";")]
    media = MEDIA.get(parts[0])
    if media != "csv":
        return media
    params = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
    return media if params.get("charset", "utf-8").strip('"') in ("utf-8", "utf8") else None


async def _read_capped(request: Request, limit: int) -> bytes | None:
    """The body, or None as soon as it exceeds ``limit`` bytes."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("/datasets/import-format", response_model=ImportFormatOut)
def import_format(
    _: SessionContext = Depends(require_permission(MANAGE)), service: DatasetService = Depends(get_datasets)
) -> ImportFormatOut:
    """What an upload may contain: target tables, their importable columns and rules, size and row limits."""
    resources = []
    for name, spec in IMPORT_SPECS.items():
        cols = []
        for c in spec.columns.values():
            fs = field_spec(name, c.name)
            cols.append(ImportColumnOut(
                name=c.name, type=c.kind, required=c.required, max_length=c.max_length, choices=list(c.choices),
                references=c.references, unique=c.unique, allowed_roles=list(c.staff_roles),
                sensitivity=fs.sensitivity.value if fs is not None and fs.sensitivity is not None else None,
            ))  # fmt: skip
        resources.append(ImportResourceOut(resource=name, columns=cols))
    sources = [
        SourceFormatOut(resource=t.resource, table=t.name, label=t.label, columns=[field_of(c) for c in t.columns])
        for t in SOURCE_TABLES.values()
    ]
    return ImportFormatOut(
        max_upload_bytes=service.max_bytes, max_rows=service.max_rows, media_types=list(MEDIA), resources=resources,
        sources=sources,
    )  # fmt: skip


@router.post(
    "/datasets", response_model=UploadOut, status_code=status.HTTP_201_CREATED, responses=ERRORS,
    openapi_extra={"requestBody": {"required": True, "content": {
        m: {"schema": {"type": "string", "format": "binary"}} for m in ("text/csv", XLSX_MEDIA_TYPE)
    }}},
)  # fmt: skip
async def upload_dataset(
    request: Request,
    q: Annotated[UploadQuery, Query()],
    ctx: SessionContext = Depends(require_permission(MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    service: DatasetService = Depends(get_datasets),
) -> UploadOut:
    """Validate, scan and register a CSV or Excel file for ``resource``. Nothing reaches a business table until
    ``POST /datasets/{id}/import``; PII-review and source-dataset uploads are never imported."""
    actor = Principal.from_session(ctx)
    media = _media(request.headers.get("content-type", ""))
    if media is None:
        await run_in_threadpool(service.audit_refused_upload, actor, q.resource.value, "unsupported_media_type", request)
        raise ApiError(415, "unsupported_media_type", "Upload the file as CSV (UTF-8) or as an Excel workbook (.xlsx).")
    data = await _read_capped(request, service.max_bytes)
    if data is None:
        await run_in_threadpool(service.audit_refused_upload, actor, q.resource.value, "too_large", request)
        raise ApiError(413, "file_too_large", f"The file is larger than the limit of {service.max_bytes} bytes.")
    try:
        result = await run_in_threadpool(
            lambda: service.upload(actor, q.resource.value, q.display_name, q.filename, data, request, media=media)
        )
    except AdminError as exc:
        raise admin_api_error(exc) from None
    finally:
        data = b""  # noqa: F841  (drop the file content as early as possible)
    dataset = DatasetOut.from_row(result.dataset)
    if dataset.status is DatasetStatus.REJECTED:
        raise ApiError(
            422, "validation_failed", "The file was rejected and nothing was staged. Fix the listed problems and upload it again.",
            extra={"ref_id": dataset.id, "error_count": dataset.error_count, "errors": [e.model_dump() for e in dataset.errors]},
        )  # fmt: skip
    return UploadOut(dataset=dataset, preview=PreviewOut(columns=dataset.columns, rows=result.preview))


@router.get("/datasets", response_model=DatasetPage)
def list_datasets(
    q: Annotated[DatasetQuery, Query()],
    _: SessionContext = Depends(require_permission(MANAGE)),
    service: DatasetService = Depends(get_datasets),
) -> DatasetPage:
    """Newest first. PII findings are only in the detail response."""
    items, more = service.list(
        status=q.status.value if q.status else None, resource=q.resource.value if q.resource else None,
        search=q.q, pii_scan_status=q.pii_scan_status.value if q.pii_scan_status else None, limit=q.limit, offset=q.offset,
    )  # fmt: skip
    return DatasetPage(items=[DatasetOut.from_row(d) for d in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/pii-findings", response_model=PiiFindingPage)
def list_pii_findings(
    q: Annotated[PiiFindingQuery, Query()],
    _: SessionContext = Depends(require_permission(MANAGE)),
    service: DatasetService = Depends(get_datasets),
) -> PiiFindingPage:
    """PII scan summaries of all datasets (newest first): dataset, column, category, match type, counts,
    scan status and time. Pattern-based detection; values are never stored, so none can be returned."""
    items, more = service.findings(
        resource=q.resource.value if q.resource else None, dataset_id=q.dataset_id, category=q.category,
        requires_review=q.requires_review, limit=q.limit, offset=q.offset,
    )  # fmt: skip
    return PiiFindingPage(items=[PiiFindingRowOut(**r) for r in items], limit=q.limit, offset=q.offset, has_more=more)


@router.get("/datasets/{dataset_id}", response_model=DatasetOut, responses=ERRORS)
def get_dataset(
    dataset_id: DatasetId,
    _: SessionContext = Depends(require_permission(MANAGE)),
    service: DatasetService = Depends(get_datasets),
) -> DatasetOut:
    """Metadata, validation problems and the PII scan summary (counts only)."""
    try:
        return DatasetOut.from_row(service.get(dataset_id))
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.get("/datasets/{dataset_id}/preview", response_model=PreviewOut, responses=ERRORS)
def preview_dataset(
    dataset_id: DatasetId,
    _: SessionContext = Depends(require_permission(MANAGE)),
    service: DatasetService = Depends(get_datasets),
) -> PreviewOut:
    """First rows of a staged dataset, masked (personal-data columns hidden, text sanitised)."""
    try:
        p = service.preview(dataset_id)
    except AdminError as exc:
        raise admin_api_error(exc) from None
    return PreviewOut(columns=p["columns"], rows=p["rows"])


@router.post("/datasets/{dataset_id}/import", response_model=ImportOut, responses=ERRORS)
def import_dataset(
    dataset_id: DatasetId,
    request: Request,
    ctx: SessionContext = Depends(require_permission(MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    service: DatasetService = Depends(get_datasets),
) -> ImportOut:
    """Write every staged row to the target table in one transaction. Safe to retry: an imported dataset
    is returned unchanged with ``replayed: true``; a failed import imports nothing and can be retried."""
    try:
        dataset, replayed = service.import_dataset(Principal.from_session(ctx), dataset_id, request)
    except ImportFailed as exc:
        failed = DatasetOut.from_row(service.get(dataset_id))
        raise admin_api_error(exc, error_count=failed.error_count, errors=[e.model_dump() for e in failed.errors]) from None
    except AdminError as exc:
        raise admin_api_error(exc) from None
    return ImportOut(dataset=DatasetOut.from_row(dataset), replayed=replayed)


@router.post("/datasets/{dataset_id}/discard", response_model=DatasetOut, responses=ERRORS)
def discard_dataset(
    dataset_id: DatasetId,
    request: Request,
    ctx: SessionContext = Depends(require_permission(MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    service: DatasetService = Depends(get_datasets),
) -> DatasetOut:
    """Withdraw a dataset that was not imported: staged rows are deleted and the file may be uploaded again.
    Imported data is never deleted by this endpoint."""
    try:
        return DatasetOut.from_row(service.discard(Principal.from_session(ctx), dataset_id, request))
    except AdminError as exc:
        raise admin_api_error(exc) from None
