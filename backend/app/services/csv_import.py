"""CSV parsing, validation, PII scanning and preview masking for Admin uploads (Task 04). Pure: no database.

Controlled mapping
------------------
An upload targets ONE of the existing business tables (``IMPORT_SPECS``; the same six resources as the
privacy catalog). The CSV header must name that table's importable columns: every column except ``id``
and the row timestamps, which the database assigns. Header names are compared against this allowlist;
they are never used to build SQL. Unknown, duplicate or missing-required headers reject the file.

Each column's rules come from the SQLAlchemy model (type, length, NOT NULL, enum values, UNIQUE, foreign
key) plus ``_LIMITS``, which mirrors the tables' CHECK constraints. A unit test keeps the two in sync.

Validation output
-----------------
``Problem(row, column, code)``: the 1-based data row (header excluded; None for file-level problems), a
column NAME from the allowlist, an unrecognised header's exact name when it looks like an identifier and holds no
detected personal data (otherwise ``#<position>``: a header-less file's first row is data), and a code from
``PROBLEM_MESSAGES``. Every header problem is reported at once (unknown, duplicate, missing required columns).
Header names match case-insensitively, ignoring surrounding spaces, with spaces/hyphens read as underscores. Never a cell value, so problems can be stored, logged and shown safely. The first
``MAX_REPORTED_PROBLEMS`` are kept; ``total`` counts all of them.

Accepted input
--------------
UTF-8 (optional BOM), comma-separated, double-quote quoting (RFC 4180 / Excel "CSV UTF-8"), one header
row, at most ``max_rows`` data rows and ``MAX_COLUMNS`` columns. Rows whose cells are all empty are
skipped. Cells are NFC-normalised. (Excel .xlsx uploads are first turned into this CSV form by
``app.services.xlsx_import``.) NUL bytes (binary files), other encodings, control,
invisible-format (zero-width, BOM) and bidirectional-override characters, line breaks outside free-text
columns, and text starting with ``=`` or ``@`` or with ``+``/``-`` followed by anything but a phone- or
number-like value (spreadsheet formula injection) are rejected. Datetimes are ISO 8601; values without an offset are taken as UTC.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, Enum, Integer, Numeric, SmallInteger, String, Table, Text

from app.db.base import Sensitivity
from app.models.banking import CrmNote, Customer, KycDocument, Loan, SupportTicket, Transaction
from app.models.bfsi import Account, FraudAlert
from app.models.datasets import REVIEW_RESOURCE, SOURCE_RESOURCES
from app.models.enums import MaskingStrategy
from app.privacy.catalog import FieldKind, field_spec
from app.privacy.detection import DEFAULT_DETECTOR, scan_record
from app.privacy.errors import MaskingError
from app.privacy.source_catalog import BY_RESOURCE, SOURCE_TABLES, field_of
from app.privacy.strategies import FULL_MASK, apply_strategy

MAX_COLUMNS = 64
MAX_REPORTED_PROBLEMS = 50
PREVIEW_ROWS = 5
TEXT_MAX_BYTES = 65_535  # MySQL TEXT
EXCLUDED_COLUMNS = frozenset({"id", "created_at", "updated_at"})
_BIDI = frozenset("‪‫‬‭‮⁦⁧⁨⁩")
_FORMULA_PREFIXES = ("=", "@")
_NUMBER_LIKE = re.compile(r"^[+-][0-9 ().-]*$")  # a leading +/- is allowed only for phone- or number-like text
_INT = re.compile(r"^[+-]?[0-9]{1,19}$")
_DECIMAL = re.compile(r"^[+-]?[0-9]{1,30}(?:\.[0-9]{1,30})?$")
_TRUE = frozenset({"true", "1", "yes", "y"})
_FALSE = frozenset({"false", "0", "no", "n"})
_INT_RANGES = {SmallInteger: (-(2**15), 2**15 - 1), BigInteger: (-(2**63), 2**63 - 1), Integer: (-(2**31), 2**31 - 1)}

PROBLEM_MESSAGES: dict[str, str] = {
    "empty_file": "The file is empty.",
    "binary_content": "The file is not a text CSV file (it contains binary data).",
    "invalid_encoding": "The file is not valid UTF-8 text. Save it as 'CSV UTF-8'.",
    "malformed_csv": "The CSV structure is invalid (for example an unclosed quote).",
    "missing_header": "The file has no header row.",
    "too_many_columns": f"The file has more than {MAX_COLUMNS} columns.",
    "empty_column_name": "A header cell is empty.",
    "unknown_column": "This column does not exist in the target table.",
    "invalid_column_name": "The column name is longer than 64 characters or contains control characters.",
    "header_contains_data": "The header row looks like data (it holds an email, phone, card or similar identifier). Add a header row.",
    "legacy_xls": "This is an old binary Excel file (.xls) or an encrypted workbook. Save it as Excel Workbook (.xlsx) or CSV UTF-8.",
    "invalid_xlsx": "The file is not a readable Excel workbook (.xlsx). Save it as Excel Workbook (.xlsx) or CSV UTF-8.",
    "xlsx_active_content": "Macro-enabled workbooks and ActiveX controls are not accepted. Save it as .xlsx without macros or as CSV.",
    "xlsx_too_large": "The workbook is too large when unpacked.",
    "unsafe_xml": "The workbook contains XML that is not allowed (a DTD or entity declarations).",
    "duplicate_column": "This column appears more than once in the header.",
    "missing_required_column": "A required column of the target table is missing.",
    "no_data_rows": "The file has a header but no data rows.",
    "too_many_rows": "The file has more data rows than allowed.",
    "wrong_field_count": "The row has a different number of fields than the header.",
    "required": "A value is required.",
    "too_long": "The value is too long for this column.",
    "control_characters": "The value contains control or direction-override characters.",
    "line_break_not_allowed": "Line breaks are only allowed in free-text columns.",
    "formula_like_value": "Values may not start with '=' or '@' (spreadsheet formula).",
    "invalid_integer": "The value is not a whole number.",
    "invalid_decimal": "The value is not a decimal number.",
    "too_many_decimals": "The value has too many decimal places.",
    "invalid_boolean": "The value must be true or false.",
    "invalid_datetime": "The value is not an ISO 8601 date or date-time.",
    "invalid_choice": "The value is not one of the allowed values for this column.",
    "invalid_format": "The value does not have the required format.",
    "out_of_range": "The value is outside the allowed range.",
    "duplicate_in_file": "This value must be unique but appears more than once in the file.",
    "already_exists": "This value must be unique and already exists in the database.",
    "unknown_reference": "The referenced record does not exist.",
    "inactive_staff_user": "The referenced staff account is deactivated. Use an active account or leave the cell empty if allowed.",
    "ineligible_staff_role": "The referenced staff account does not have the role this column requires (see the import format).",
    "scan_failed": "The personal-data scan could not be completed.",
    "import_failed": "The import could not be completed. Nothing was imported.",
}


@dataclass(frozen=True)
class Problem:
    row: int | None
    column: str | None
    code: str

    def as_dict(self) -> dict[str, Any]:
        return {"row": self.row, "column": self.column, "code": self.code}


class CsvRejected(Exception):
    """A file-level problem: nothing in the file can be trusted (encoding, structure, header)."""

    def __init__(self, code: str, column: str | None = None, *, more: Sequence[Problem] = ()) -> None:
        super().__init__(code)
        self.problem = Problem(None, column, code)
        self.problems = [self.problem, *more]  # every header problem found, not only the first


class CellError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


# ---------------------------------------------------------------------------------------- column specs


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    kind: str  # str | text | int | decimal | bool | datetime | enum
    required: bool
    has_default: bool = False  # NOT NULL with a server default: an empty cell is left to the database
    multiline: bool = False  # line breaks allowed (free-text columns)
    max_length: int | None = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    exclusive_minimum: bool = False
    scale: int | None = None
    choices: tuple[str, ...] = ()
    pattern: re.Pattern[str] | None = None
    unique: bool = False
    references: str | None = None  # referenced table (foreign key to its id)
    staff_roles: tuple[str, ...] = ()  # references users: the referenced user must be ACTIVE and hold one of these



@dataclass(frozen=True)
class ImportSpec:
    resource: str
    table: Table
    columns: Mapping[str, ColumnSpec]

    @property
    def required(self) -> tuple[str, ...]:
        return tuple(c.name for c in self.columns.values() if c.required)


# Mirrors the CHECK constraints of app.models.banking: (minimum, maximum, exclusive minimum).
_LIMITS: dict[tuple[str, str], tuple[str | None, str | None, bool]] = {
    ("customers", "balance"): ("0", None, False),
    ("transactions", "amount"): ("0", None, True),
    ("loans", "principal_amount"): ("0", None, True),
    ("loans", "interest_rate"): ("0", "60", False),
    ("loans", "term_months"): ("0", "480", True),
    ("loans", "credit_score"): ("300", "900", False),
}
_LIMITS[("fraud_alerts", "risk_score")] = ("0", "100", False)  # Task 07: mirrors ck_fraud_alerts_risk_score_range
_LIMITS[("accounts", "balance")] = ("0", None, False)  # mirrors ck_accounts_balance_non_negative
_PATTERNS: dict[tuple[str, str], re.Pattern[str]] = {("transactions", "currency"): re.compile(r"^[A-Z]{3}$")}

# Staff references (Stage B, Prompt 2): which ACTIVE users a column may name. Taken from the project's own
# definition of these columns, the synthetic-data generator (app/seed/synthetic.py), and consistent with the
# record scopes in app/services/protected_data.py:
#   * support_tickets.assigned_to_user_id: a support agent (support sees tickets assigned to them);
#   * loans.officer_user_id: a loan / credit officer (loan officers see loans assigned to them);
#   * crm_notes.author_user_id: a support agent (the only role that reads CRM notes);
#   * kyc_documents.verified_by_user_id: an administrator (the generator's reviewer since the 'compliance'
#     role was retired in migration 0002; the administrator holds kyc_documents:read).
# NULL stays allowed where the column is nullable (unassigned ticket, loan without officer, unverified KYC,
# note without a recorded author). Every users foreign key MUST be listed here (enforced below).
STAFF_ROLES: dict[tuple[str, str], tuple[str, ...]] = {
    ("support_tickets", "assigned_to_user_id"): ("support",),
    ("loans", "officer_user_id"): ("loan",),
    ("crm_notes", "author_user_id"): ("support",),
    ("kyc_documents", "verified_by_user_id"): ("admin",),
}


def _column_spec(table: Table, column: Any) -> ColumnSpec:
    t = column.type
    lo, hi, exclusive = _LIMITS.get((table.name, column.name), (None, None, False))
    common: dict[str, Any] = {
        "name": column.name,
        "required": not column.nullable and column.server_default is None,
        "has_default": not column.nullable and column.server_default is not None,
        "unique": bool(column.unique),
        "minimum": Decimal(lo) if lo is not None else None,
        "maximum": Decimal(hi) if hi is not None else None,
        "exclusive_minimum": exclusive,
        "pattern": _PATTERNS.get((table.name, column.name)),
    }
    if column.foreign_keys:
        common["references"] = next(iter(column.foreign_keys)).column.table.name
        common["minimum"] = common["minimum"] if common["minimum"] is not None else Decimal(1)
        if common["references"] == "users":
            roles = STAFF_ROLES.get((table.name, column.name))
            if not roles:  # fail closed: a staff column without an eligibility rule cannot be imported
                raise TypeError(f"no staff-role rule for {table.name}.{column.name}")
            common["staff_roles"] = roles
    if isinstance(t, Enum):  # before String: Enum is a String subclass
        return ColumnSpec(kind="enum", choices=tuple(t.enums), **common)
    if isinstance(t, Text):
        spec = field_spec(table.name, column.name)
        return ColumnSpec(kind="text", multiline=spec is not None and spec.kind is FieldKind.FREE_TEXT, **common)
    if isinstance(t, String):
        return ColumnSpec(kind="str", max_length=t.length, **common)
    if isinstance(t, Boolean):
        return ColumnSpec(kind="bool", **common)
    if isinstance(t, Numeric) and not isinstance(t, Integer):
        integer_digits = Decimal(10) ** (t.precision - t.scale)
        maximum = common["maximum"] if common["maximum"] is not None else integer_digits - Decimal(1).scaleb(-t.scale)
        minimum = common["minimum"] if common["minimum"] is not None else -maximum
        return ColumnSpec(kind="decimal", scale=t.scale, **(common | {"minimum": minimum, "maximum": maximum}))
    if isinstance(t, Integer):
        lo_t, hi_t = next(r for cls, r in _INT_RANGES.items() if isinstance(t, cls))
        minimum = max(common["minimum"], Decimal(lo_t)) if common["minimum"] is not None else Decimal(lo_t)
        maximum = min(common["maximum"], Decimal(hi_t)) if common["maximum"] is not None else Decimal(hi_t)
        return ColumnSpec(kind="int", **(common | {"minimum": minimum, "maximum": maximum}))
    if isinstance(t, DateTime):
        return ColumnSpec(kind="datetime", **common)
    raise TypeError(f"no import rule for column type {type(t).__name__}")  # caught by the spec test


def _import_spec(table: Table) -> ImportSpec:
    cols = {c.name: _column_spec(table, c) for c in table.c if c.name not in EXCLUDED_COLUMNS}
    return ImportSpec(table.name, table, cols)


IMPORT_SPECS: dict[str, ImportSpec] = {
    t.name: _import_spec(t)
    for t in (Customer.__table__, Transaction.__table__, SupportTicket.__table__, Loan.__table__,
              KycDocument.__table__, CrmNote.__table__, Account.__table__, FraudAlert.__table__)  # fmt: skip  (last two: Task 07)
}


# ---------------------------------------------------------------------------------------- cells


def _check_text(spec: ColumnSpec, value: str) -> None:
    for ch in value:
        if ch in "\n\r":
            if not spec.multiline:
                raise CellError("line_break_not_allowed")
        elif ch != "\t" and (unicodedata.category(ch) in ("Cc", "Cf") or ch in _BIDI):
            raise CellError("control_characters")  # Cf: zero-width, BOM, direction marks (lookalike values)
    if value.startswith(_FORMULA_PREFIXES):
        raise CellError("formula_like_value")
    if value[0] in "+-" and spec.kind in ("str", "text") and not _NUMBER_LIKE.fullmatch(value):
        raise CellError("formula_like_value")  # '+HYPERLINK(...)', '-2+3+cmd|...'; '+91 98765 43210' is fine


def _in_range(spec: ColumnSpec, number: Decimal) -> None:
    if spec.minimum is not None and (number < spec.minimum or (spec.exclusive_minimum and number == spec.minimum)):
        raise CellError("out_of_range")
    if spec.maximum is not None and number > spec.maximum:
        raise CellError("out_of_range")


def convert(spec: ColumnSpec, raw: str | None) -> Any:
    """Cell text -> Python value for the column (None for an empty optional cell). Raises CellError."""
    value = unicodedata.normalize("NFC", raw).strip() if raw is not None else ""
    if value == "":
        if spec.required:
            raise CellError("required")
        return None
    _check_text(spec, value)
    if spec.kind == "enum":
        lowered = value.lower()
        if lowered not in spec.choices:
            raise CellError("invalid_choice")
        return lowered
    if spec.kind == "str":
        if spec.max_length is not None and len(value) > spec.max_length:
            raise CellError("too_long")
        if spec.pattern is not None and not spec.pattern.fullmatch(value):
            raise CellError("invalid_format")
        return value
    if spec.kind == "text":
        if len(value.encode("utf-8")) > TEXT_MAX_BYTES:
            raise CellError("too_long")
        return value
    if spec.kind == "bool":
        lowered = value.lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        raise CellError("invalid_boolean")
    if spec.kind == "int":
        if not _INT.fullmatch(value):
            raise CellError("invalid_integer")
        number = int(value)
        _in_range(spec, Decimal(number))
        return number
    if spec.kind == "decimal":
        if not _DECIMAL.fullmatch(value):
            raise CellError("invalid_decimal")
        try:
            number = Decimal(value)
        except InvalidOperation:
            raise CellError("invalid_decimal") from None
        if spec.scale is not None and -number.as_tuple().exponent > spec.scale:  # type: ignore[operator]
            raise CellError("too_many_decimals")
        _in_range(spec, number)
        return number
    if spec.kind == "datetime":
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise CellError("invalid_datetime") from None
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(UTC).replace(tzinfo=None)
        if not 1900 <= parsed.year <= 2100:
            raise CellError("out_of_range")
        return parsed.replace(microsecond=0)
    raise CellError("invalid_format")  # unreachable while every kind is handled above


def canonical(value: Any) -> str | None:
    """Stable text for staging (JSON) and uniqueness checks; ``convert`` parses it back to the same value."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return str(value)


def content_digest(rows: Iterable[tuple[int, Mapping[str, str | None]]]) -> str:
    """SHA-256 of the canonical rows, independent of BOM, line endings, quoting, column and row order."""
    lines = sorted(json.dumps(row, sort_keys=True, ensure_ascii=False) for _, row in rows)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def convert_row(spec: ImportSpec, payload: Mapping[str, str | None]) -> dict[str, Any]:
    """Staged canonical text -> insert values. Only allowlisted columns; anything else raises. An empty
    cell of a column with a server default is left out, so the database applies the default."""
    if not set(payload) <= set(spec.columns):
        raise CellError("unknown_column")
    values = {name: convert(spec.columns[name], payload[name]) for name in payload}
    return {k: v for k, v in values.items() if v is not None or not spec.columns[k].has_default}


# ---------------------------------------------------------------------------------------- files


@dataclass
class ParsedCsv:
    columns: list[str]
    rows: list[tuple[int, dict[str, str | None]]]  # (data row number, canonical text per column), valid rows only
    row_count: int  # data rows read (blank rows excluded)
    problems: list[Problem] = field(default_factory=list)
    total_problems: int = 0

    @property
    def valid(self) -> bool:
        return self.total_problems == 0

    def add(self, problem: Problem) -> None:
        self.total_problems += 1
        if len(self.problems) < MAX_REPORTED_PROBLEMS:
            self.problems.append(problem)


def decode(data: bytes) -> str:
    if not data:
        raise CsvRejected("empty_file")
    if b"\x00" in data:
        raise CsvRejected("binary_content")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise CsvRejected("invalid_encoding") from None
    if not text.strip():
        raise CsvRejected("empty_file")
    return text


_SAFE_HEADER = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")


def _header_label(cell: str, position: int) -> str:
    """How an unrecognised header is reported: its exact name when it looks like a column identifier and the detector
    finds no personal data in it; otherwise only its position (a header-less file's first row is DATA, never echoed)."""
    name = cell.strip()
    if _SAFE_HEADER.fullmatch(name) and not DEFAULT_DETECTOR.detect(name):
        return name
    return f"#{position}"


def _norm(cell: str) -> str:
    return re.sub(r"[\s-]+", "_", cell.strip().lower())


def _header(spec: ImportSpec, cells: Sequence[str]) -> list[str]:
    if not cells or all(not c.strip() for c in cells):
        raise CsvRejected("missing_header")
    if len(cells) > MAX_COLUMNS:
        raise CsvRejected("too_many_columns")
    names: list[str] = []
    problems: list[Problem] = []
    for i, cell in enumerate(cells, start=1):
        # Compatible spellings of the SAME name are accepted (case, surrounding spaces, spaces/hyphens for underscores);
        # nothing else is mapped: a header that is not a target column is reported, never guessed or dropped.
        name = _norm(cell)
        if not name:
            problems.append(Problem(None, f"#{i}", "empty_column_name"))
        elif name not in spec.columns:
            problems.append(Problem(None, _header_label(cell, i), "unknown_column"))
        elif name in names:
            problems.append(Problem(None, name, "duplicate_column"))
        else:
            names.append(name)
    problems += [Problem(None, required, "missing_required_column") for required in spec.required if required not in names]
    if problems:
        first = problems[0]
        raise CsvRejected(first.code, first.column, more=problems[1:])
    return names


def parse_csv(data: bytes, spec: ImportSpec, *, max_rows: int) -> ParsedCsv:
    """Validate a whole file. File-level problems raise ``CsvRejected``; row problems are collected."""
    reader = csv.reader(io.StringIO(decode(data), newline=""), strict=True)
    try:
        columns = _header(spec, next(reader, []))
        parsed = ParsedCsv(columns, [], 0)
        seen: dict[str, dict[str, int]] = {c: {} for c in columns if spec.columns[c].unique}
        for cells in reader:
            if all(not c.strip() for c in cells):
                continue
            parsed.row_count += 1
            row_no = parsed.row_count
            if row_no > max_rows:
                parsed.add(Problem(None, None, "too_many_rows"))
                break
            if len(cells) != len(columns):
                parsed.add(Problem(row_no, None, "wrong_field_count"))
                continue
            row: dict[str, str | None] = {}
            ok = True
            for name, cell in zip(columns, cells, strict=True):
                try:
                    row[name] = canonical(convert(spec.columns[name], cell))
                except CellError as exc:
                    parsed.add(Problem(row_no, name, exc.code))
                    ok = False
                    continue
                if name in seen and row[name] is not None:
                    key = row[name].casefold()  # type: ignore[union-attr]  (MySQL's _ai_ci collation ignores case)
                    if key in seen[name]:
                        parsed.add(Problem(row_no, name, "duplicate_in_file"))
                        ok = False
                    seen[name].setdefault(key, row_no)
            if ok:
                parsed.rows.append((row_no, row))
    except csv.Error:
        raise CsvRejected("malformed_csv") from None
    if parsed.row_count == 0:
        raise CsvRejected("no_data_rows")
    return parsed


# ---------------------------------------------------------------------------------------- PII scan


@dataclass(frozen=True)
class ColumnFinding:
    column: str
    category: str
    match_type: str
    sensitivity: str | None
    rows_affected: int
    occurrences: int
    requires_review: bool


def scan_rows(resource: str, rows: Iterable[Mapping[str, str | None]]) -> list[ColumnFinding]:
    """Aggregate ``scan_record`` over every row: counts per (column, category, match type), no values.

    Pattern-based detection (``app.privacy.detection``), not trained NER: schema-classified columns are
    always reported; text columns are additionally scanned for identifiers with a recognisable shape.
    """
    acc: dict[tuple[str, str, str], list[Any]] = {}
    for row in rows:
        present = {k: v for k, v in row.items() if v is not None}
        for f in scan_record(resource, present):
            key = (f.field, f.category, f.match_type.value)
            entry = acc.setdefault(key, [f.sensitivity, 0, 0, False])
            entry[1] += 1
            entry[2] += f.count
            entry[3] = entry[3] or f.requires_review
    return [
        ColumnFinding(col, cat, mt, sens, rows_affected, occurrences, review)
        for (col, cat, mt), (sens, rows_affected, occurrences, review) in sorted(acc.items())
    ]


# ---------------------------------------------------------------------------------------- preview


def preview_value(resource: str, column: str, value: str | None) -> str | None:
    """A preview cell: every column classified as personal data is fully masked; unclassified text columns
    are sanitised (detected identifiers replaced); other columns are shown as validated."""
    if value is None:
        return None
    spec = field_spec(resource, column)
    if spec is None or spec.sensitivity is not None:
        return FULL_MASK  # classified columns: the detector cannot be trusted to find names or free-form PII
    if spec.kind in (FieldKind.TEXT, FieldKind.FREE_TEXT):
        try:
            return apply_strategy(MaskingStrategy.SANITIZE, value)
        except Exception:  # noqa: BLE001 - never fall back to the value
            return FULL_MASK
    return value


def preview(resource: str, columns: Sequence[str], rows: Iterable[Mapping[str, str | None]]) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        out.append({c: preview_value(resource, c, row.get(c)) for c in columns})
        if len(out) >= PREVIEW_ROWS:
            break
    return out


# ---------------------------------------------------------------------------------------- PII review (Task 10)
#
# Target ``pii_review``: ANY well-formed CSV. The header defines the columns (kept as written; nothing is mapped, renamed
# or dropped) and every cell is validated as text with the same safety rules as the business tables (encoding, structure,
# control and bidirectional characters, spreadsheet-formula injection, size). The rows are staged for review and scanned
# for personal data by the pattern detector; they can never be imported into an application table.

REVIEW_TEXT = ColumnSpec(name="", kind="text", required=False, multiline=True)


def _review_header(cells: Sequence[str]) -> list[str]:
    if not cells or all(not c.strip() for c in cells):
        raise CsvRejected("missing_header")
    if len(cells) > MAX_COLUMNS:
        raise CsvRejected("too_many_columns")
    names: list[str] = []
    seen: set[str] = set()
    problems: list[Problem] = []
    for i, cell in enumerate(cells, start=1):
        label = unicodedata.normalize("NFC", cell).strip()
        if not label:
            problems.append(Problem(None, f"#{i}", "empty_column_name"))
        elif len(label) > 64 or any(unicodedata.category(ch)[0] == "C" or ch in _BIDI for ch in label):
            problems.append(Problem(None, f"#{i}", "invalid_column_name"))
        elif DEFAULT_DETECTOR.detect(label):  # a header-less file: its first row is data, never stored as a label
            problems.append(Problem(None, f"#{i}", "header_contains_data"))
        elif label.casefold() in seen:
            problems.append(Problem(None, _header_label(label, i), "duplicate_column"))
        else:
            seen.add(label.casefold())
            names.append(label)
    if problems:
        raise CsvRejected(problems[0].code, problems[0].column, more=problems[1:])
    return names


def parse_review_csv(data: bytes, *, max_rows: int) -> ParsedCsv:
    """Validate any well-formed CSV for PII review: every column kept, every cell checked as text."""
    return _parse_text(data, _review_header, max_rows=max_rows)


def _parse_text(data: bytes, header: Any, *, max_rows: int) -> ParsedCsv:
    """Every cell validated as (multi-line) text with the safety rules; ``header`` checks the header row."""
    reader = csv.reader(io.StringIO(decode(data), newline=""), strict=True)
    try:
        columns = header(next(reader, []))
        parsed = ParsedCsv(columns, [], 0)
        for cells in reader:
            if all(not c.strip() for c in cells):
                continue
            parsed.row_count += 1
            row_no = parsed.row_count
            if row_no > max_rows:
                parsed.add(Problem(None, None, "too_many_rows"))
                break
            if len(cells) != len(columns):
                parsed.add(Problem(row_no, None, "wrong_field_count"))
                continue
            row: dict[str, str | None] = {}
            ok = True
            for name, cell in zip(columns, cells, strict=True):
                try:
                    row[name] = canonical(convert(REVIEW_TEXT, cell))
                except CellError as exc:
                    parsed.add(Problem(row_no, name, exc.code))  # labels passed the header checks above
                    ok = False
            if ok:
                parsed.rows.append((row_no, row))
    except csv.Error:
        raise CsvRejected("malformed_csv") from None
    if parsed.row_count == 0:
        raise CsvRejected("no_data_rows")
    return parsed


def scan_review_rows(rows: Iterable[Mapping[str, str | None]]) -> list[ColumnFinding]:
    """Pattern-detector findings per (column, category, match type) over every cell; counts only, never values.
    No column is classified for a review dataset, so names, dates of birth and addresses are NOT detected."""
    acc: dict[tuple[str, str, str], list[Any]] = {}
    for row in rows:
        for column, value in row.items():
            if not value:
                continue
            try:
                found = DEFAULT_DETECTOR.detect(value)
            except MaskingError:
                entry = acc.setdefault((column, "unscannable", "pattern"), [None, 0, 0, True])
                entry[1] += 1
                entry[2] += 1
                continue
            per: dict[tuple[str, str], list[int | bool]] = {}
            for f in found:
                k = (f.category.value, f.match_type.value)
                cur = per.setdefault(k, [0, False])
                cur[0] += 1
                cur[1] = cur[1] or f.requires_review
            for (cat, mt), (n, review) in per.items():
                entry = acc.setdefault((column, cat, mt), [None, 0, 0, False])
                entry[1] += 1
                entry[2] += n
                entry[3] = entry[3] or review
    return [
        ColumnFinding(col, cat, mt, sens, rows_affected, occurrences, review)
        for (col, cat, mt), (sens, rows_affected, occurrences, review) in sorted(acc.items())
    ]


def preview_review(columns: Sequence[str], rows: Iterable[Mapping[str, str | None]]) -> list[dict[str, Any]]:
    """No column of a review dataset is classified, so the detector cannot be trusted to find every name or address:
    every value of the preview is masked."""
    out = []
    for row in rows:
        out.append({c: None if row.get(c) is None else FULL_MASK for c in columns})
        if len(out) >= PREVIEW_ROWS:
            break
    return out


# ---------------------------------------------------------------------------------------- imported source datasets (Task 10)
#
# Targets ``src_<table>``: a file in the layout of one of the nine imported source datasets (app.privacy.source_catalog).
# The header must name exactly that dataset's columns (compatible spellings accepted as for the business tables; unknown,
# duplicate and missing columns are reported by name); every cell is validated as text with the same safety rules; the
# PII scan and the masked preview use the dataset's column classification. The rows are stored in the dataset registry
# only: the imported source table itself is never written (it is read-only in NISHJAY).

AUTO_RESOURCE = "auto"


def _source_header(resource: str) -> Any:
    fields = [field_of(c) for c in BY_RESOURCE[resource].columns]

    def header(cells: Sequence[str]) -> list[str]:
        if not cells or all(not c.strip() for c in cells):
            raise CsvRejected("missing_header")
        if len(cells) > MAX_COLUMNS:
            raise CsvRejected("too_many_columns")
        names: list[str] = []
        problems: list[Problem] = []
        for i, cell in enumerate(cells, start=1):
            name = _norm(cell)
            if not name:
                problems.append(Problem(None, f"#{i}", "empty_column_name"))
            elif name not in fields:
                problems.append(Problem(None, _header_label(cell, i), "unknown_column"))
            elif name in names:
                problems.append(Problem(None, name, "duplicate_column"))
            else:
                names.append(name)
        problems += [Problem(None, f, "missing_required_column") for f in fields if f not in names]
        if problems:
            raise CsvRejected(problems[0].code, problems[0].column, more=problems[1:])
        return names

    return header


def parse_source_csv(data: bytes, resource: str, *, max_rows: int) -> ParsedCsv:
    """Validate a file for an imported source dataset: exactly its columns, every cell checked as text."""
    if resource not in SOURCE_RESOURCES:
        raise ValueError(resource)
    return _parse_text(data, _source_header(resource), max_rows=max_rows)


def detect_resource(data: bytes) -> str:
    """"Detect automatically": the target whose columns the header names. A business table when the header holds only
    its columns and all required ones; an imported source dataset when it names exactly that dataset's columns;
    otherwise the PII review (every column kept). Only the header row is read; validation happens afterwards."""
    try:
        cells = next(csv.reader(io.StringIO(decode(data), newline=""), strict=True), [])
    except (CsvRejected, csv.Error):
        return REVIEW_RESOURCE
    names = {_norm(c) for c in cells}
    if not cells or "" in names or len(names) != len(cells):
        return REVIEW_RESOURCE
    for resource, spec in IMPORT_SPECS.items():
        if names <= set(spec.columns) and set(spec.required) <= names:
            return resource
    for table in SOURCE_TABLES.values():
        if names == {field_of(c) for c in table.columns}:
            return table.resource
    return REVIEW_RESOURCE
