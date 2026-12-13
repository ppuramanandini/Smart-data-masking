"""Excel (.xlsx) uploads for the dataset registry (Task 10). Standard library only.

The FIRST visible worksheet becomes CSV text, which then goes through exactly the same validation, PII scan and staging
as an uploaded CSV (``app.services.csv_import``). The workbook is UNTRUSTED; nothing in it is executed or followed:

* a bounded ZIP: member count, total and per-member uncompressed size, compression ratio (ZIP bombs), no absolute or
  ``..`` member names; macro-enabled workbooks (``vbaProject.bin``, ``macroEnabled`` content types) and ActiveX controls
  are rejected; embedded objects, external links and data connections are never read;
* every XML part is parsed only after DTDs and entity declarations are ruled out (no XXE, no entity expansion), and only
  as UTF-8 (a UTF-16 part could hide a DTD from that check);
* formulas are never evaluated: a formula cell contributes the value Excel cached when it saved the file;
* legacy binary ``.xls`` files and encrypted workbooks (both OLE2 containers) are refused with a clear reason.

Cell values become text: strings as written; booleans ``true`` / ``false``; numbers without float noise (``9876543210``,
``12.5``); date-formatted numbers as ISO 8601 (``1985-03-12``, ``2024-05-01T10:22:33``, times ``10:22:33``); error cells
as their code (``#N/A``). Empty cells and gaps become empty fields; formatted but empty cells after the last header
column are ignored. Reading stops once more than ``max_rows`` data rows were seen (the CSV check then reports it).
"""

from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
from datetime import datetime, timedelta
from decimal import Decimal
from xml.etree import ElementTree

from app.services.csv_import import CsvRejected

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_MEMBERS = 2000
MAX_TOTAL = 256 * 1024 * 1024  # uncompressed, all members
MAX_PART = 160 * 1024 * 1024  # uncompressed, one XML part that is read
MAX_RATIO = 250
_OLE2 = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PKG = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_CELL_REF = re.compile(r"^([A-Z]{1,3})([0-9]+)$")
_ESCAPED = re.compile(r"_x([0-9A-Fa-f]{4})_")
_INT_TEXT = re.compile(r"^-?[0-9]+$")
# Built-in number formats that display dates or times (ECMA-376 18.8.30 plus the East Asian date formats).
_BUILTIN_DATES = frozenset({*range(14, 23), *range(27, 37), *range(45, 48), *range(50, 59)})
_FORMAT_NOISE = re.compile(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]')


def xlsx_to_csv(data: bytes, *, max_rows: int) -> bytes:
    """The first visible worksheet as UTF-8 CSV bytes; ``CsvRejected`` for anything that is not a safe, readable .xlsx."""
    if data.startswith(_OLE2):
        raise CsvRejected("legacy_xls")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise CsvRejected("invalid_xlsx") from None
    try:
        with zf:
            names = _check_archive(zf)
            date1904, sheet_path = _first_sheet(zf, names)
            shared = _shared_strings(zf, names)
            date_styles, time_only = _date_styles(zf, names)
            rows = _sheet_rows(_part(zf, names, sheet_path), shared, date_styles, time_only, date1904, max_rows)
    except CsvRejected:
        raise
    except (zipfile.BadZipFile, KeyError, ValueError, IndexError, EOFError, ElementTree.ParseError, RuntimeError):
        raise CsvRejected("invalid_xlsx") from None
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n").writerows(rows)
    return out.getvalue().encode("utf-8")


def _check_archive(zf: zipfile.ZipFile) -> set[str]:
    infos = zf.infolist()
    if len(infos) > MAX_MEMBERS or sum(i.file_size for i in infos) > MAX_TOTAL:
        raise CsvRejected("xlsx_too_large")
    names = set()
    for info in infos:
        name = info.filename
        if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or ":" in name:
            raise CsvRejected("invalid_xlsx")
        if info.compress_size and info.file_size / info.compress_size > MAX_RATIO:
            raise CsvRejected("xlsx_too_large")
        lowered = name.lower()
        if lowered.endswith("vbaproject.bin") or "/activex/" in lowered:
            raise CsvRejected("xlsx_active_content")
        names.add(name)
    if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
        raise CsvRejected("invalid_xlsx")
    if b"macroEnabled" in _part(zf, names, "[Content_Types].xml", parse=False):
        raise CsvRejected("xlsx_active_content")
    return names


def _part(zf: zipfile.ZipFile, names: set[str], path: str, *, parse: bool = True) -> bytes:
    if path not in names:
        raise CsvRejected("invalid_xlsx")
    info = zf.getinfo(path)
    if info.file_size > MAX_PART:
        raise CsvRejected("xlsx_too_large")
    with zf.open(info) as f:
        xml = f.read(MAX_PART + 1)
    if len(xml) > MAX_PART:
        raise CsvRejected("xlsx_too_large")
    if parse:
        if xml.startswith((b"\xff\xfe", b"\xfe\xff")) or b"\x00" in xml[:512]:
            raise CsvRejected("unsafe_xml")
        if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
            raise CsvRejected("unsafe_xml")
    return xml


def _rels(zf: zipfile.ZipFile, names: set[str], path: str) -> dict[str, tuple[str, str]]:
    """Relationship id -> (type, package path) of an internal relationship part."""
    if path not in names:
        return {}
    root = ElementTree.fromstring(_part(zf, names, path))
    out = {}
    base = posixpath.dirname(posixpath.dirname(path))  # xl/_rels/workbook.xml.rels -> xl
    for rel in root.iter(f"{_PKG}Relationship"):
        if rel.get("TargetMode") == "External":
            continue
        target = rel.get("Target") or ""
        full = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
        out[rel.get("Id") or ""] = (rel.get("Type") or "", full)
    return out


def _first_sheet(zf: zipfile.ZipFile, names: set[str]) -> tuple[bool, str]:
    root = ElementTree.fromstring(_part(zf, names, "xl/workbook.xml"))
    pr = root.find(f"{_NS}workbookPr")
    date1904 = pr is not None and (pr.get("date1904") or "").lower() in ("1", "true")
    rels = _rels(zf, names, "xl/_rels/workbook.xml.rels")
    for sheet in root.iter(f"{_NS}sheet"):
        if (sheet.get("state") or "visible") != "visible":
            continue
        rel = rels.get(sheet.get(f"{_REL}id") or "")
        if rel is not None and rel[0].endswith("/worksheet"):  # chart sheets and dialog sheets hold no cells
            return date1904, rel[1]
    raise CsvRejected("invalid_xlsx")


def _text(node: ElementTree.Element) -> str:
    """A string item (``si`` / ``is``): plain text or rich-text runs; phonetic guides are not part of the value."""
    parts = []
    for child in node:
        if child.tag == f"{_NS}t":
            parts.append(child.text or "")
        elif child.tag == f"{_NS}r":
            parts += [t.text or "" for t in child.findall(f"{_NS}t")]
    # OOXML escapes characters that XML cannot carry as _xHHHH_ (e.g. _x000D_ for a carriage return).
    return _ESCAPED.sub(lambda m: chr(int(m.group(1), 16)), "".join(parts))


def _shared_strings(zf: zipfile.ZipFile, names: set[str]) -> list[str]:
    path = next((p for t, p in _rels(zf, names, "xl/_rels/workbook.xml.rels").values() if t.endswith("/sharedStrings")), None)
    path = path or ("xl/sharedStrings.xml" if "xl/sharedStrings.xml" in names else None)
    if path is None:
        return []
    return [_text(si) for si in ElementTree.fromstring(_part(zf, names, path)).iter(f"{_NS}si")]


def _date_styles(zf: zipfile.ZipFile, names: set[str]) -> tuple[set[int], set[int]]:
    """Indexes of the cell formats (``s`` attribute) that display a date or time, and those that show a time only."""
    if "xl/styles.xml" not in names:
        return set(), set()
    root = ElementTree.fromstring(_part(zf, names, "xl/styles.xml"))
    custom = {}
    for fmt in root.iter(f"{_NS}numFmt"):
        code = _FORMAT_NOISE.sub("", fmt.get("formatCode") or "").lower()
        custom[int(fmt.get("numFmtId") or -1)] = code
    dates, times = set(), set()
    xfs = root.find(f"{_NS}cellXfs")
    for index, xf in enumerate(xfs if xfs is not None else ()):
        fid = int(xf.get("numFmtId") or 0)
        if fid in custom:
            code = custom[fid]
            if any(ch in code for ch in "dmyhs"):
                dates.add(index)
                if not any(ch in code for ch in "dy") and ("h" in code or "s" in code):
                    times.add(index)
        elif fid in _BUILTIN_DATES:
            dates.add(index)
            if fid in (18, 19, 20, 21, 45, 46, 47):
                times.add(index)
    return dates, times


def _number(text: str) -> str:
    if _INT_TEXT.match(text):
        return text
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        return text
    if value.is_integer() and abs(value) < 1e16:
        return str(int(value))
    return format(Decimal(repr(value)), "f")  # shortest round-trip form, never exponent notation


def _date(text: str, date1904: bool, time_only: bool) -> str:
    serial = float(text)
    if serial < 0 or serial > 2958465:  # outside Excel's date range: keep the number
        return _number(text)
    seconds = round(serial * 86400)
    if time_only and serial < 1:
        return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    if date1904:
        base = datetime(1904, 1, 1)
    else:  # Excel's 1900 system counts a non-existent 1900-02-29 (serial 60)
        base = datetime(1899, 12, 31) if serial < 60 else datetime(1899, 12, 30)
    value = base + timedelta(seconds=seconds)
    return value.date().isoformat() if seconds % 86400 == 0 else value.isoformat()


def _column(ref: str | None, previous: int) -> int:
    match = _CELL_REF.match(ref or "")
    if not match:
        return previous + 1
    index = 0
    for ch in match.group(1):
        index = index * 26 + ord(ch) - 64
    return index - 1


def _sheet_rows(
    xml: bytes, shared: list[str], date_styles: set[int], time_only: set[int], date1904: bool, max_rows: int
) -> list[list[str]]:
    rows: list[list[str]] = []
    width = 0
    seen = 0  # non-blank rows, header included
    for _, row in ElementTree.iterparse(io.BytesIO(xml), events=("end",)):
        if row.tag != f"{_NS}row":
            continue
        cells: dict[int, str] = {}
        index = -1
        for c in row.iter(f"{_NS}c"):
            index = _column(c.get("r"), index)
            kind = c.get("t") or "n"
            v = c.find(f"{_NS}v")
            raw = v.text if v is not None and v.text is not None else None
            if kind == "inlineStr":
                node = c.find(f"{_NS}is")
                value = _text(node) if node is not None else ""
            elif raw is None:
                value = ""
            elif kind == "s":
                position = int(raw)
                if not 0 <= position < len(shared):
                    raise CsvRejected("invalid_xlsx")
                value = shared[position]
            elif kind == "b":
                value = "true" if raw.strip() in ("1", "true") else "false"
            elif kind in ("str", "e", "d"):
                value = raw
            else:
                style = int(c.get("s") or 0)
                value = _date(raw, date1904, style in time_only) if style in date_styles else _number(raw)
            if value != "":
                cells[index] = value
        row.clear()
        if not cells:
            if rows:
                rows.append([])  # a blank line; the CSV check skips it like a blank CSV row
            continue
        if not rows:
            width = max(cells) + 1  # the header row decides the width; formatted empty cells after it are ignored
        last = max(width - 1, max(cells))
        rows.append([cells.get(i, "") for i in range(last + 1)])
        seen += 1
        if seen > max_rows + 1:
            break
    return rows
