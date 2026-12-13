"""Builds small .xlsx workbooks in memory for the Excel upload tests (Task 10), the way Excel stores them: shared strings,
cell styles for dates and times, booleans, errors, formulas with cached values, sparse cells and hidden sheets."""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import escape

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
DATE, DATETIME, TIME = 1, 2, 3  # cell style indexes in STYLES


@dataclass(frozen=True)
class Raw:
    """A cell written as given (``{ref}`` is replaced by the cell reference)."""

    xml: str


def date_cell(serial: float, style: int = DATE) -> Raw:
    return Raw(f'<c r="{{ref}}" s="{style}"><v>{serial!r}</v></c>')


STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="{MAIN}"><numFmts count="1"><numFmt numFmtId="164" formatCode="yyyy\\-mm\\-dd\\ hh:mm:ss"/></numFmts>
<cellXfs count="4"><xf numFmtId="0"/><xf numFmtId="14" applyNumberFormat="1"/><xf numFmtId="164" applyNumberFormat="1"/>
<xf numFmtId="21" applyNumberFormat="1"/></cellXfs></styleSheet>"""


def _ref(col: int, row: int) -> str:
    letters = ""
    col += 1
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row}"


def _sheet(rows: list[list[Any]], shared: list[str]) -> str:
    out = []
    for r, row in enumerate(rows, start=1):
        cells = []
        for c, value in enumerate(row):
            ref = _ref(c, r)
            if value is None:
                continue
            if isinstance(value, Raw):
                cells.append(value.xml.replace("{ref}", ref))
            elif isinstance(value, bool):
                cells.append(f'<c r="{ref}" t="b"><v>{int(value)}</v></c>')
            elif isinstance(value, int | float):
                cells.append(f'<c r="{ref}"><v>{value!r}</v></c>')
            else:
                shared.append(str(value))
                cells.append(f'<c r="{ref}" t="s"><v>{len(shared) - 1}</v></c>')
        if cells:
            out.append(f'<row r="{r}">{"".join(cells)}</row>')
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{MAIN}"><sheetData>{"".join(out)}</sheetData></worksheet>'


def make_xlsx(
    rows: list[list[Any]], *, hidden_first: list[list[Any]] | None = None, date1904: bool = False,
    extra: dict[str, bytes] | None = None, replace: dict[str, bytes] | None = None, content_type_extra: str = "",
) -> bytes:  # fmt: skip
    shared: list[str] = []
    sheets = ([hidden_first] if hidden_first is not None else []) + [rows]
    parts: dict[str, bytes] = {}
    for i, sheet in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{i}.xml"] = _sheet(sheet, shared).encode()
    sheet_tags = "".join(
        f'<sheet name="S{i}" sheetId="{i}" r:id="rId{i}"{" state=\"hidden\"" if hidden_first is not None and i == 1 else ""}/>'
        for i in range(1, len(sheets) + 1)
    )
    pr = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    parts["xl/workbook.xml"] = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{MAIN}" xmlns:r="{REL}">{pr}'
        f"<sheets>{sheet_tags}</sheets></workbook>"
    ).encode()
    rels = "".join(
        f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1)
    )
    rels += f'<Relationship Id="rIdS" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
    rels += f'<Relationship Id="rIdY" Type="{REL}/styles" Target="styles.xml"/>'
    parts["xl/_rels/workbook.xml.rels"] = f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG}">{rels}</Relationships>'.encode()
    sst = "".join(f"<si><t>{escape(s)}</t></si>" for s in shared)
    parts["xl/sharedStrings.xml"] = f'<?xml version="1.0" encoding="UTF-8"?><sst xmlns="{MAIN}" count="{len(shared)}">{sst}</sst>'.encode()
    parts["xl/styles.xml"] = STYLES.encode()
    parts["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml'
        f'.sheet.main+xml"/>{content_type_extra}</Types>'
    ).encode()
    parts["_rels/.rels"] = (
        f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG}"><Relationship Id="r1" '
        f'Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
    ).encode()
    parts.update(replace or {})
    parts.update(extra or {})
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()
