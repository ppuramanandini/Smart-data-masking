"""Strict parser for the analyst's read-only SQL subset (Task 06).

Security model: the analyst's SQL text is NEVER sent to MySQL. It is tokenised and parsed here into a small AST
by a recursive-descent parser that accepts only an allowlisted grammar; ``app.analyst.planner`` then checks every
table and column against the caller's permissions and policy and compiles the AST to SQLAlchemy Core with bound
parameters. Anything outside the grammar is a ``QueryRejected`` with a safe message and a position.

Accepted grammar (case-insensitive keywords)::

    SELECT [DISTINCT] item {, item} | *
    FROM table [[AS] alias] { [INNER | LEFT [OUTER]] JOIN table [[AS] alias] ON col = col }   (at most 3 joins)
    [WHERE condition] [GROUP BY expr {, expr}] [HAVING condition]
    [ORDER BY expr|alias|ordinal [ASC|DESC] {, ...}] [LIMIT n [OFFSET n]] [;]

    item      := expr [[AS] alias] | alias.*
    expr      := col | COUNT(*) | COUNT([DISTINCT] col) | SUM|AVG|MIN|MAX(col) | DATE|YEAR|MONTH(col)
    col       := name | alias.name
    condition := OR / AND / NOT / parentheses over predicates:
                 operand (= | != | <> | < | <= | > | >=) operand | operand [NOT] IN (literal, ...)
                 | operand [NOT] BETWEEN literal AND literal | operand IS [NOT] NULL | operand [NOT] LIKE 'text'
    literal   := integer | decimal | 'string' ('' escapes) | NULL | TRUE | FALSE

Rejected, with an explicit reason: any statement other than SELECT (INSERT, UPDATE, DELETE, DROP, ALTER, CREATE,
TRUNCATE, GRANT, ...), multiple statements, WITH / CTEs, UNION / INTERSECT / EXCEPT, subqueries, comments, user or
system variables, any function not listed above, schema-qualified names, INTO / OUTFILE, FOR UPDATE / locking
clauses, backslash escapes and double-quoted strings, over-long or over-deep input.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Union

MAX_SQL_LENGTH = 5000
MAX_TOKENS = 1500
MAX_DEPTH = 16
MAX_IN_LIST = 100
MAX_ITEMS = 40
MAX_JOINS = 3
MAX_LIMIT_LITERAL = 1_000_000

IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
KEYWORDS = frozenset(
    """SELECT DISTINCT FROM WHERE AND OR NOT IN BETWEEN IS NULL LIKE AS JOIN INNER LEFT OUTER ON GROUP BY HAVING
    ORDER ASC DESC LIMIT OFFSET TRUE FALSE""".split()
)
AGGREGATES = frozenset({"COUNT", "SUM", "AVG", "MIN", "MAX"})
BUCKETS = frozenset({"DATE", "YEAR", "MONTH"})
WRITE_OR_ADMIN = frozenset(
    """INSERT UPDATE DELETE DROP ALTER CREATE TRUNCATE GRANT REVOKE REPLACE CALL LOAD SET USE SHOW EXPLAIN DESCRIBE DESC
    HANDLER LOCK UNLOCK RENAME DO PREPARE EXECUTE DEALLOCATE KILL FLUSH RESET PURGE OPTIMIZE ANALYZE REPAIR CHECK
    INSTALL UNINSTALL SHUTDOWN BEGIN COMMIT ROLLBACK SAVEPOINT START XA IMPORT TABLE VALUES""".split()
)
FORBIDDEN_WORDS = {
    "WITH": "CTEs (WITH ...) are not supported.",
    "UNION": "UNION is not supported: run one SELECT at a time.",
    "INTERSECT": "INTERSECT is not supported.",
    "EXCEPT": "EXCEPT is not supported.",
    "INTO": "SELECT ... INTO is not allowed: queries are read-only.",
    "OUTFILE": "Writing files is not allowed.",
    "DUMPFILE": "Writing files is not allowed.",
    "FOR": "Locking clauses (FOR UPDATE / FOR SHARE) are not allowed.",
    "LOCK": "Locking clauses are not allowed.",
    "WINDOW": "Window functions are not supported.",
    "OVER": "Window functions are not supported.",
    "PARTITION": "Partition selection is not supported.",
    "STRAIGHT_JOIN": "Join hints are not supported.",
    "NATURAL": "NATURAL joins are not supported: use JOIN ... ON a = b.",
    "CROSS": "CROSS joins are not supported: use JOIN ... ON a = b.",
    "RIGHT": "RIGHT joins are not supported: use LEFT JOIN with the tables swapped.",
    "FULL": "FULL joins are not supported.",
    "USING": "JOIN ... USING is not supported: use JOIN ... ON a = b.",
    "INFORMATION_SCHEMA": "System schemas are not available.",
    "PERFORMANCE_SCHEMA": "System schemas are not available.",
    "MYSQL": "System schemas are not available.",
    "SYS": "System schemas are not available.",
}


class QueryRejected(Exception):
    """A query the analyst may not run. ``code`` is a stable reason code; ``message`` is safe to show
    (it never contains values from the database); ``pos`` is a character offset into the submitted text."""

    def __init__(self, code: str, message: str, pos: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.pos = pos

    def out(self) -> dict[str, object]:
        return {"code": self.code, "message": self.message, "pos": self.pos}


# ---------------------------------------------------------------------------------------- AST


@dataclass(frozen=True)
class Col:
    table: str | None
    name: str
    pos: int


@dataclass(frozen=True)
class Agg:
    func: str  # COUNT SUM AVG MIN MAX
    arg: Col | None  # None = COUNT(*)
    distinct: bool
    pos: int


@dataclass(frozen=True)
class Bucket:
    func: str  # DATE YEAR MONTH
    arg: Col
    pos: int


@dataclass(frozen=True)
class Lit:
    value: object  # int | Decimal | str | bool | None
    kind: str  # int dec str null bool
    pos: int


@dataclass(frozen=True)
class Star:
    table: str | None
    pos: int


Expr = Union[Col, Agg, Bucket]
Operand = Union[Col, Agg, Bucket, Lit]


@dataclass(frozen=True)
class Item:
    expr: Expr | Star
    alias: str | None


@dataclass(frozen=True)
class TableRef:
    name: str
    alias: str | None
    pos: int


@dataclass(frozen=True)
class Join:
    kind: str  # INNER LEFT
    table: TableRef
    left: Col
    right: Col


@dataclass(frozen=True)
class Compare:
    op: str
    left: Operand
    right: Operand


@dataclass(frozen=True)
class InList:
    operand: Operand
    values: tuple[Lit, ...]
    negated: bool


@dataclass(frozen=True)
class Between:
    operand: Operand
    low: Lit
    high: Lit
    negated: bool


@dataclass(frozen=True)
class IsNull:
    operand: Operand
    negated: bool


@dataclass(frozen=True)
class Like:
    operand: Operand
    pattern: Lit
    negated: bool


@dataclass(frozen=True)
class BoolOp:
    op: str  # AND OR
    items: tuple["Cond", ...]


@dataclass(frozen=True)
class Not:
    item: "Cond"


Cond = Union[Compare, InList, Between, IsNull, Like, BoolOp, Not]


@dataclass(frozen=True)
class OrderRef:
    """ORDER BY target that names a select alias or an ordinal (1-based)."""

    alias: str | None
    ordinal: int | None
    pos: int


@dataclass(frozen=True)
class Order:
    target: Expr | OrderRef
    desc: bool


@dataclass(frozen=True)
class Query:
    distinct: bool
    items: tuple[Item, ...]
    table: TableRef
    joins: tuple[Join, ...]
    where: Cond | None
    group_by: tuple[Expr | OrderRef, ...]
    having: Cond | None
    order_by: tuple[Order, ...]
    limit: int | None
    offset: int | None
    tables: tuple[TableRef, ...] = field(default=())


# ---------------------------------------------------------------------------------------- tokens


@dataclass(frozen=True)
class Tok:
    kind: str  # kw ident num str op end
    value: str
    pos: int
    quoted: bool = False


_OPS2 = ("<=", ">=", "<>", "!=")
_OPS1 = "=<>(),.*;"


def tokenize(sql: str) -> list[Tok]:
    if not isinstance(sql, str) or not sql.strip():
        raise QueryRejected("empty", "Enter a SELECT query.")
    if len(sql) > MAX_SQL_LENGTH:
        raise QueryRejected("too_long", f"The query is longer than {MAX_SQL_LENGTH} characters.")
    out: list[Tok] = []
    i, n = 0, len(sql)
    while i < n:
        ch = sql[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if sql.startswith("--", i) or ch == "#" or sql.startswith("/*", i):
            raise QueryRejected("comment", "Comments are not allowed in queries.", i)
        if ch in "@$?:":
            raise QueryRejected("variable", "Variables and parameters are not allowed.", i)
        if ch == '"':
            raise QueryRejected("double_quote", "Use single quotes for text values.", i)
        if ch == "'":
            j, buf = i + 1, []
            while True:
                if j >= n:
                    raise QueryRejected("syntax", "A text value is not closed with a single quote.", i)
                c = sql[j]
                if c == "\\":
                    raise QueryRejected("backslash", "Backslashes are not allowed in text values (use '' for a quote).", j)
                if c == "'":
                    if j + 1 < n and sql[j + 1] == "'":
                        buf.append("'")
                        j += 2
                        continue
                    break
                if ord(c) < 32 and c not in "\t":
                    raise QueryRejected("control_char", "Control characters are not allowed.", j)
                buf.append(c)
                j += 1
            if len(buf) > 255:
                raise QueryRejected("value_too_long", "Text values are limited to 255 characters.", i)
            out.append(Tok("str", "".join(buf), i))
            i = j + 1
            continue
        if ch == "`":
            j = sql.find("`", i + 1)
            name = sql[i + 1 : j] if j > 0 else ""
            if j < 0 or not IDENT_RE.fullmatch(name):
                raise QueryRejected("identifier", "Quoted names may contain only letters, digits and underscores.", i)
            out.append(Tok("ident", name, i, quoted=True))
            i = j + 1
            continue
        if ch.isdigit():
            m = re.compile(r"\d+(\.\d+)?").match(sql, i)
            assert m
            end = m.end()
            if end < n and (sql[end].isalpha() or sql[end] == "_"):
                raise QueryRejected("syntax", "Invalid number.", i)
            out.append(Tok("num", m.group(), i))
            i = end
            continue
        if ch.isalpha() or ch == "_":
            m = IDENT_RE.match(sql, i)
            if not m or (m.end() < n and (sql[m.end()].isalnum() or sql[m.end()] == "_")):
                raise QueryRejected("identifier", "Names are limited to 64 letters, digits and underscores.", i)
            word = m.group()
            up = word.upper()
            if up in FORBIDDEN_WORDS:
                raise QueryRejected("unsupported", FORBIDDEN_WORDS[up], i)
            out.append(Tok("kw" if up in KEYWORDS else "ident", up if up in KEYWORDS else word, i))
            i = m.end()
            continue
        two = sql[i : i + 2]
        if two in _OPS2:
            out.append(Tok("op", "!=" if two == "<>" else two, i))
            i += 2
            continue
        if ch in _OPS1:
            out.append(Tok("op", ch, i))
            i += 1
            continue
        raise QueryRejected("syntax", f"Unexpected character {ch!r}." if ch.isprintable() else "Unexpected character.", i)
        # (unreachable)
    if len(out) > MAX_TOKENS:
        raise QueryRejected("too_long", "The query is too long.")
    out.append(Tok("end", "", n))
    return out


# ---------------------------------------------------------------------------------------- parser


class _Parser:
    def __init__(self, toks: list[Tok]) -> None:
        self.t = toks
        self.i = 0
        self.depth = 0

    # -- helpers
    @property
    def cur(self) -> Tok:
        return self.t[self.i]

    def peek(self, k: int = 1) -> Tok:
        return self.t[min(self.i + k, len(self.t) - 1)]

    def is_kw(self, *words: str) -> bool:
        return self.cur.kind == "kw" and self.cur.value in words

    def is_op(self, op: str) -> bool:
        return self.cur.kind == "op" and self.cur.value == op

    def take(self) -> Tok:
        tok = self.cur
        self.i += 1
        return tok

    def expect_kw(self, word: str) -> Tok:
        if not self.is_kw(word):
            raise self.error(f"Expected {word}.")
        return self.take()

    def expect_op(self, op: str) -> Tok:
        if not self.is_op(op):
            raise self.error(f"Expected '{op}'.")
        return self.take()

    def error(self, message: str, code: str = "syntax") -> QueryRejected:
        tok = self.cur
        if tok.kind == "end":
            return QueryRejected(code, message + " The query ended too early.", tok.pos)
        return QueryRejected(code, message, tok.pos)

    def ident(self, what: str = "a name") -> Tok:
        tok = self.cur
        if tok.kind != "ident":
            if tok.kind == "kw":
                raise self.error(f"Expected {what}, found the keyword {tok.value}.")
            raise self.error(f"Expected {what}.")
        return self.take()

    # -- statement
    def statement(self) -> Query:
        first = self.cur
        if first.kind == "ident" and first.value.upper() in WRITE_OR_ADMIN:
            raise QueryRejected("not_read_only", f"Only read-only SELECT queries are allowed ({first.value.upper()} is not permitted).", first.pos)
        if not self.is_kw("SELECT"):
            raise self.error("A query must start with SELECT.", "not_read_only")
        q = self.select()
        if self.is_op(";"):
            self.take()
        if self.cur.kind != "end":
            if self.cur.kind == "kw" and self.cur.value == "SELECT" or (self.cur.kind == "ident" and self.cur.value.upper() in WRITE_OR_ADMIN):
                raise self.error("Only one statement can be run at a time.", "multiple_statements")
            raise self.error("Unexpected text after the end of the query.", "multiple_statements" if self.t[self.i - 1].value == ";" else "syntax")
        return q

    def select(self) -> Query:
        self.expect_kw("SELECT")
        distinct = False
        if self.is_kw("DISTINCT"):
            self.take()
            distinct = True
        items = [self.item()]
        while self.is_op(","):
            self.take()
            items.append(self.item())
            if len(items) > MAX_ITEMS:
                raise self.error(f"At most {MAX_ITEMS} result columns.", "limit")
        self.expect_kw("FROM")
        table = self.table_ref()
        joins: list[Join] = []
        while self.is_kw("JOIN", "INNER", "LEFT"):
            joins.append(self.join())
            if len(joins) > MAX_JOINS:
                raise self.error(f"At most {MAX_JOINS} joins.", "limit")
        where = None
        if self.is_kw("WHERE"):
            self.take()
            where = self.condition()
        group: list[Expr | OrderRef] = []
        if self.is_kw("GROUP"):
            self.take()
            self.expect_kw("BY")
            group.append(self.group_item())
            while self.is_op(","):
                self.take()
                group.append(self.group_item())
        having = None
        if self.is_kw("HAVING"):
            self.take()
            having = self.condition()
        order: list[Order] = []
        if self.is_kw("ORDER"):
            self.take()
            self.expect_kw("BY")
            order.append(self.order_item())
            while self.is_op(","):
                self.take()
                order.append(self.order_item())
        limit = offset = None
        if self.is_kw("LIMIT"):
            self.take()
            limit = self.int_lit("LIMIT")
            if self.is_op(","):
                raise self.error("Use LIMIT n OFFSET m.", "unsupported")
            if self.is_kw("OFFSET"):
                self.take()
                offset = self.int_lit("OFFSET")
        refs = (table, *(j.table for j in joins))
        return Query(distinct, tuple(items), table, tuple(joins), where, tuple(group), having, tuple(order), limit, offset, refs)

    def int_lit(self, what: str) -> int:
        tok = self.cur
        if tok.kind != "num" or "." in tok.value:
            raise self.error(f"{what} needs a whole number.")
        self.take()
        value = int(tok.value)
        if value > MAX_LIMIT_LITERAL:
            raise QueryRejected("limit", f"{what} is too large.", tok.pos)
        return value

    def item(self) -> Item:
        if self.is_op("*"):
            pos = self.take().pos
            return Item(Star(None, pos), None)
        if self.cur.kind == "ident" and self.peek().kind == "op" and self.peek().value == "." and self.peek(2).kind == "op" and self.peek(2).value == "*":
            tok = self.take()
            self.take()
            self.take()
            return Item(Star(tok.value, tok.pos), None)
        expr = self.expr()
        alias = None
        if self.is_kw("AS"):
            self.take()
            alias = self.ident("a column alias").value
        elif self.cur.kind == "ident":
            alias = self.take().value
        return Item(expr, alias)

    def expr(self) -> Expr:
        tok = self.cur
        if tok.kind == "op" and tok.value == "(":
            if self.peek().kind == "kw" and self.peek().value == "SELECT":
                raise self.error("Subqueries are not supported.", "unsupported")
            raise self.error("Parentheses are only allowed around conditions.")
        if tok.kind == "kw" and tok.value == "SELECT":
            raise self.error("Subqueries are not supported.", "unsupported")
        if tok.kind != "ident":
            raise self.error("Expected a column, COUNT/SUM/AVG/MIN/MAX(...) or DATE/YEAR/MONTH(...).")
        if self.peek().kind == "op" and self.peek().value == "(":
            name = tok.value.upper()
            if name in AGGREGATES:
                return self.aggregate()
            if name in BUCKETS:
                self.take()
                self.take()
                arg = self.col()
                self.expect_op(")")
                return Bucket(name, arg, tok.pos)
            raise QueryRejected("function_not_allowed", f"The function {tok.value} is not allowed. Allowed: COUNT, SUM, AVG, MIN, MAX, DATE, YEAR, MONTH.", tok.pos)
        return self.col()

    def aggregate(self) -> Agg:
        tok = self.take()
        func = tok.value.upper()
        self.expect_op("(")
        if self.is_kw("SELECT"):
            raise self.error("Subqueries are not supported.", "unsupported")
        if func == "COUNT" and self.is_op("*"):
            self.take()
            self.expect_op(")")
            return Agg("COUNT", None, False, tok.pos)
        distinct = False
        if self.is_kw("DISTINCT"):
            if func != "COUNT":
                raise self.error("DISTINCT is only supported inside COUNT.", "unsupported")
            self.take()
            distinct = True
        arg = self.col()
        self.expect_op(")")
        return Agg(func, arg, distinct, tok.pos)

    def col(self) -> Col:
        first = self.ident("a column name")
        if self.is_op("."):
            self.take()
            second = self.ident("a column name")
            if self.is_op("."):
                raise self.error("Schema-qualified names are not allowed.", "unsupported")
            return Col(first.value, second.value, first.pos)
        if self.is_op("("):
            raise QueryRejected("function_not_allowed", f"The function {first.value} is not allowed here.", first.pos)
        return Col(None, first.value, first.pos)

    def table_ref(self) -> TableRef:
        if self.is_op("("):
            raise self.error("Subqueries and derived tables are not supported.", "unsupported")
        tok = self.ident("a table name")
        if self.is_op("."):
            raise QueryRejected("unsupported", "Schema-qualified table names are not allowed: choose the database in the selector.", tok.pos)
        alias = None
        if self.is_kw("AS"):
            self.take()
            alias = self.ident("a table alias").value
        elif self.cur.kind == "ident":
            alias = self.take().value
        return TableRef(tok.value, alias, tok.pos)

    def join(self) -> Join:
        kind = "INNER"
        if self.is_kw("LEFT"):
            self.take()
            kind = "LEFT"
            if self.is_kw("OUTER"):
                self.take()
        elif self.is_kw("INNER"):
            self.take()
        self.expect_kw("JOIN")
        table = self.table_ref()
        if not self.is_kw("ON"):
            raise self.error("A JOIN needs ON a = b.", "unsupported")
        self.take()
        left = self.col()
        if not self.is_op("="):
            raise self.error("JOIN conditions must be a single equality: ON a.x = b.y.", "unsupported")
        self.take()
        right = self.col()
        if self.is_kw("AND", "OR"):
            raise self.error("JOIN conditions must be a single equality; put other conditions in WHERE.", "unsupported")
        return Join(kind, table, left, right)

    def group_item(self) -> Expr | OrderRef:
        if self.cur.kind == "num":
            tok = self.cur
            return OrderRef(None, self.int_lit("GROUP BY"), tok.pos)
        return self.expr()

    def order_item(self) -> Order:
        tok = self.cur
        target: Expr | OrderRef
        if tok.kind == "num":
            target = OrderRef(None, self.int_lit("ORDER BY"), tok.pos)
        else:
            target = self.expr()
        desc = False
        if self.is_kw("ASC"):
            self.take()
        elif self.is_kw("DESC"):
            self.take()
            desc = True
        return Order(target, desc)

    # -- conditions
    def condition(self) -> Cond:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.error("The condition is nested too deeply.", "limit")
        items = [self.and_cond()]
        while self.is_kw("OR"):
            self.take()
            items.append(self.and_cond())
        self.depth -= 1
        return items[0] if len(items) == 1 else BoolOp("OR", tuple(items))

    def and_cond(self) -> Cond:
        items = [self.not_cond()]
        while self.is_kw("AND"):
            self.take()
            items.append(self.not_cond())
        return items[0] if len(items) == 1 else BoolOp("AND", tuple(items))

    def not_cond(self) -> Cond:
        if self.is_kw("NOT"):
            self.take()
            return Not(self.not_cond())
        if self.is_op("("):
            if self.peek().kind == "kw" and self.peek().value == "SELECT":
                raise self.error("Subqueries are not supported.", "unsupported")
            self.take()
            inner = self.condition()
            self.expect_op(")")
            return inner
        return self.predicate()

    def operand(self) -> Operand:
        tok = self.cur
        if tok.kind in ("num", "str") or (tok.kind == "kw" and tok.value in ("NULL", "TRUE", "FALSE")):
            return self.literal()
        if tok.kind == "op" and tok.value == "(" and self.peek().kind == "kw" and self.peek().value == "SELECT":
            raise self.error("Subqueries are not supported.", "unsupported")
        return self.expr()

    def literal(self) -> Lit:
        tok = self.take()
        if tok.kind == "num":
            return Lit(Decimal(tok.value), "dec", tok.pos) if "." in tok.value else Lit(int(tok.value), "int", tok.pos)
        if tok.kind == "str":
            return Lit(tok.value, "str", tok.pos)
        if tok.value == "NULL":
            return Lit(None, "null", tok.pos)
        return Lit(tok.value == "TRUE", "bool", tok.pos)

    def predicate(self) -> Cond:
        left = self.operand()
        negated = False
        if self.is_kw("NOT"):
            self.take()
            negated = True
            if not self.is_kw("IN", "BETWEEN", "LIKE"):
                raise self.error("Expected IN, BETWEEN or LIKE after NOT.")
        if self.is_kw("IN"):
            self.take()
            self.expect_op("(")
            if self.is_kw("SELECT"):
                raise self.error("Subqueries are not supported.", "unsupported")
            values = [self.lit_only()]
            while self.is_op(","):
                self.take()
                values.append(self.lit_only())
                if len(values) > MAX_IN_LIST:
                    raise self.error(f"IN lists are limited to {MAX_IN_LIST} values.", "limit")
            self.expect_op(")")
            return InList(left, tuple(values), negated)
        if self.is_kw("BETWEEN"):
            self.take()
            low = self.lit_only()
            self.expect_kw("AND")
            high = self.lit_only()
            return Between(left, low, high, negated)
        if self.is_kw("LIKE"):
            self.take()
            pattern = self.lit_only()
            if pattern.kind != "str":
                raise QueryRejected("syntax", "LIKE needs a text pattern.", pattern.pos)
            return Like(left, pattern, negated)
        if self.is_kw("IS"):
            self.take()
            neg = False
            if self.is_kw("NOT"):
                self.take()
                neg = True
            self.expect_kw("NULL")
            return IsNull(left, neg)
        if self.cur.kind == "op" and self.cur.value in ("=", "!=", "<", "<=", ">", ">="):
            op = self.take().value
            right = self.operand()
            return Compare(op, left, right)
        raise self.error("Expected a comparison (=, !=, <, <=, >, >=, IN, BETWEEN, LIKE or IS NULL).")

    def lit_only(self) -> Lit:
        tok = self.cur
        if tok.kind in ("num", "str") or (tok.kind == "kw" and tok.value in ("NULL", "TRUE", "FALSE")):
            return self.literal()
        raise self.error("Expected a value (number, 'text', NULL, TRUE or FALSE).")


def parse(sql: str) -> Query:
    return _Parser(tokenize(sql)).statement()


# ---------------------------------------------------------------------------------------- canonical rendering


def _q(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_operand(o: Operand | OrderRef | Star) -> str:
    if isinstance(o, Col):
        return f"{o.table}.{o.name}" if o.table else o.name
    if isinstance(o, Agg):
        if o.arg is None:
            return "COUNT(*)"
        return f"{o.func}({'DISTINCT ' if o.distinct else ''}{render_operand(o.arg)})"
    if isinstance(o, Bucket):
        return f"{o.func}({render_operand(o.arg)})"
    if isinstance(o, Lit):
        if o.kind == "null":
            return "NULL"
        if o.kind == "bool":
            return "TRUE" if o.value else "FALSE"
        if o.kind == "str":
            return _q(str(o.value))
        return str(o.value)
    if isinstance(o, OrderRef):
        return o.alias if o.alias else str(o.ordinal)
    if isinstance(o, Star):
        return f"{o.table}.*" if o.table else "*"
    raise TypeError(type(o).__name__)


def render_cond(c: Cond, top: bool = True) -> str:
    if isinstance(c, Compare):
        return f"{render_operand(c.left)} {c.op} {render_operand(c.right)}"
    if isinstance(c, InList):
        return f"{render_operand(c.operand)} {'NOT ' if c.negated else ''}IN ({', '.join(render_operand(v) for v in c.values)})"
    if isinstance(c, Between):
        return f"{render_operand(c.operand)} {'NOT ' if c.negated else ''}BETWEEN {render_operand(c.low)} AND {render_operand(c.high)}"
    if isinstance(c, IsNull):
        return f"{render_operand(c.operand)} IS {'NOT ' if c.negated else ''}NULL"
    if isinstance(c, Like):
        return f"{render_operand(c.operand)} {'NOT ' if c.negated else ''}LIKE {render_operand(c.pattern)}"
    if isinstance(c, Not):
        return f"NOT ({render_cond(c.item, False)})"
    if isinstance(c, BoolOp):
        inner = f" {c.op} ".join(render_cond(i, False) if not isinstance(i, BoolOp) else f"({render_cond(i, False)})" for i in c.items)
        return inner
    raise TypeError(type(c).__name__)


def render(q: Query) -> str:
    """Canonical, re-parseable SQL text (used by Format SQL and stored in history / saved queries)."""
    lines = []
    items = []
    for it in q.items:
        text = render_operand(it.expr)
        items.append(f"{text} AS {it.alias}" if it.alias else text)
    lines.append(("SELECT DISTINCT " if q.distinct else "SELECT ") + ",\n       ".join(items))

    def tref(t: TableRef) -> str:
        return f"{t.name} AS {t.alias}" if t.alias else t.name

    lines.append(f"FROM {tref(q.table)}")
    for j in q.joins:
        lines.append(f"{'LEFT JOIN' if j.kind == 'LEFT' else 'JOIN'} {tref(j.table)} ON {render_operand(j.left)} = {render_operand(j.right)}")
    if q.where is not None:
        lines.append(f"WHERE {render_cond(q.where)}")
    if q.group_by:
        lines.append("GROUP BY " + ", ".join(render_operand(g) for g in q.group_by))
    if q.having is not None:
        lines.append(f"HAVING {render_cond(q.having)}")
    if q.order_by:
        lines.append("ORDER BY " + ", ".join(render_operand(o.target) + (" DESC" if o.desc else "") for o in q.order_by))
    if q.limit is not None:
        lines.append(f"LIMIT {q.limit}" + (f" OFFSET {q.offset}" if q.offset is not None else ""))
    return "\n".join(lines)
