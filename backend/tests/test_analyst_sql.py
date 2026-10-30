"""Task 06, no database: the analyst SQL parser/planner (security layer) and the export writers."""

from __future__ import annotations

import csv
import io
import zipfile

import pytest
from sqlalchemy.dialects import mysql

from app.analyst import exporters
from app.analyst.planner import Planner, QueryRejected
from app.analyst.sqlguard import parse, render
from app.privacy import PrivacyEngine, Principal, StaticPolicyRepository


class _NullAudit:
    def record(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        return None


def _rules(role: str, resource: str, spec: dict[str, str]) -> list[dict]:
    return [dict(role=role, resource=resource, field=f, operation="read", effect="allow", strategy=s) for f, s in spec.items()]


RULES = (
    _rules("analyst", "transactions", {"id": "none", "status": "none", "amount": "none", "channel": "none", "occurred_at": "none",
                                       "customer_id": "none", "counterparty": "full"})
    + _rules("analyst", "customers", {"id": "none", "segment": "none", "card_number": "account"})
    + [dict(role="analyst", resource="customers", field="full_name", operation="read", effect="deny")]
)  # fmt: skip
ENGINE = PrivacyEngine(StaticPolicyRepository(RULES), _NullAudit())
ANALYST = Principal(7, "analyst")


def plan(sql: str, principal: Principal = ANALYST, **kw):  # noqa: ANN003, ANN201
    return Planner(ENGINE, principal).plan(sql, max_rows=kw.get("max_rows", 1000), timeout_ms=kw.get("timeout_ms", 5000), k=kw.get("k", 5))


def rejected(sql: str, principal: Principal = ANALYST) -> QueryRejected:
    with pytest.raises(QueryRejected) as exc:
        plan(sql, principal)
    return exc.value


def compiled(sql: str) -> str:
    return str(plan(sql).select.compile(dialect=mysql.dialect()))


# ------------------------------------------------------------------ statement level


@pytest.mark.parametrize("sql", [
    "INSERT INTO customers (id) VALUES (1)", "UPDATE customers SET segment = 'x'", "DELETE FROM transactions",
    "DROP TABLE customers", "ALTER TABLE customers ADD x INT", "CREATE TABLE x (a INT)", "TRUNCATE transactions",
    "GRANT ALL ON *.* TO x", "REPLACE INTO customers VALUES (1)", "CALL p()", "SET @a = 1", "SHOW TABLES", "USE mysql",
    "LOAD DATA INFILE 'x' INTO TABLE customers", "EXPLAIN SELECT id FROM transactions", "LOCK TABLES customers READ",
    "START TRANSACTION", "COMMIT", "HANDLER customers OPEN", "DO SLEEP(1)", "PREPARE s FROM 'x'",
])  # fmt: skip
def test_only_select_is_accepted(sql):
    assert rejected(sql).code in ("not_read_only", "variable", "unsupported", "syntax")


@pytest.mark.parametrize("sql,code", [
    ("SELECT id FROM transactions; DROP TABLE customers", "multiple_statements"),
    ("SELECT id FROM transactions; SELECT id FROM customers", "multiple_statements"),
    ("SELECT id FROM transactions;; ", "multiple_statements"),
    ("WITH t AS (SELECT id FROM transactions) SELECT id FROM t", "unsupported"),
    ("SELECT id FROM transactions UNION SELECT id FROM customers", "unsupported"),
    ("SELECT id FROM transactions WHERE id IN (SELECT id FROM customers)", "unsupported"),
    ("SELECT id FROM (SELECT id FROM transactions) t", "unsupported"),
    ("SELECT (SELECT 1) FROM transactions", "unsupported"),
    ("SELECT id FROM transactions -- comment", "comment"),
    ("SELECT id FROM transactions /* x */", "comment"),
    ("SELECT id FROM transactions # x", "comment"),
    ("SELECT id FROM transactions WHERE id = @x", "variable"),
    ("SELECT @@version", "variable"),
    ("SELECT id FROM transactions WHERE id = ?", "variable"),
    ("SELECT SLEEP(5) FROM transactions", "function_not_allowed"),
    ("SELECT BENCHMARK(1000000, MD5('x')) FROM transactions", "function_not_allowed"),
    ("SELECT LOAD_FILE('/etc/passwd') FROM transactions", "function_not_allowed"),
    ("SELECT CONCAT(status, 'x') FROM transactions", "function_not_allowed"),
    ("SELECT id FROM nishjay_dev.customers", "unsupported"),
    ("SELECT id FROM information_schema.tables", "unsupported"),
    ("SELECT id FROM transactions INTO OUTFILE '/tmp/x'", "unsupported"),
    ("SELECT id FROM transactions FOR UPDATE", "unsupported"),
    ("SELECT id FROM transactions LOCK IN SHARE MODE", "unsupported"),
    ('SELECT id FROM transactions WHERE status = "completed"', "double_quote"),
    ("SELECT id FROM transactions WHERE status = 'a\\' OR 1=1 -- '", "backslash"),
    ("SELECT id FROM transactions CROSS JOIN customers", "unsupported"),
    ("SELECT id FROM transactions NATURAL JOIN customers", "unsupported"),
    ("SELECT t.id FROM transactions t RIGHT JOIN customers c ON t.customer_id = c.id", "unsupported"),
    ("SELECT t.id FROM transactions t JOIN customers c ON t.customer_id = c.id OR 1 = 1", "unsupported"),
    ("SELECT t.id FROM transactions t JOIN customers c USING (id)", "unsupported"),
    ("SELECT id FROM transactions LIMIT 1, 2", "unsupported"),
    ("SELECT `id` FROM `transactions` WHERE `id;drop` = 1", "identifier"),
    ("", "empty"),
    ("SELECT " + "id, " * 2000 + "id FROM transactions", "too_long"),
])  # fmt: skip
def test_unsafe_or_unsupported_syntax_is_rejected(sql, code):
    assert rejected(sql).code == code


def test_quote_is_data_not_syntax():
    # A classic injection payload is only a text value: '' is an escaped quote inside the literal.
    e = rejected("SELECT id FROM transactions WHERE status = 'x'' OR ''1''=''1'")
    assert e.code == "invalid_value"  # not a valid status, so it never reaches MySQL
    sql = compiled("SELECT id FROM transactions WHERE channel IN ('upi')")
    assert "%s" in sql and "upi" not in sql  # values are bound parameters, never part of the SQL text


def test_deep_nesting_is_bounded():
    assert rejected("SELECT id FROM transactions WHERE " + "(" * 40 + "id = 1" + ")" * 40).code == "limit"


# ------------------------------------------------------------------ tables, columns and policy


def test_unknown_and_unauthorised_tables_look_the_same():
    a, b = rejected("SELECT id FROM users"), rejected("SELECT id FROM no_such_table")
    assert a.code == b.code == "table_not_permitted"
    assert rejected("SELECT id FROM support_tickets").code == "table_not_permitted"  # analyst has no ticket permission
    assert rejected("SELECT id FROM kyc_documents").code == "table_not_permitted"


def test_other_roles_cannot_use_analyst_tables():
    # Task 08: fraud investigators hold the loans gate (related evidence), so a table neither role may read is used for them.
    for role, table in (("fraud", "crm_notes"), ("support", "loans")):
        e = rejected(f"SELECT id FROM {table}", Principal(9, role))
        assert e.code == "table_not_permitted"


def test_denied_and_unknown_columns_are_rejected_everywhere():
    assert rejected("SELECT full_name FROM customers").code == "column_not_permitted"
    assert rejected("SELECT id FROM customers WHERE full_name = 'x'").code == "column_not_permitted"
    assert rejected("SELECT phone FROM customers").code == "column_not_permitted"  # no rule: default deny
    assert rejected("SELECT created_at FROM customers").code == "column_not_permitted"  # not in the catalog
    assert rejected("SELECT c.full_name FROM transactions t JOIN customers c ON t.customer_id = c.id").code == "column_not_permitted"


@pytest.mark.parametrize("sql", [
    "SELECT id FROM customers WHERE card_number = '4111111111111111'",
    "SELECT id FROM customers WHERE card_number LIKE '4111%'",
    "SELECT card_number, COUNT(*) FROM customers GROUP BY card_number",
    "SELECT id FROM customers ORDER BY card_number",
    "SELECT COUNT(DISTINCT card_number) FROM customers",
    "SELECT MAX(card_number) FROM customers",
    "SELECT DISTINCT card_number FROM customers",
    "SELECT segment FROM customers GROUP BY segment HAVING MIN(card_number) > '4'",
    "SELECT t.id FROM transactions t JOIN customers c ON t.counterparty = c.card_number",
    "SELECT id FROM transactions WHERE counterparty IS NULL",
])  # fmt: skip
def test_masked_columns_cannot_be_used_to_compute(sql):
    assert rejected(sql).code == "masked_column_use"


def test_masked_columns_are_selectable_and_masked_on_output():
    p = plan("SELECT c.id, c.card_number FROM customers c")
    out = {o.name: o for o in p.outputs}
    assert out["card_number"].strategy == "account" and out["card_number"].role == "masked"
    assert out["id"].strategy == "none" and out["id"].role == "dimension"


def test_select_star_expands_to_permitted_columns_only():
    p = plan("SELECT * FROM customers")
    assert [o.name for o in p.outputs] == ["id", "card_number", "segment"]
    assert p.warnings and "not permitted" in p.warnings[0]


def test_aliases_cannot_hide_columns():
    assert rejected("SELECT x.card_number AS id FROM customers x WHERE x.card_number = '1'").code == "masked_column_use"
    p = plan("SELECT card_number AS segment FROM customers")
    assert p.outputs[0].strategy == "account"  # the alias does not change the masking
    assert rejected("SELECT t.id FROM transactions t JOIN transactions t ON t.id = t.id").code == "syntax"  # alias reuse
    assert rejected("SELECT id FROM transactions t JOIN customers c ON t.customer_id = c.id").code == "syntax"  # ambiguous


def test_joins_are_validated_and_scoped():
    p = plan("SELECT t.status, COUNT(*) AS n FROM transactions t LEFT JOIN customers c ON t.customer_id = c.id GROUP BY t.status")
    sql = str(p.select.compile(dialect=mysql.dialect()))
    assert "LEFT OUTER JOIN customers AS c ON t.customer_id = c.id" in sql
    assert rejected("SELECT t.id FROM transactions t JOIN customers c ON t.id = t.customer_id").code == "syntax"


def test_aggregates_get_the_small_group_threshold_and_group_rules():
    sql = compiled("SELECT status, COUNT(*) AS n FROM transactions GROUP BY status")
    assert "HAVING count(*) >= %s" in sql
    assert plan("SELECT COUNT(*) FROM transactions").suppressed_select is not None
    assert rejected("SELECT status, channel, COUNT(*) FROM transactions GROUP BY status").code == "syntax"
    assert rejected("SELECT * FROM transactions GROUP BY status").code == "unsupported"
    assert rejected("SELECT id FROM transactions WHERE COUNT(*) > 1").code == "syntax"
    assert rejected("SELECT SUM(status) FROM transactions").code == "syntax"  # SUM needs a number


def test_timeout_and_row_cap_are_always_applied():
    p = plan("SELECT id FROM transactions LIMIT 999999", max_rows=1000, timeout_ms=1234)
    sql = str(p.select.compile(dialect=mysql.dialect()))
    assert "MAX_EXECUTION_TIME(1234)" in sql and p.limit == 1000 and p.warnings
    assert plan("SELECT id FROM transactions").limit == 1000
    assert rejected("SELECT id FROM transactions LIMIT 10 OFFSET 20000").code == "limit"


def test_values_are_type_checked_and_bound():
    assert rejected("SELECT id FROM transactions WHERE amount = 'abc'").code == "invalid_value"
    assert rejected("SELECT id FROM transactions WHERE occurred_at > 'yesterday'").code == "invalid_value"
    assert rejected("SELECT id FROM transactions WHERE id = NULL").code == "syntax"
    assert rejected("SELECT id FROM transactions WHERE 1 = 1").code == "syntax"
    plan("SELECT id FROM transactions WHERE occurred_at >= '2026-10-01' AND amount BETWEEN 1 AND 99.5 AND status NOT IN ('failed')")


def test_canonical_rendering_round_trips():
    sql = "select t.status , count(*) n from transactions t where t.amount>10 group by t.status order by n desc limit 5"
    once = render(parse(sql))
    assert render(parse(once)) == once and once.startswith("SELECT t.status,")


# ------------------------------------------------------------------ export writers


def test_csv_neutralises_formulas_and_uses_utf8_bom():
    data = exporters.to_csv(["a", "b"], [{"a": "=HYPERLINK(\"x\")", "b": "-12"}, {"a": "@SUM(A1)", "b": "₹ 10"}])
    assert data.startswith("﻿".encode())
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    assert rows[1] == ["'=HYPERLINK(\"x\")", "-12"] and rows[2][0] == "'@SUM(A1)" and rows[2][1] == "₹ 10"


def test_xlsx_is_a_valid_workbook_with_inline_strings():
    data = exporters.to_xlsx(["name", "n"], [{"name": "=cmd|'/c calc'!A1", "n": 3}, {"name": "••••1111", "n": None}])
    z = zipfile.ZipFile(io.BytesIO(data))
    assert z.testzip() is None and "xl/worksheets/sheet1.xml" in z.namelist()
    sheet = z.read("xl/worksheets/sheet1.xml").decode()
    assert "<f>" not in sheet and 't="inlineStr"' in sheet and "<v>3</v>" in sheet and "••••1111" in sheet
    assert exporters.safe_filename("../../etc/passwd", "csv") == "etc_passwd.csv"
