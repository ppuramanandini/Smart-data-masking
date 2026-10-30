"""/api/v1/knowledge: the Knowledge Base (Task 08) for fraud investigators and administrators.

``knowledge:view`` lists documents and retrieves passages (only INDEXED documents whose ``allowed_roles`` include the
caller's role; checked on every retrieval). ``knowledge:manage`` uploads, reprocesses and archives.

Upload contract (no multipart, like the Task 04 CSV upload): ``POST /api/v1/knowledge?filename=<name>&category=<c>
[&title=<t>][&roles=fraud,admin]`` with the raw file bytes as the body (any Content-Type; the CONTENT decides the type).
One file per request; the page uploads several files one after the other. The body is refused before it is read when
``Content-Length`` exceeds the limit, and reading stops as soon as the limit is passed (413).
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request, status
from fastapi.encoders import jsonable_encoder
from pydantic import StringConstraints
from starlette.concurrency import run_in_threadpool

from app.api.deps import admin_api_error
from app.api.routes.admin_datasets import _read_capped
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.fraud.knowledge.service import KnowledgeService, Upload
from app.privacy import Principal
from app.schemas import fraud as f
from app.schemas.support import MAX_ID
from app.services.workspace_errors import AdminError

PREFIX = "/api/v1/knowledge"
router = APIRouter(prefix=PREFIX, tags=["knowledge base"])
View = Annotated[SessionContext, Depends(require_permission(Permission.KNOWLEDGE_VIEW))]
Manage = Annotated[SessionContext, Depends(require_permission(Permission.KNOWLEDGE_MANAGE))]
Csrf = Annotated[SessionContext, Depends(require_csrf)]
Rid = Annotated[int, Path(ge=1, le=MAX_ID)]


def _svc(request: Request) -> KnowledgeService:
    request.app.state.fraud.ensure_worker()  # processes uploaded documents
    return request.app.state.fraud.knowledge


def _p(ctx: SessionContext) -> Principal:
    return Principal.from_session(ctx)


def _call(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.get("", response_model=f.KnowledgePage)
def list_documents(q: Annotated[f.KnowledgeQuery, Query()], ctx: View, svc: KnowledgeService = Depends(_svc)) -> f.KnowledgePage:
    items, more, counts = _call(svc.list, _p(ctx), q=q.q, category=q.category, status=q.status, limit=q.limit, offset=q.offset)
    return f.KnowledgePage.model_validate(jsonable_encoder({"items": items, "limit": q.limit, "offset": q.offset, "has_more": more, "status_counts": counts}))


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload(
    request: Request, ctx: Manage, _c: Csrf, svc: KnowledgeService = Depends(_svc),
    filename: Annotated[str, StringConstraints(min_length=1, max_length=255)] = Query(...),
    category: f.KbCategory = Query(...),
    title: Annotated[str, StringConstraints(min_length=1, max_length=200)] | None = Query(None),
    roles: Annotated[str, StringConstraints(max_length=64, pattern=r"^[a-z,]+$")] | None = Query(None),
) -> dict[str, Any]:  # fmt: skip
    """Store one document (status ``uploaded``); the worker validates, extracts, chunks and indexes it."""
    principal = _p(ctx)
    data = await _read_capped(request, svc._settings.knowledge_max_upload_bytes)
    if data is None:
        raise ApiError(413, "file_too_large", f"The file is larger than the limit of {svc._settings.knowledge_max_upload_bytes} bytes.")
    try:
        results = await run_in_threadpool(
            svc.upload, principal, [Upload(filename, data)], category=category, title=title,
            allowed_roles=[r for r in roles.split(",") if r] if roles else None, request=request,
        )  # fmt: skip
    except AdminError as exc:
        raise admin_api_error(exc) from None
    result = results[0]
    if result["error"] == "duplicate_document":
        raise ApiError(409, "duplicate_document", "This exact file is already stored for this document.", extra={"ref_id": result.get("ref_id")})
    if result["error"]:
        raise ApiError(422, "document_rejected", "The file was rejected and nothing was stored.", extra={"reason": result["error"], "filename": result["filename"]})
    return jsonable_encoder(result)


@router.get("/{document_id}")
def document(document_id: Rid, ctx: View, svc: KnowledgeService = Depends(_svc)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.get, _p(ctx), document_id))


@router.post("/{document_id}/reprocess")
def reprocess(document_id: Rid, request: Request, ctx: Manage, _c: Csrf, svc: KnowledgeService = Depends(_svc)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.reprocess, _p(ctx), document_id, request))


@router.post("/{document_id}/archive")
def archive(document_id: Rid, request: Request, ctx: Manage, _c: Csrf, svc: KnowledgeService = Depends(_svc)) -> dict[str, Any]:
    return jsonable_encoder(_call(svc.archive, _p(ctx), document_id, request))


@router.post("/search")
def search(body: f.KnowledgeSearchIn, request: Request, ctx: View, _c: Csrf, svc: KnowledgeService = Depends(_svc)) -> dict[str, Any]:
    """Retrieval test: the passages an investigation would cite for this text (access-checked, audited, query not stored)."""
    return jsonable_encoder(_call(svc.retrieve, _p(ctx), body.query, k=body.k, categories=body.categories, request=request))
