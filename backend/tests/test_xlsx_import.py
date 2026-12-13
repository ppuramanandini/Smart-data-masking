"""Excel (.xlsx) uploads (Task 10): the first visible worksheet becomes CSV text; unsafe or unreadable workbooks are refused."""

from __future__ import annotations

import csv
import io
import zipfile

import pytest

from app.services import csv_import as ci
from app.services.xlsx_import import xlsx_to_csv
from tests.xlsx_builder import DATETIME, MAIN, TIME, Raw, date_cell, make_xlsx

B1_HEADER = ("customer_id,cust_nm,gender,dob_dt,mob_no,emailid,addr_line1,addr_line2,city,state,pincode,pita_nm,alt_mob,"
             "occupation,segment,risk_cat,home_branch,customer_since,preferred_lang,last_login_ts").split(",")  # fmt: skip


def rows_of(data: bytes, max_rows: int = 100) -> list[list[str]]:
    return list(csv.reader(io.StringIO(xlsx_to_csv(data, max_rows=max_rows).decode("utf-8"), newline="")))


def test_cell_values_become_csv_text_like_excel_shows_them():
    book = make_xlsx([
        ["name", "phone", "amount", "joined", "seen_at", "active", "note", "status", "total", "at"],
        ["Asha Verma", 9876543210, Raw('<c r="{ref}"><v>1234.5599999999999</v></c>'), date_cell(45000), date_cell(45000.5, DATETIME), True,
         Raw(f'<c r="{{ref}}" t="inlineStr"><is><r><t>two</t></r><r><t> lines_x000D_</t></r></is></c>'),
         Raw('<c r="{ref}" t="e"><v>#N/A</v></c>'), Raw('<c r="{ref}"><f>SUM(1,2)</f><v>3</v></c>'), date_cell(0.5, TIME)],
    ])  # fmt: skip
    header, row = rows_of(book)
    assert header == ["name", "phone", "amount", "joined", "seen_at", "active", "note", "status", "total", "at"]
    assert row == ["Asha Verma", "9876543210", "1234.56", "2023-03-15", "2023-03-15T12:00:00", "true", "two lines\r", "#N/A",
                   "3", "12:00:00"]  # fmt: skip


def test_numbers_never_use_exponent_notation_or_float_noise():
    book = make_xlsx([["a", "b", "c", "d"], [1e20, 1e-07, 0.1 + 0.2, -42]])
    assert rows_of(book)[1] == ["100000000000000000000", "0.0000001", "0.30000000000000004", "-42"]


def test_sparse_cells_blank_rows_and_formatted_empty_cells_after_the_header():
    book = make_xlsx([
        [None],
        ["a", "b", "c", Raw('<c r="{ref}" s="1"/>')],  # a formatted but empty cell after the header is not a column
        ["1", None, "3"],
        [],  # Excel stores no row element at all for an empty row
        [Raw('<c r="{ref}" s="1"/>')],  # a row of formatted, empty cells: a blank line, skipped by the CSV check
        [None, "x"],
    ])  # fmt: skip
    assert rows_of(book) == [["a", "b", "c"], ["1", "", "3"], [], ["", "x", ""]]


def test_the_first_visible_worksheet_and_the_1904_date_system_are_used():
    book = make_xlsx([["d"], [date_cell(0)]], hidden_first=[["secret"], ["hidden sheet"]], date1904=True)
    assert rows_of(book) == [["d"], ["1904-01-01"]]


def test_reading_stops_after_max_rows_so_the_csv_check_reports_too_many_rows():
    book = make_xlsx([["n"], *[[i] for i in range(10)]])
    out = xlsx_to_csv(book, max_rows=3)
    assert len(list(csv.reader(io.StringIO(out.decode())))) == 5  # header + max_rows + 1
    parsed = ci.parse_review_csv(out, max_rows=3)
    assert [p.code for p in parsed.problems] == ["too_many_rows"]


def test_a_b1_workbook_is_detected_and_validated_like_the_csv():
    book = make_xlsx([B1_HEADER, ["CIF-1", "Test Person", "M", date_cell(32874), 919000000001, "t@example.test", "1 Road", None, "Pune",
                                 "MH", 411001, "Parent", None, "Engineer", "Salaried", "LOW", "BR001", date_cell(43831), "en",
                                 date_cell(46000.25, DATETIME)]])  # fmt: skip
    text = xlsx_to_csv(book, max_rows=10)
    assert ci.detect_resource(text) == "src_customers"
    parsed = ci.parse_source_csv(text, "src_customers", max_rows=10)
    assert parsed.valid and parsed.rows[0][1]["dob_dt"] == "1990-01-01" and parsed.rows[0][1]["mob_no"] == "919000000001"


def _zip(members: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return out.getvalue()


SHEET = "xl/worksheets/sheet1.xml"


@pytest.mark.parametrize(
    ("data", "code"),
    [
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512, "legacy_xls"),  # .xls, or an encrypted .xlsx
        (b"name,phone\r\nA,1\r\n", "invalid_xlsx"),  # a CSV sent as a workbook
        (_zip({"word/document.xml": b"<w/>"}), "invalid_xlsx"),
        (make_xlsx([["a"]], extra={"xl/vbaProject.bin": b"macro"}), "xlsx_active_content"),
        (make_xlsx([["a"]], content_type_extra='<Default Extension="bin" ContentType="application/vnd.ms-excel.sheet.macroEnabled.main+xml"/>'),
         "xlsx_active_content"),
        (make_xlsx([["a"]], replace={SHEET: f'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><worksheet xmlns="{MAIN}"/>'.encode()}),
         "unsafe_xml"),
        (make_xlsx([["a"]], replace={SHEET: f'<worksheet xmlns="{MAIN}"><sheetData/></worksheet>'.encode("utf-16")}), "unsafe_xml"),
        (make_xlsx([["a"]], extra={"xl/media/big.bin": b"\x00" * 8_000_000}), "xlsx_too_large"),  # compression ratio (ZIP bomb)
        (make_xlsx([[Raw('<c r="{ref}" t="s"><v>99</v></c>')]]), "invalid_xlsx"),  # shared string that does not exist
        (make_xlsx([[Raw('<c r="{ref}" t="s"><v>-1</v></c>')]]), "invalid_xlsx"),
        (make_xlsx([["a"]], replace={"xl/workbook.xml": f'<workbook xmlns="{MAIN}"><sheets/></workbook>'.encode()}), "invalid_xlsx"),
    ],
    ids=["ole2", "csv-bytes", "not-a-workbook", "vba-project", "macro-content-type", "dtd", "utf16-part", "zip-bomb",
         "missing-shared-string", "negative-shared-string", "no-worksheet"],
)  # fmt: skip
def test_unsafe_or_unreadable_workbooks_are_refused_with_a_reason(data, code):
    with pytest.raises(ci.CsvRejected) as exc:
        xlsx_to_csv(data, max_rows=10)
    assert exc.value.problem.code == code and code in ci.PROBLEM_MESSAGES
