"""Dataset registry and the two-phase CSV import (Task 04).

Phase 1, ``upload``: validate the whole file (``app.services.csv_import``), check foreign keys and
UNIQUE columns against the database, scan for personal data, then in ONE transaction register the
dataset, its PII scan summary, the validated rows (``dataset_staging_rows``) and the audit event.
A file with any problem is registered as ``rejected`` with its problem summary and nothing is staged.

Phase 2, ``import_dataset`` (the administrator's approval): in ONE transaction, lock the dataset row
(``SELECT ... FOR UPDATE``), re-check references and uniqueness (the database may have changed), insert
every staged row into the target table, delete the staging rows, mark the dataset ``imported`` and write
the audit event. Any problem rolls the whole transaction back: no row is imported, the dataset becomes
``import_failed`` with a problem summary, and its staging rows stay so the import can be retried.

Retries and duplicates
* Uploading the same rows (whatever the file's encoding details) for the same table while an earlier upload is validated, import_failed or
  imported is refused (409 ``duplicate_upload``, with the existing dataset id). The UNIQUE ``dedupe_key``
  enforces this even for concurrent requests.
* Importing an already imported dataset changes nothing and returns it (``replayed=True``); the row lock
  makes concurrent imports of the same dataset run one after the other.
* A database outage mid-import rolls back; the dataset keeps its previous status and can be retried.

Nothing here builds SQL from file content: the target table comes from ``IMPORT_SPECS`` and columns from
its allowlist; values are bound parameters. Audit events carry ids and reason codes, never values.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Any

from fastapi import Request
from sqlalchemy import Connection, Engine, delete, func, insert, or_, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app.auth.audit import AuditWriter
from app.core.clock import Clock
from app.core.config import Settings
from app.models.banking import Customer
from app.models.datasets import Dataset, DatasetPiiFinding, DatasetStagingRow
from app.models.enums import AuditEventType, AuditOutcome, DatasetStatus, PiiScanStatus, ValidationStatus
from app.models.identity import Role, User
from app.privacy import Principal
from app.services import csv_import as ci
from app.services.admin_errors import AdminError, Conflict, NotFound
from app.services.user_admin import like_escape
from app.services.xlsx_import import xlsx_to_csv

log = logging.getLogger("nishjay.datasets")

INSERT_CHUNK = 500
IN_CHUNK = 1000
ACTIVE = (DatasetStatus.VALIDATED, DatasetStatus.IMPORT_FAILED, DatasetStatus.IMPORTED)
IMPORTABLE = (DatasetStatus.VALIDATED, DatasetStatus.IMPORT_FAILED)


class DatasetNotFound(NotFound):
    detail = "Dataset not found."


def _parse(resource: str, data: bytes, max_rows: int) -> ci.ParsedCsv:
    spec = ci.IMPORT_SPECS.get(resource)
    if spec is not None:
        return ci.parse_csv(data, spec, max_rows=max_rows)
    if resource == ci.REVIEW_RESOURCE:
        return ci.parse_review_csv(data, max_rows=max_rows)
    return ci.parse_source_csv(data, resource, max_rows=max_rows)


class NotImportable(Conflict):
    """Task 10: PII-review and imported-source-dataset uploads are stored in the registry only."""

    code = "not_importable"
    detail = (
        "This dataset is stored for review only: PII-review files and files of the imported source datasets are never "
        "written to a table. Discard it when it is no longer needed."
    )


class DuplicateUpload(Conflict):
    code = "duplicate_upload"
    detail = "This file was already uploaded for this table. Use the existing dataset or discard it first."


class InvalidDatasetState(Conflict):
    code = "invalid_state"
    detail = "The dataset is not in a state that allows this action."


class ImportFailed(AdminError):
    status_code, code = 422, "import_failed"
    detail = "The import was rolled back and nothing was imported. See the dataset's problems."


def dedupe_key(resource: str, content_digest: str) -> str:
    return hashlib.sha256(f"{resource}:{content_digest}".encode()).hexdigest()


@dataclass(frozen=True)
class UploadResult:
    dataset: dict[str, Any]
    preview: list[dict[str, Any]]


class _ImportProblems(Exception):
    def __init__(self, problems: list[ci.Problem], total: int | None = None) -> None:
        super().__init__("import problems")
        self.problems = problems[: ci.MAX_REPORTED_PROBLEMS]
        self.total = total if total is not None else len(problems)


_DATASET_COLUMNS = [c for c in Dataset.__table__.c if c.name != "dedupe_key"]


MAX_ATTEMPTS = 32_767  # SMALLINT


def _next_attempt(t: Any) -> Any:
    return func.least(t.import_attempts + 1, MAX_ATTEMPTS)


def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


class DatasetService:
    def __init__(self, engine_provider: Callable[[], Engine], audit: AuditWriter, clock: Clock, settings: Settings) -> None:
        self._engine_provider = engine_provider
        self._audit = audit
        self._clock = clock
        self.max_bytes = settings.dataset_max_upload_bytes
        self.max_rows = settings.dataset_max_rows

    @property
    def engine(self) -> Engine:
        return self._engine_provider()

    # ------------------------------------------------------------------ upload

    def audit_refused_upload(self, actor: Principal, resource: str | None, reason: str, request: Request | None) -> None:
        """For uploads refused before the body was accepted (too large, wrong media type)."""
        self._audit.record(
            AuditEventType.DATASET_UPLOADED, AuditOutcome.FAILURE, request=request, actor_user_id=actor.user_id,
            actor_role=actor.role, resource=resource, reason=reason,
        )  # fmt: skip

    def upload(
        self, actor: Principal, resource: str, display_name: str, filename: str | None, data: bytes,
        request: Request | None = None, *, media: str = "csv",
    ) -> UploadResult:  # fmt: skip
        """``resource``: an allowlisted target or ``auto`` (Task 10: chosen from the header row). ``media``: ``csv``, or
        ``xlsx`` (the first visible worksheet is turned into CSV text first; the same checks follow)."""
        sha = hashlib.sha256(data).hexdigest()
        size = len(data)

        parsed: ci.ParsedCsv | None = None
        problems: list[ci.Problem] = []
        total = 0
        key = ""
        try:
            text = xlsx_to_csv(data, max_rows=self.max_rows) if media == "xlsx" else data
            if resource == ci.AUTO_RESOURCE:
                resource = ci.detect_resource(text)
            parsed = _parse(resource, text, self.max_rows)
        except ci.CsvRejected as exc:
            problems, total = exc.problems, len(exc.problems)  # every header problem, by exact name where safe
        finally:
            data = text = b""  # noqa: F841  (drop the file content as early as possible)
        if resource == ci.AUTO_RESOURCE:  # the workbook could not be read, so nothing was detected
            resource = ci.REVIEW_RESOURCE
        review = resource == ci.REVIEW_RESOURCE  # any file, validated and PII-scanned for review only
        spec = ci.IMPORT_SPECS.get(resource)  # None for the review and source-dataset targets (stored only)
        if parsed is not None:
            if parsed.valid:
                # Same rows = same dataset, whatever the encoding details (BOM, line endings, column/row order).
                key = dedupe_key(resource, ci.content_digest(parsed.rows))
                existing = self._active_with_key(key)
                if existing is not None:
                    self.audit_refused_upload(actor, resource, "duplicate_upload", request)
                    raise DuplicateUpload(ref_id=existing)
                if spec is not None:  # a review dataset references nothing and is never imported
                    with self.engine.connect() as conn:
                        db_problems = _database_problems(conn, spec, parsed.rows)
                    for p in db_problems:
                        parsed.add(p)
            problems, total = parsed.problems, parsed.total_problems

        findings: list[ci.ColumnFinding] = []
        scan_status = PiiScanStatus.NOT_RUN
        if parsed is not None and total == 0:
            try:
                rows_iter = (r for _, r in parsed.rows)
                findings = ci.scan_review_rows(rows_iter) if review else ci.scan_rows(resource, rows_iter)
                scan_status = PiiScanStatus.COMPLETED
            except Exception as exc:  # noqa: BLE001 - a failed scan blocks the import, never the reverse
                log.warning("PII scan failed for an upload to %s (%s)", resource, type(exc).__name__)
                scan_status = PiiScanStatus.FAILED
                problems, total = [ci.Problem(None, None, "scan_failed")], 1

        ok = total == 0
        now = self._clock.now()
        values = {
            "display_name": display_name, "resource": resource, "original_filename": filename,
            "content_sha256": sha, "dedupe_key": key if ok else None, "size_bytes": size,
            "row_count": parsed.row_count if parsed else 0, "column_count": len(parsed.columns) if parsed else 0,
            "columns": parsed.columns if parsed else None,
            "status": (DatasetStatus.VALIDATED if ok else DatasetStatus.REJECTED).value,
            "validation_status": (ValidationStatus.PASSED if ok or scan_status is PiiScanStatus.FAILED else ValidationStatus.FAILED).value,
            "error_count": total, "errors": [p.as_dict() for p in problems] or None,
            "pii_scan_status": scan_status.value, "pii_scanned_at": now if scan_status is PiiScanStatus.COMPLETED else None,
            "created_by_user_id": actor.user_id, "import_attempts": 0, "created_at": now, "updated_at": now,
        }  # fmt: skip
        reason = "validated" if ok else ("scan_failed" if scan_status is PiiScanStatus.FAILED else "validation_failed")
        try:
            with self.engine.begin() as conn:
                dataset_id = conn.execute(insert(Dataset.__table__).values(**values)).inserted_primary_key[0]
                if findings:
                    conn.execute(insert(DatasetPiiFinding.__table__), [
                        {"dataset_id": dataset_id, "column_name": f.column, "category": f.category, "match_type": f.match_type,
                         "sensitivity": f.sensitivity, "rows_affected": f.rows_affected, "occurrences": f.occurrences,
                         "requires_review": f.requires_review}
                        for f in findings
                    ])  # fmt: skip
                if ok and parsed is not None:
                    staged = [{"dataset_id": dataset_id, "row_number": n, "payload": row} for n, row in parsed.rows]
                    for chunk in _chunks(staged, INSERT_CHUNK):
                        conn.execute(insert(DatasetStagingRow.__table__), list(chunk))
                self._audit.record_in(
                    conn, AuditEventType.DATASET_UPLOADED, AuditOutcome.SUCCESS if ok else AuditOutcome.FAILURE,
                    request=request, actor_user_id=actor.user_id, actor_role=actor.role, resource=resource,
                    record_id=str(dataset_id), reason=reason,
                )  # fmt: skip
        except IntegrityError as exc:
            # Expected: a concurrent upload of the same rows won the UNIQUE dedupe_key race. Nothing of ours was
            # kept. The driver message can quote a value, so only the class is logged.
            existing = self._active_with_key(key) if key else None
            if existing is None:
                log.warning("dataset registration failed for %s (%s)", resource, type(exc.orig or exc).__name__)
                raise Conflict("registration_failed", detail="The upload could not be registered. Nothing was stored.") from None
            self.audit_refused_upload(actor, resource, "duplicate_upload", request)
            raise DuplicateUpload(ref_id=existing) from None
        rows = (r for _, r in parsed.rows) if ok and parsed is not None else ()
        columns = parsed.columns if parsed else []
        return UploadResult(self.get(dataset_id), ci.preview_review(columns, rows) if review else ci.preview(resource, columns, rows))

    def _active_with_key(self, key: str) -> int | None:
        t = Dataset.__table__.c
        with self.engine.connect() as conn:
            return conn.execute(select(t.id).where(t.dedupe_key == key)).scalar()

    # ------------------------------------------------------------------ import

    def import_dataset(self, actor: Principal, dataset_id: int, request: Request | None = None) -> tuple[dict[str, Any], bool]:
        """Returns (dataset, replayed). Raises ImportFailed after recording the failure."""
        t = Dataset.__table__.c
        try:
            with self.engine.begin() as conn:
                ds = conn.execute(select(t.status, t.resource, t.row_count, t.pii_scan_status).where(t.id == dataset_id).with_for_update()).first()
                if ds is None:
                    raise DatasetNotFound()
                if ds.status == DatasetStatus.IMPORTED.value:
                    return self._get(conn, dataset_id), True
                if ds.status not in {s.value for s in IMPORTABLE} or ds.pii_scan_status != PiiScanStatus.COMPLETED.value:
                    raise InvalidDatasetState(ref_id=dataset_id)
                if ds.resource not in ci.IMPORT_SPECS:  # PII review / imported source dataset: stored only
                    raise NotImportable(ref_id=dataset_id)
                spec = ci.IMPORT_SPECS[ds.resource]
                s = DatasetStagingRow.__table__.c
                staged = conn.execute(select(s.row_number, s.payload).where(s.dataset_id == dataset_id).order_by(s.row_number)).all()
                if len(staged) != ds.row_count:
                    raise _ImportProblems([ci.Problem(None, None, "import_failed")])
                problems = _database_problems(conn, spec, [(r.row_number, r.payload) for r in staged])
                if problems:
                    raise _ImportProblems(problems)
                rows = [ci.convert_row(spec, r.payload) for r in staged]
                for keys, group in groupby(rows, key=lambda r: tuple(sorted(r))):
                    for chunk in _chunks(list(group), INSERT_CHUNK):
                        conn.execute(insert(spec.table), list(chunk))
                conn.execute(delete(DatasetStagingRow.__table__).where(s.dataset_id == dataset_id))
                now = self._clock.now()
                conn.execute(update(Dataset.__table__).where(t.id == dataset_id).values(
                    status=DatasetStatus.IMPORTED.value, imported_rows=len(rows), imported_at=now,
                    imported_by_user_id=actor.user_id, import_attempts=_next_attempt(t),
                    error_count=0, errors=None, updated_at=now,
                ))  # fmt: skip
                self._audit.record_in(
                    conn, AuditEventType.DATASET_IMPORTED, AuditOutcome.SUCCESS, request=request,
                    actor_user_id=actor.user_id, actor_role=actor.role, resource=ds.resource,
                    record_id=str(dataset_id), reason=f"imported:{len(rows)}",
                )  # fmt: skip
                return self._get(conn, dataset_id), False
        except _ImportProblems as exc:
            self._record_import_failure(actor, dataset_id, exc.problems, exc.total, "reference_or_unique_check", request)
        except (IntegrityError, ci.CellError) as exc:
            # A constraint the pre-checks did not catch (e.g. a concurrent insert of the same reference).
            log.warning("dataset %s import rolled back (%s)", dataset_id, type(exc).__name__)
            self._record_import_failure(actor, dataset_id, [ci.Problem(None, None, "import_failed")], 1, "constraint_violation", request)
        except DBAPIError as exc:
            if exc.connection_invalidated or isinstance(exc, OperationalError):
                raise  # database unavailable: nothing changed, the global handler answers 503
            log.warning("dataset %s import rolled back (%s)", dataset_id, type(exc.orig or exc).__name__)
            self._record_import_failure(actor, dataset_id, [ci.Problem(None, None, "import_failed")], 1, "database_error", request)
        raise ImportFailed(ref_id=dataset_id)

    def _record_import_failure(
        self, actor: Principal, dataset_id: int, problems: list[ci.Problem], total: int, reason: str, request: Request | None
    ) -> None:
        t = Dataset.__table__.c
        with self.engine.begin() as conn:
            # Re-lock: the failed import's lock ended with its rollback, and a concurrent import or discard may
            # have committed since. Never overwrite a dataset that is no longer importable.
            ds = conn.execute(select(t.resource, t.status).where(t.id == dataset_id).with_for_update()).one()
            if ds.status not in {s.value for s in IMPORTABLE}:
                return
            resource = ds.resource
            conn.execute(update(Dataset.__table__).where(t.id == dataset_id).values(
                status=DatasetStatus.IMPORT_FAILED.value, import_attempts=_next_attempt(t),
                error_count=total, errors=[p.as_dict() for p in problems], updated_at=self._clock.now(),
            ))  # fmt: skip
            self._audit.record_in(
                conn, AuditEventType.DATASET_IMPORTED, AuditOutcome.FAILURE, request=request,
                actor_user_id=actor.user_id, actor_role=actor.role, resource=resource,
                record_id=str(dataset_id), reason=reason,
            )  # fmt: skip

    # ------------------------------------------------------------------ discard

    def discard(self, actor: Principal, dataset_id: int, request: Request | None = None) -> dict[str, Any]:
        """Withdraw a dataset that has not been imported: staging rows deleted, dedupe key released."""
        t = Dataset.__table__.c
        with self.engine.begin() as conn:
            ds = conn.execute(select(t.status, t.resource).where(t.id == dataset_id).with_for_update()).first()
            if ds is None:
                raise DatasetNotFound()
            if ds.status not in {s.value for s in IMPORTABLE}:
                raise InvalidDatasetState(ref_id=dataset_id)
            conn.execute(delete(DatasetStagingRow.__table__).where(DatasetStagingRow.__table__.c.dataset_id == dataset_id))
            now = self._clock.now()
            conn.execute(update(Dataset.__table__).where(t.id == dataset_id).values(
                status=DatasetStatus.DISCARDED.value, dedupe_key=None, discarded_at=now, updated_at=now,
            ))  # fmt: skip
            self._audit.record_in(
                conn, AuditEventType.DATASET_DISCARDED, AuditOutcome.SUCCESS, request=request,
                actor_user_id=actor.user_id, actor_role=actor.role, resource=ds.resource, record_id=str(dataset_id),
            )  # fmt: skip
            return self._get(conn, dataset_id)

    # ------------------------------------------------------------------ reads

    def list(
        self, *, status: str | None = None, resource: str | None = None, search: str | None = None,
        pii_scan_status: str | None = None, limit: int = 25, offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:  # fmt: skip
        t = Dataset.__table__.c
        q = select(*_DATASET_COLUMNS).order_by(t.id.desc()).limit(limit + 1).offset(offset)
        if status is not None:
            q = q.where(t.status == status)
        if resource is not None:
            q = q.where(t.resource == resource)
        if pii_scan_status is not None:
            q = q.where(t.pii_scan_status == pii_scan_status)
        if search:
            pattern = f"%{like_escape(search)}%"  # wildcards in the search text are literal
            q = q.where(or_(t.display_name.like(pattern, escape="\\"), t.original_filename.like(pattern, escape="\\")))
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) for r in conn.execute(q)]
        return rows[:limit], len(rows) > limit

    def findings(
        self, *, resource: str | None = None, dataset_id: int | None = None, category: str | None = None,
        requires_review: bool | None = None, limit: int = 50, offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:  # fmt: skip
        """PII scan summary rows across datasets (newest dataset first). Counts only, never values."""
        f, t = DatasetPiiFinding.__table__.c, Dataset.__table__.c
        q = (
            select(
                f.dataset_id, t.display_name.label("dataset_name"), t.resource, t.status.label("dataset_status"),
                t.pii_scan_status, t.pii_scanned_at, f.column_name.label("column"), f.category, f.match_type,
                f.sensitivity, f.rows_affected, f.occurrences, f.requires_review,
            )
            .join(Dataset.__table__, t.id == f.dataset_id)
            .order_by(f.dataset_id.desc(), f.column_name, f.category, f.match_type)
            .limit(limit + 1).offset(offset)
        )  # fmt: skip
        if resource is not None:
            q = q.where(t.resource == resource)
        if dataset_id is not None:
            q = q.where(f.dataset_id == dataset_id)
        if category is not None:
            q = q.where(f.category == category)
        if requires_review is not None:
            q = q.where(f.requires_review.is_(requires_review))
        with self.engine.connect() as conn:
            rows = [dict(r._mapping) | {"requires_review": bool(r.requires_review)} for r in conn.execute(q)]
        return rows[:limit], len(rows) > limit

    def get(self, dataset_id: int) -> dict[str, Any]:
        with self.engine.connect() as conn:
            return self._get(conn, dataset_id)

    def _get(self, conn: Connection, dataset_id: int) -> dict[str, Any]:
        t = Dataset.__table__.c
        row = conn.execute(select(*_DATASET_COLUMNS).where(t.id == dataset_id)).first()
        if row is None:
            raise DatasetNotFound()
        f = DatasetPiiFinding.__table__.c
        findings = conn.execute(
            select(f.column_name, f.category, f.match_type, f.sensitivity, f.rows_affected, f.occurrences, f.requires_review)
            .where(f.dataset_id == dataset_id).order_by(f.column_name, f.category, f.match_type)
        ).all()  # fmt: skip
        return dict(row._mapping) | {"pii_findings": [dict(x._mapping) for x in findings]}

    def preview(self, dataset_id: int) -> dict[str, Any]:
        """Masked first rows of a dataset that still has staging rows."""
        with self.engine.connect() as conn:
            ds = self._get(conn, dataset_id)
            if ds["status"] not in {s.value for s in IMPORTABLE}:
                raise InvalidDatasetState(ref_id=dataset_id)
            s = DatasetStagingRow.__table__.c
            rows = conn.execute(
                select(s.payload).where(s.dataset_id == dataset_id).order_by(s.row_number).limit(ci.PREVIEW_ROWS)
            ).scalars().all()
        columns = ds["columns"] or []
        masked = ci.preview_review(columns, rows) if ds["resource"] == ci.REVIEW_RESOURCE else ci.preview(ds["resource"], columns, rows)
        return {"dataset_id": dataset_id, "columns": columns, "rows": masked}

    def counts(self) -> dict[str, int]:
        t = Dataset.__table__.c
        with self.engine.connect() as conn:
            return {status: n for status, n in conn.execute(select(t.status, func.count()).group_by(t.status))}


def _database_problems(conn: Connection, spec: ci.ImportSpec, rows: Sequence[tuple[int, dict[str, Any]]]) -> list[ci.Problem]:
    """Foreign keys that do not exist, staff references to an inactive or wrong-role user, and UNIQUE values
    that already exist. Bound parameters only. Runs at upload AND again inside the import transaction."""
    problems: list[ci.Problem] = []
    u, r = User.__table__.c, Role.__table__.c
    for col in spec.columns.values():
        if col.references is None and not col.unique:
            continue
        values = {n: row[col.name] for n, row in rows if row.get(col.name) is not None}
        if not values:
            continue
        if col.references is not None and col.references != "users":
            # Task 08: any referenced business table (customers, and since Task 07 also transactions for fraud alerts;
            # before this fix every transaction reference was reported as unknown).
            target = Customer.__table__.metadata.tables[col.references].c.id
            found: set[Any] = set()
            for chunk in _chunks(sorted({int(v) for v in values.values()}), IN_CHUNK):
                found |= set(conn.execute(select(target).where(target.in_(chunk))).scalars())
            problems += [ci.Problem(n, col.name, "unknown_reference") for n, v in values.items() if int(v) not in found]
        elif col.references == "users":
            staff: dict[int, tuple[bool, str]] = {}
            for chunk in _chunks(sorted({int(v) for v in values.values()}), IN_CHUNK):
                q = select(u.id, u.is_active, r.code).join(Role.__table__, r.id == u.role_id).where(u.id.in_(chunk))
                staff |= {row.id: (bool(row.is_active), row.code) for row in conn.execute(q)}
            for n, v in values.items():
                found_user = staff.get(int(v))
                if found_user is None:
                    problems.append(ci.Problem(n, col.name, "unknown_reference"))
                elif found_user[1] not in col.staff_roles:
                    problems.append(ci.Problem(n, col.name, "ineligible_staff_role"))
                elif not found_user[0]:
                    problems.append(ci.Problem(n, col.name, "inactive_staff_user"))
        if col.unique:
            column = spec.table.c[col.name]
            wanted_s = sorted(set(values.values()))
            taken: set[str] = set()
            for chunk in _chunks(wanted_s, IN_CHUNK):
                taken |= {str(v).casefold() for v in conn.execute(select(column).where(column.in_(chunk))).scalars()}
            problems += [ci.Problem(n, col.name, "already_exists") for n, v in values.items() if str(v).casefold() in taken]
    return sorted(problems, key=lambda p: (p.row or 0, p.column or ""))
