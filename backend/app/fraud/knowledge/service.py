"""Knowledge Base: upload, processing pipeline, versions, access control and retrieval (Task 08).

Pipeline (statuses persisted in ``knowledge_documents.status``):

1. **uploaded**: an authorised user (``knowledge:manage``) uploads one or more files. Cheap checks run at once (name,
   extension, size, content matches extension); the bytes are stored in ``knowledge_files`` with their SHA-256.
2. **validating**: the worker claims the document, re-hashes the stored bytes (integrity) and parses the structure.
3. **processing**: text is extracted with page and section information; personal data is replaced by placeholders
   (``app.privacy.detection.sanitize``) and instruction-like sentences are neutralised; the text is chunked and each
   chunk gets a sparse vector (``embedding``). Chunks are written in one transaction.
4. **indexed** only after that transaction committed (a CHECK constraint requires chunks and ``indexed_at``). Older
   indexed versions of the same document (same ``doc_key``) are archived in the same transaction.
5. **failed** with a fixed reason code on any error (retry with *reprocess*); **archived** documents are never retrieved.

Access control is enforced at RETRIEVAL (and listing), not in the upload form: a role sees a document only if it holds
``knowledge:view`` and the role is in the document's ``allowed_roles``; only indexed documents are searched.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from sqlalchemy import Engine, delete, func, insert, or_, select, update

from app.auth.audit import AuditWriter
from app.auth.permissions import Permission, permissions_for
from app.core.clock import Clock
from app.core.config import Settings
from app.fraud.knowledge import embedding
from app.fraud.knowledge.extract import DocumentRejected, extract, safe_filename, sniff
from app.fraud.knowledge.text import chunk, neutralise
from app.models.enums import (
    AuditEventType,
    AuditOutcome,
    KnowledgeCategory,
    KnowledgeStatus,
    NotificationCategory,
    NotificationLink,
)
from app.models.fraud import KnowledgeChunk, KnowledgeDocument, KnowledgeFile
from app.models.security import AuditEvent
from app.privacy import Principal
from app.privacy.detection import DEFAULT_DETECTOR, sanitize
from app.services.notifications import NotificationService
from app.services.workspace_errors import Conflict, Forbidden, InvalidInput, NotFound

log = logging.getLogger(__name__)
D = KnowledgeDocument.__table__.c
C = KnowledgeChunk.__table__.c
A = AuditEvent.__table__.c
MAX_FILES = 10
DEFAULT_ROLES = ("fraud", "admin")
RETRIEVABLE_ROLES = ("fraud", "admin", "analyst", "support")
# A passage is relevant only if it contains at least this many DISTINCT content words of the query (all of them for a
# shorter query). BM25 then ranks the relevant passages; its absolute value depends on the corpus size, so it is not used
# as a cut-off.
MIN_MATCHED_WORDS = 2
DOC_COLUMNS = (
    D.id, D.doc_key, D.version, D.title, D.category, D.status, D.filename, D.extension, D.mime_type, D.size_bytes, D.sha256,
    D.page_count, D.chunk_count, D.pii_redactions, D.injection_flags, D.allowed_roles, D.error_code, D.processing_attempts,
    D.embedding_model, D.uploaded_by_user_id, D.indexed_at, D.archived_at, D.created_at, D.updated_at,
)  # fmt: skip


@dataclass(frozen=True)
class Upload:
    filename: str
    data: bytes


def doc_key(title: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return key[:80] or "document"


class KnowledgeService:
    def __init__(
        self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings,
        notifications: NotificationService,
    ) -> None:  # fmt: skip
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self._settings = settings
        self._notifications = notifications

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ access

    @staticmethod
    def _can_view(principal: Principal) -> bool:
        return Permission.KNOWLEDGE_VIEW in permissions_for(principal.role)

    @staticmethod
    def _can_manage(principal: Principal) -> bool:
        return Permission.KNOWLEDGE_MANAGE in permissions_for(principal.role)

    def _visible(self, principal: Principal) -> Any:
        """Documents the caller may see: its role is allowed to retrieve them, or it uploaded them (managers)."""
        role_ok = func.json_contains(D.allowed_roles, func.json_quote(principal.role))
        return or_(role_ok, D.uploaded_by_user_id == principal.user_id) if self._can_manage(principal) else role_ok

    # ------------------------------------------------------------------ upload

    def upload(
        self, principal: Principal, files: Sequence[Upload], *, category: str, title: str | None, allowed_roles: Sequence[str] | None,
        request: Request | None,
    ) -> list[dict[str, Any]]:  # fmt: skip
        if not self._can_manage(principal):
            raise Forbidden("forbidden")
        if not 1 <= len(files) <= MAX_FILES:
            raise InvalidInput("invalid_upload", errors=[{"loc": ["files"], "code": "count", "message": f"1-{MAX_FILES} files"}])
        try:
            cat = KnowledgeCategory(category)
        except ValueError:
            raise InvalidInput("invalid_category", errors=[{"loc": ["category"], "code": "unknown", "message": "unknown category"}]) from None
        roles = sorted(set(allowed_roles or DEFAULT_ROLES))
        if not roles or any(r not in RETRIEVABLE_ROLES for r in roles):
            raise InvalidInput("invalid_roles", errors=[{"loc": ["allowed_roles"], "code": "unknown", "message": "unknown role"}])
        if title is not None and len(files) > 1:
            raise InvalidInput("invalid_title", detail="A title can only be given for a single file (multiple files use their names).")
        results = []
        for f in files:
            results.append(self._upload_one(principal, f, cat, title, roles, request))
        return results

    def _upload_one(
        self, principal: Principal, f: Upload, category: KnowledgeCategory, title: str | None, roles: list[str], request: Request | None,
    ) -> dict[str, Any]:  # fmt: skip
        try:
            name, ext = safe_filename(f.filename)
            if len(f.data) > self._settings.knowledge_max_upload_bytes:
                raise DocumentRejected("file_too_large")
            mime = sniff(ext, f.data)
        except DocumentRejected as exc:
            self._audit.record(AuditEventType.KNOWLEDGE_DOCUMENT, AuditOutcome.DENIED, request=request, actor_user_id=principal.user_id,
                               actor_role=principal.role, resource="knowledge_documents", operation="upload", reason=f"rejected:{exc.code}")  # fmt: skip
            return {"filename": _display(f.filename), "error": exc.code, "document": None}
        clean_title = " ".join(sanitize(" ".join((title or name.rsplit(".", 1)[0].replace("_", " ")).split()))[:200].split()) or "Document"
        key = doc_key(clean_title)
        digest = hashlib.sha256(f.data).hexdigest()
        now = self._clock.now()
        with self.engine.begin() as conn:
            rows = conn.execute(select(D.id, D.version, D.sha256).where(D.doc_key == key).with_for_update()).all()
            dup = next((r for r in rows if r.sha256 == digest), None)
            if dup is not None:
                return {"filename": name, "error": "duplicate_document", "document": None, "ref_id": dup.id}
            version = max((r.version for r in rows), default=0) + 1
            doc_id = conn.execute(insert(KnowledgeDocument.__table__).values(
                doc_key=key, version=version, title=clean_title, category=category.value, status=KnowledgeStatus.UPLOADED.value,
                filename=name, extension=ext, mime_type=mime, size_bytes=len(f.data), sha256=digest, chunk_count=0,
                pii_redactions=0, injection_flags=0, allowed_roles=roles, processing_attempts=0,
                uploaded_by_user_id=principal.user_id, created_at=now, updated_at=now,
            )).inserted_primary_key[0]  # fmt: skip
            conn.execute(insert(KnowledgeFile.__table__).values(document_id=doc_id, content=f.data))
            self._audit.record_in(
                conn, AuditEventType.KNOWLEDGE_DOCUMENT, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                actor_role=principal.role, resource="knowledge_documents", operation="upload", record_id=str(doc_id),
                reason=f"uploaded:v{version}",
            )  # fmt: skip
        return {"filename": name, "error": None, "document": self.get(principal, int(doc_id))["document"]}

    # ------------------------------------------------------------------ processing (worker)

    def process_next(self, worker_id: str = "worker") -> bool:
        """Claim ONE uploaded document and process it. Returns False when nothing was waiting."""
        with self.engine.begin() as conn:
            row = conn.execute(
                select(D.id).where(D.status == KnowledgeStatus.UPLOADED.value).order_by(D.id).limit(1).with_for_update(skip_locked=True)
            ).first()
            if row is None:
                return False
            conn.execute(update(KnowledgeDocument.__table__).where(D.id == row.id).values(
                status=KnowledgeStatus.VALIDATING.value, processing_attempts=D.processing_attempts + 1, error_code=None,
                updated_at=self._clock.now(),
            ))  # fmt: skip
        self.process(int(row.id))
        return True

    def recover_stale(self) -> int:
        """Documents left in validating/processing by a stopped worker go back to the queue (processing is idempotent)."""
        with self.engine.begin() as conn:
            return conn.execute(
                update(KnowledgeDocument.__table__)
                .where(D.status.in_([KnowledgeStatus.VALIDATING.value, KnowledgeStatus.PROCESSING.value]))
                .values(status=KnowledgeStatus.UPLOADED.value, updated_at=self._clock.now())
            ).rowcount

    def _set_status(self, doc_id: int, status: KnowledgeStatus, **values: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(KnowledgeDocument.__table__).where(D.id == doc_id).values(status=status.value, updated_at=self._clock.now(), **values))

    def process(self, doc_id: int) -> None:
        with self.engine.connect() as conn:
            doc = conn.execute(select(D.id, D.extension, D.sha256, D.doc_key, D.title, D.uploaded_by_user_id).where(D.id == doc_id)).first()
            content = conn.execute(select(KnowledgeFile.__table__.c.content).where(KnowledgeFile.__table__.c.document_id == doc_id)).scalar()
        if doc is None:
            return
        try:
            if content is None or hashlib.sha256(content).hexdigest() != doc.sha256:
                raise DocumentRejected("integrity_check_failed")
            extracted = extract(doc.extension, content, max_pages=self._settings.knowledge_max_pages)
            self._set_status(doc_id, KnowledgeStatus.PROCESSING, page_count=extracted.page_count)
            redactions = 0
            blocks = []
            for b in extracted.blocks:
                findings = DEFAULT_DETECTOR.detect(b.text)
                redactions += len(findings)
                clean = sanitize(b.text) if findings else b.text
                blocks.append(type(b)(b.page, sanitize(b.section) if b.section else None, clean))
            chunks = chunk(blocks, size=self._settings.knowledge_chunk_chars, overlap=self._settings.knowledge_chunk_overlap)
            neutralised = []
            flags = 0
            for c in chunks:
                text, hits = neutralise(c.text)
                flags += hits
                neutralised.append((c, text, hits > 0 or c.flagged))
            neutralised = [(c, t, fl) for c, t, fl in neutralised if t.strip()]
            if not neutralised:
                raise DocumentRejected("no_extractable_text")
        except DocumentRejected as exc:
            self._fail(doc, exc.code)
            return
        except Exception as exc:  # noqa: BLE001 - never leak parser internals; the code is enough to act on
            log.warning("knowledge processing failed (%s)", type(exc).__name__)
            self._fail(doc, "processing_error")
            return
        now = self._clock.now()
        dim = self._settings.knowledge_embedding_dim
        rows = []
        for ordinal, (c, text, flagged) in enumerate(neutralised, start=1):
            vec = embedding.vectorize(f"{c.section or ''} {text}", dim)
            rows.append({"document_id": doc_id, "ordinal": ordinal, "page": c.page, "section": c.section[:200] if c.section else None,
                         "text": text, "token_count": sum(vec.values()), "flagged": flagged, "vector": embedding.pack(vec),
                         "created_at": now})  # fmt: skip
        with self.engine.begin() as conn:
            conn.execute(delete(KnowledgeChunk.__table__).where(C.document_id == doc_id))
            conn.execute(insert(KnowledgeChunk.__table__), rows)
            older = [r.id for r in conn.execute(
                select(D.id).where(D.doc_key == doc.doc_key, D.id != doc_id, D.status == KnowledgeStatus.INDEXED.value).with_for_update()
            )]  # fmt: skip
            conn.execute(update(KnowledgeDocument.__table__).where(D.id == doc_id).values(
                status=KnowledgeStatus.INDEXED.value, chunk_count=len(rows), pii_redactions=redactions, injection_flags=flags,
                embedding_model=embedding.MODEL_NAME, indexed_at=now, error_code=None, updated_at=now,
            ))  # fmt: skip
            if older:
                conn.execute(update(KnowledgeDocument.__table__).where(D.id.in_(older)).values(
                    status=KnowledgeStatus.ARCHIVED.value, archived_at=now, updated_at=now))  # fmt: skip
            self._audit.record_in(
                conn, AuditEventType.KNOWLEDGE_DOCUMENT, AuditOutcome.SUCCESS, actor_user_id=None, resource="knowledge_documents",
                operation="process", record_id=str(doc_id), reason=f"indexed:{len(rows)}c" + (f":superseded:{len(older)}" if older else ""),
            )  # fmt: skip
            self._notifications.notify(
                conn, doc.uploaded_by_user_id, NotificationCategory.KNOWLEDGE,
                f"Knowledge document #{doc_id} was indexed: {len(rows)} passage(s), {redactions} personal-data item(s) replaced.",
                NotificationLink.DOCUMENT, doc_id,
            )  # fmt: skip

    def _fail(self, doc: Any, code: str) -> None:
        now = self._clock.now()
        with self.engine.begin() as conn:
            conn.execute(delete(KnowledgeChunk.__table__).where(C.document_id == doc.id))
            conn.execute(update(KnowledgeDocument.__table__).where(D.id == doc.id).values(
                status=KnowledgeStatus.FAILED.value, error_code=code, chunk_count=0, indexed_at=None, updated_at=now))  # fmt: skip
            self._audit.record_in(conn, AuditEventType.KNOWLEDGE_DOCUMENT, AuditOutcome.FAILURE, resource="knowledge_documents",
                                  operation="process", record_id=str(doc.id), reason=f"failed:{code}")  # fmt: skip
            self._notifications.notify(conn, doc.uploaded_by_user_id, NotificationCategory.KNOWLEDGE,
                                       f"Knowledge document #{doc.id} could not be processed ({code}).", NotificationLink.DOCUMENT, doc.id)  # fmt: skip

    # ------------------------------------------------------------------ management

    def _manageable(self, conn: Any, principal: Principal, doc_id: int) -> Any:
        if not self._can_manage(principal):
            raise Forbidden("forbidden")
        row = conn.execute(select(D.id, D.status).where(D.id == doc_id, self._visible(principal)).with_for_update()).first()
        if row is None:
            raise NotFound("document_not_found", detail="Document not found.")
        return row

    def reprocess(self, principal: Principal, doc_id: int, request: Request | None) -> dict[str, Any]:
        with self.engine.begin() as conn:
            row = self._manageable(conn, principal, doc_id)
            if row.status != KnowledgeStatus.FAILED.value:
                raise Conflict("invalid_state", detail="Only a document that failed processing can be reprocessed.")
            conn.execute(update(KnowledgeDocument.__table__).where(D.id == doc_id).values(
                status=KnowledgeStatus.UPLOADED.value, error_code=None, updated_at=self._clock.now()))  # fmt: skip
            self._audit.record_in(conn, AuditEventType.KNOWLEDGE_DOCUMENT, AuditOutcome.SUCCESS, request=request,
                                  actor_user_id=principal.user_id, actor_role=principal.role, resource="knowledge_documents",
                                  operation="reprocess", record_id=str(doc_id), reason="reprocess")  # fmt: skip
        return self.get(principal, doc_id)

    def archive(self, principal: Principal, doc_id: int, request: Request | None) -> dict[str, Any]:
        with self.engine.begin() as conn:
            row = self._manageable(conn, principal, doc_id)
            if row.status in (KnowledgeStatus.ARCHIVED.value, KnowledgeStatus.VALIDATING.value, KnowledgeStatus.PROCESSING.value):
                raise Conflict("invalid_state", detail=f"The document is {row.status}; it cannot be archived now.")
            now = self._clock.now()
            conn.execute(update(KnowledgeDocument.__table__).where(D.id == doc_id).values(
                status=KnowledgeStatus.ARCHIVED.value, archived_at=now, updated_at=now))  # fmt: skip
            self._audit.record_in(conn, AuditEventType.KNOWLEDGE_DOCUMENT, AuditOutcome.SUCCESS, request=request,
                                  actor_user_id=principal.user_id, actor_role=principal.role, resource="knowledge_documents",
                                  operation="archive", record_id=str(doc_id), reason="archived")  # fmt: skip
        return self.get(principal, doc_id)

    # ------------------------------------------------------------------ reading

    def list(
        self, principal: Principal, *, q: str | None, category: str | None, status: str | None, limit: int, offset: int,
    ) -> tuple[list[dict[str, Any]], bool, dict[str, int]]:  # fmt: skip
        if not self._can_view(principal):
            raise Forbidden("forbidden")
        query = select(*DOC_COLUMNS).where(self._visible(principal))
        if q:
            like = "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.where(or_(func.lower(D.title).like(like, escape="\\"), func.lower(D.filename).like(like, escape="\\")))
        if category:
            query = query.where(D.category == category)
        if status:
            query = query.where(D.status == status)
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(query.order_by(D.id.desc()).limit(limit + 1).offset(offset))]
            counts = {r.status: int(r.n) for r in conn.execute(
                select(D.status, func.count().label("n")).where(self._visible(principal)).group_by(D.status))}  # fmt: skip
        return rows[:limit], len(rows) > limit, counts

    def get(self, principal: Principal, doc_id: int) -> dict[str, Any]:
        if not self._can_view(principal):
            raise Forbidden("forbidden")
        with self.engine.connect() as conn:
            doc = conn.execute(select(*DOC_COLUMNS).where(D.id == doc_id, self._visible(principal))).first()
            if doc is None:
                raise NotFound("document_not_found", detail="Document not found.")
            chunks = [dict(r._mapping) for r in conn.execute(
                select(C.ordinal, C.page, C.section, C.text, C.token_count, C.flagged).where(C.document_id == doc_id).order_by(C.ordinal).limit(200))]  # fmt: skip
            versions = [dict(r._mapping) for r in conn.execute(
                select(D.id, D.version, D.status, D.created_at).where(D.doc_key == doc.doc_key, self._visible(principal)).order_by(D.version.desc()))]  # fmt: skip
            history = [dict(r._mapping) for r in conn.execute(
                select(A.id, A.occurred_at, A.actor_user_id, A.actor_role, A.operation, A.outcome, A.reason).where(
                    A.resource == "knowledge_documents", A.record_id == str(doc_id)).order_by(A.id.desc()).limit(50))]  # fmt: skip
        return {"document": dict(doc._mapping), "chunks": chunks, "versions": versions, "history": history}

    # ------------------------------------------------------------------ retrieval

    def retrieve(
        self, principal: Principal, query: str, *, k: int = 4, categories: Sequence[str] | None = None, request: Request | None = None,
        audit: bool = True,
    ) -> dict[str, Any]:  # fmt: skip
        """Top passages for ``query`` among INDEXED documents the caller's role may retrieve (access checked here)."""
        if not self._can_view(principal):
            raise Forbidden("forbidden")
        dim = self._settings.knowledge_embedding_dim
        qvec = embedding.vectorize(query, dim)
        qwords = {embedding.feature(w, dim) for w in embedding.words(query)}
        need = min(MIN_MATCHED_WORDS, len(qwords))
        cond = [D.status == KnowledgeStatus.INDEXED.value, func.json_contains(D.allowed_roles, func.json_quote(principal.role))]
        if categories:
            cond.append(D.category.in_(list(categories)))
        with self.engine.connect() as conn:
            rows = conn.execute(select(C.id, C.document_id, C.vector, C.token_count).join(KnowledgeDocument.__table__, D.id == C.document_id).where(*cond)).all()
            vectors = {r.id: embedding.unpack(r.vector) for r in rows}
            ranked = embedding.score(qvec, ((r.id, vectors[r.id], r.token_count) for r in rows))
            picked: list[tuple[int, float]] = []
            per_doc: dict[int, int] = {}
            doc_of = {r.id: r.document_id for r in rows}
            for cid, s in ranked:
                if len(picked) >= k:
                    break
                if not need or sum(1 for f in qwords if f in vectors[cid]) < need:
                    continue
                if per_doc.get(doc_of[cid], 0) >= 2:
                    continue
                per_doc[doc_of[cid]] = per_doc.get(doc_of[cid], 0) + 1
                picked.append((cid, s))
            hits = []
            if picked:
                details = {r.id: r for r in conn.execute(
                    select(C.id, C.document_id, C.ordinal, C.page, C.section, C.text, C.flagged, D.title, D.version, D.category)
                    .join(KnowledgeDocument.__table__, D.id == C.document_id).where(C.id.in_([c for c, _ in picked])))}  # fmt: skip
                for cid, s in picked:
                    d = details[cid]
                    hits.append({"chunk_id": cid, "document_id": d.document_id, "title": d.title, "version": d.version,
                                 "category": d.category, "ordinal": d.ordinal, "page": d.page, "section": d.section,
                                 "text": d.text, "flagged": bool(d.flagged), "score": round(s, 3)})  # fmt: skip
        if audit:
            self._audit.record(AuditEventType.KNOWLEDGE_SEARCH, AuditOutcome.SUCCESS, request=request, actor_user_id=principal.user_id,
                               actor_role=principal.role, resource="knowledge_chunks", operation="retrieve", reason=f"hits:{len(hits)}")  # fmt: skip
        return {"hits": hits, "searched_passages": len(rows), "model": embedding.MODEL_NAME, "min_matched_words": need}


def _display(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ._()\-]", "_", re.split(r"[\\/]", name or "")[-1])[:120] or "file"


__all__ = ["DEFAULT_ROLES", "KnowledgeService", "RETRIEVABLE_ROLES", "Upload", "doc_key"]
