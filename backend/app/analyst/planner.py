"""Authorise and compile a parsed analyst query (Task 06).

Input: the AST from ``app.analyst.sqlguard``. Output: a SQLAlchemy Core ``Select`` (bound parameters only) plus
the metadata needed to mask every returned value. Rules, checked for every referenced table and column at the
moment of planning (never cached between runs):

* Tables: only the business datasets the caller's role has a read permission AND a record scope for. Unknown and
  unauthorised tables get the same message. The role's record scope is added to the SQL for every table.
* Columns: only columns of the privacy catalog. Their effective policy comes from ``PrivacyEngine.evaluate``:
    - selecting a column needs an ALLOW rule; its value is masked with the rule's strategy before it is returned;
    - using a column to compute (WHERE, JOIN ON, GROUP BY, ORDER BY, HAVING, DISTINCT, any aggregate argument,
      DATE/YEAR/MONTH) needs it to be visible UNMASKED (strategy ``none``): otherwise the result would reveal
      hidden values (the same rule the engine applies to filters);
    - a column without an ALLOW rule cannot be used anywhere (default deny).
* Aggregates (any COUNT/SUM/AVG/MIN/MAX, GROUP BY or HAVING): groups with fewer than ``k`` rows are removed in SQL
  (``HAVING COUNT(*) >= k``) and their number is reported (small-group protection).
* Size: at most ``max_rows`` rows are fetched; MySQL stops the statement after ``timeout_ms``
  (``MAX_EXECUTION_TIME`` optimiser hint).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, Date, DateTime, Enum, Integer, Numeric, String, Text, and_, bindparam, distinct, func, not_, or_, select, type_coerce
from sqlalchemy.sql import ColumnElement, Select

from app.auth.permissions import permissions_for
from app.models.enums import MaskingStrategy, PrivacyOperation, RoleCode
from app.privacy import AccessRequest, FieldDecision, PrivacyEngine, Principal
from app.privacy.catalog import CATALOG
from app.privacy.engine import FAILURE_REASONS
from app.privacy.strategies import REDACTED, apply_strategy
from app.services.protected_data import RESOURCES
from app.analyst import sqlguard as g
from app.analyst.sqlguard import QueryRejected

MAX_OFFSET = 10_000
GROUP_N = "__group_n"


class PolicyUnavailable(Exception):
    """The policy store could not be read: deny (fail closed)."""


@dataclass
class Output:
    name: str
    kind: str  # column | aggregate | bucket
    table: str | None
    field: str | None
    strategy: str | None  # masking applied to a column output; None for computed values
    reveal_first: int | None = None
    reveal_last: int | None = None
    numeric: bool = False
    func: str | None = None

    @property
    def role(self) -> str:
        if self.kind == "aggregate":
            return "measure"
        if self.kind == "bucket":
            return "dimension"
        if self.strategy == MaskingStrategy.NONE.value:
            is_key = self.field == "id" or (self.field or "").endswith("_id")  # identifiers are categories, not quantities
            return "measure" if self.numeric and not is_key else "dimension"
        return "masked"

    def out(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "source": f"{self.table}.{self.field}" if self.field else None,
                "strategy": self.strategy, "masked": self.kind == "column" and self.strategy != MaskingStrategy.NONE.value,
                "role": self.role, "numeric": self.numeric, "func": self.func}  # fmt: skip


@dataclass
class Plan:
    select: Select
    outputs: list[Output]
    tables: list[str]
    aggregate: bool
    canonical_sql: str
    limit: int
    k: int
    suppressed_select: Select | None
    warnings: list[str] = field(default_factory=list)
    fields_used: dict[str, set[str]] = field(default_factory=dict)  # table -> fields referenced in any way


@dataclass
class _Binding:
    alias: str
    resource: str
    table: Any  # aliased Table


def accessible_tables(principal: Principal) -> list[str]:
    perms = permissions_for(principal.role)
    try:
        role = RoleCode(principal.role)
    except ValueError:
        return []
    return [name for name, spec in RESOURCES.items() if spec.read_permission in perms and role in spec.scopes]


def _is_numeric(col: Any) -> bool:
    return isinstance(col.type, (Integer, Numeric)) and not isinstance(col.type, Boolean)


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


class Planner:
    def __init__(self, privacy: PrivacyEngine, principal: Principal) -> None:
        self._privacy = privacy
        self._principal = principal
        self._decisions: dict[str, dict[str, FieldDecision]] = {}
        self._used: dict[str, set[str]] = {}

    # ------------------------------------------------------------------ policy

    def decisions(self, resource: str, operation: PrivacyOperation = PrivacyOperation.READ) -> dict[str, FieldDecision]:
        key = f"{resource}:{operation.value}"
        if key not in self._decisions:
            d = self._privacy.evaluate(self._principal, AccessRequest(resource=resource, operation=operation.value))
            if d.reason in FAILURE_REASONS:
                raise PolicyUnavailable(d.reason.value)
            self._decisions[key] = {f.field: f for f in d.fields}
        return self._decisions[key]

    def _check(self, b: _Binding, name: str, use: str, pos: int) -> FieldDecision:
        if name not in CATALOG[b.resource]:
            raise QueryRejected("column_not_permitted", f"Column {b.alias}.{name} does not exist or is not available to you.", pos)
        fd = self.decisions(b.resource).get(name)
        self._used.setdefault(b.resource, set()).add(name)
        if fd is None or not fd.allowed:
            raise QueryRejected("column_not_permitted", f"Column {b.alias}.{name} is not permitted for your role ({fd.reason.value if fd else 'no_field_rule'}).", pos)
        if use != "select" and fd.strategy is not MaskingStrategy.NONE:
            raise QueryRejected(
                "masked_column_use",
                f"Column {b.alias}.{name} is masked ({fd.strategy.value if fd.strategy else 'masked'}); it cannot be used in {use} "
                "because the result would reveal hidden values.", pos,
            )  # fmt: skip
        return fd

    # ------------------------------------------------------------------ entry point

    def plan(self, sql: str, *, max_rows: int, timeout_ms: int, k: int) -> Plan:
        q = g.parse(sql)
        allowed = set(accessible_tables(self._principal))
        bindings: dict[str, _Binding] = {}
        order: list[_Binding] = []
        for ref in q.tables:
            if ref.name not in allowed:
                raise QueryRejected("table_not_permitted", f"Table {ref.name} does not exist or is not available to you.", ref.pos)
            alias = ref.alias or ref.name
            if alias.lower() in {a.lower() for a in bindings}:
                raise QueryRejected("syntax", f"The table name or alias {alias} is used twice; give each table its own alias.", ref.pos)
            b = _Binding(alias, ref.name, RESOURCES[ref.name].table.alias(alias))
            bindings[alias] = b
            order.append(b)
        self._bindings = bindings
        self._order = order
        role = RoleCode(self._principal.role)

        # FROM / JOIN, with the role's record scope on every table
        base = order[0]
        from_ = base.table
        where_scope: list[ColumnElement[bool]] = list(RESOURCES[base.resource].scopes[role](self._principal, base.table))
        for j, b in zip(q.joins, order[1:], strict=True):
            lc, lb = self._col(j.left, "JOIN conditions")
            rc, rb = self._col(j.right, "JOIN conditions")
            if b not in (lb, rb) or lb is rb:
                raise QueryRejected("syntax", f"The ON condition must compare a column of {b.alias} with a column of an earlier table.", j.left.pos)
            scope = list(RESOURCES[b.resource].scopes[role](self._principal, b.table))
            on = and_(lc == rc, *scope) if j.kind == "LEFT" else lc == rc
            if j.kind == "INNER":
                where_scope.extend(scope)
            from_ = from_.join(b.table, on, isouter=j.kind == "LEFT")

        # SELECT list
        outputs: list[Output] = []
        cols: list[ColumnElement[Any]] = []
        keys: list[str | None] = []  # group key of each non-aggregate item
        warnings: list[str] = []
        has_agg = any(isinstance(it.expr, g.Agg) for it in q.items)
        aggregate = has_agg or bool(q.group_by) or q.having is not None
        names: set[str] = set()

        def label(base_name: str, explicit: bool, pos: int) -> str:
            name = base_name
            if explicit and (not g.IDENT_RE.fullmatch(name) or name.startswith("__")):
                raise QueryRejected("syntax", "Invalid column alias.", pos)
            n = 2
            while name.lower() in names:
                if explicit:
                    raise QueryRejected("syntax", f"The column alias {name} is used twice.", pos)
                name = f"{base_name}_{n}"
                n += 1
            names.add(name.lower())
            return name

        for it in q.items:
            e = it.expr
            if isinstance(e, g.Star):
                if aggregate or q.distinct:
                    raise QueryRejected("unsupported", "SELECT * cannot be combined with aggregates, GROUP BY or DISTINCT.", e.pos)
                targets = [bindings[e.table]] if e.table else order
                if e.table and e.table not in bindings:
                    raise QueryRejected("syntax", f"Unknown table alias {e.table}.", e.pos)
                hidden = 0
                for b in targets:
                    dec = self.decisions(b.resource)
                    for fname in CATALOG[b.resource]:
                        fd = dec.get(fname)
                        if fd is None or not fd.allowed:
                            hidden += 1
                            continue
                        self._used.setdefault(b.resource, set()).add(fname)
                        col = b.table.c[fname]
                        name = label(fname if len(targets) == 1 else f"{b.alias}_{fname}", False, e.pos)
                        cols.append(col.label(name))
                        keys.append(None)
                        outputs.append(Output(name, "column", b.resource, fname, fd.strategy.value if fd.strategy else None,
                                              fd.reveal_first, fd.reveal_last, _is_numeric(col)))  # fmt: skip
                if hidden:
                    warnings.append(f"{hidden} column(s) not permitted by policy were left out of SELECT *.")
                continue
            if isinstance(e, g.Agg):
                expr, out = self._agg(e)
                name = label(it.alias or (out.func.lower() + (f"_{e.arg.name}" if e.arg else "")), bool(it.alias), e.pos)
                out.name = name
                cols.append(expr.label(name))
                keys.append(None)
                outputs.append(out)
                continue
            use = "GROUP BY" if aggregate else ("DISTINCT" if q.distinct else "select")
            if isinstance(e, g.Bucket):
                expr, b, fname = self._bucket(e, use if use != "select" else "DATE/YEAR/MONTH")
                name = label(it.alias or f"{e.func.lower()}_{fname}", bool(it.alias), e.pos)
                cols.append(expr.label(name))
                keys.append(self._key(e))
                outputs.append(Output(name, "bucket", b.resource, fname, None, numeric=e.func != "DATE", func=e.func))
                continue
            col, b = self._col(e, use)
            fd = self.decisions(b.resource)[e.name]
            name = label(it.alias or e.name, bool(it.alias), e.pos)
            cols.append(col.label(name))
            keys.append(self._key(e))
            outputs.append(Output(name, "column", b.resource, e.name, fd.strategy.value if fd.strategy else None,
                                  fd.reveal_first, fd.reveal_last, _is_numeric(col)))  # fmt: skip
        if not cols:
            raise QueryRejected("no_visible_columns", "None of the selected columns is permitted for your role.")

        stmt = select(*cols).select_from(from_)

        # WHERE (+ scope)
        conds = list(where_scope)
        if q.where is not None:
            conds.append(self._cond(q.where, "WHERE", allow_agg=False))
        if conds:
            stmt = stmt.where(*conds)

        # GROUP BY
        group_keys: set[str] = set()
        group_exprs: list[ColumnElement[Any]] = []
        for gi in q.group_by:
            if isinstance(gi, g.OrderRef):
                idx = self._ref_index(gi, outputs)
                src = q.items[idx].expr if idx < len(q.items) else None
                if outputs[idx].kind == "aggregate" or not isinstance(src, (g.Col, g.Bucket)):
                    raise QueryRejected("syntax", "GROUP BY can only reference a non-aggregate result column.", gi.pos)
                gi = src  # noqa: PLW2901
            if isinstance(gi, g.Agg):
                raise QueryRejected("syntax", "Aggregates cannot be used in GROUP BY.", gi.pos)
            if isinstance(gi, g.Bucket):
                expr, _, _ = self._bucket(gi, "GROUP BY")
            else:
                expr, _ = self._col(gi, "GROUP BY")
            group_keys.add(self._key(gi))
            group_exprs.append(expr)
        if aggregate:
            for it, key in zip(q.items, keys, strict=False):
                if key is not None and key not in group_keys:
                    raise QueryRejected("syntax", f"{g.render_operand(it.expr)} must be aggregated or listed in GROUP BY.", getattr(it.expr, "pos", None))
            if group_exprs:
                stmt = stmt.group_by(*group_exprs)

        # HAVING (+ small-group protection)
        having: list[ColumnElement[bool]] = []
        if q.having is not None:
            if not aggregate:
                raise QueryRejected("syntax", "HAVING needs GROUP BY or an aggregate.")
            self._group_keys = group_keys
            having.append(self._cond(q.having, "HAVING", allow_agg=True))
        suppressed = None
        if aggregate:
            stmt = stmt.having(and_(func.count() >= bindparam("k_min", k), *having))
            probe = select(func.count().label(GROUP_N)).select_from(from_)
            if conds:
                probe = probe.where(*conds)
            if group_exprs:
                probe = probe.group_by(*group_exprs)
            if having:
                probe = probe.having(and_(*having))
            sub = probe.subquery()
            suppressed = select(func.count()).select_from(sub).where(sub.c[GROUP_N] < bindparam("k_max", k))

        # ORDER BY
        order_by: list[ColumnElement[Any]] = []
        for o in q.order_by:
            t = o.target
            if isinstance(t, g.OrderRef):
                expr = cols[self._ref_index(t, outputs)]
            elif isinstance(t, g.Col) and t.table is None and t.name.lower() in names and not self._is_column_name(t.name):
                expr = next(c for c, out in zip(cols, outputs, strict=True) if out.name.lower() == t.name.lower())
            elif isinstance(t, g.Agg):
                if not aggregate:
                    raise QueryRejected("syntax", "ORDER BY an aggregate needs GROUP BY.", t.pos)
                expr, _ = self._agg(t)
            elif isinstance(t, g.Bucket):
                expr, _, _ = self._bucket(t, "ORDER BY")
                if aggregate and self._key(t) not in group_keys:
                    raise QueryRejected("syntax", "ORDER BY must use a grouped column or an aggregate.", t.pos)
            else:
                expr, _ = self._col(t, "ORDER BY")
                if aggregate and self._key(t) not in group_keys:
                    raise QueryRejected("syntax", "ORDER BY must use a grouped column or an aggregate.", t.pos)
            order_by.append(expr.desc() if o.desc else expr.asc())
        if order_by:
            stmt = stmt.order_by(*order_by)
        if q.distinct:
            stmt = stmt.distinct()

        limit = min(q.limit if q.limit is not None else max_rows, max_rows)
        if q.offset is not None and q.offset > MAX_OFFSET:
            raise QueryRejected("limit", f"OFFSET is limited to {MAX_OFFSET}.")
        stmt = stmt.limit(limit + 1)
        if q.offset:
            stmt = stmt.offset(q.offset)
        if q.limit is not None and q.limit > max_rows:
            warnings.append(f"Results are limited to {max_rows} rows.")
        stmt = stmt.prefix_with(f"/*+ MAX_EXECUTION_TIME({int(timeout_ms)}) */", dialect="mysql")
        return Plan(stmt, outputs, [b.resource for b in order], aggregate, g.render(q), limit, k, suppressed, warnings,
                    {t: set(f) for t, f in self._used.items()})  # fmt: skip

    # ------------------------------------------------------------------ pieces

    def _is_column_name(self, name: str) -> bool:
        return any(name in CATALOG[b.resource] for b in self._order)

    def _ref_index(self, ref: g.OrderRef, outputs: list[Output]) -> int:
        if ref.ordinal is not None:
            if not 1 <= ref.ordinal <= len(outputs):
                raise QueryRejected("syntax", f"There is no result column number {ref.ordinal}.", ref.pos)
            return ref.ordinal - 1
        for i, out in enumerate(outputs):
            if out.name.lower() == (ref.alias or "").lower():
                return i
        raise QueryRejected("syntax", f"Unknown result column {ref.alias}.", ref.pos)

    def _binding_for(self, c: g.Col) -> _Binding:
        if c.table is not None:
            b = self._bindings.get(c.table) or next((x for a, x in self._bindings.items() if a.lower() == c.table.lower()), None)
            if b is None:
                raise QueryRejected("syntax", f"Unknown table or alias {c.table}.", c.pos)
            return b
        found = [b for b in self._order if c.name in CATALOG[b.resource]]
        if not found:
            raise QueryRejected("column_not_permitted", f"Column {c.name} does not exist or is not available to you.", c.pos)
        if len(found) > 1:
            raise QueryRejected("syntax", f"Column {c.name} is ambiguous: prefix it with a table alias.", c.pos)
        return found[0]

    def _col(self, c: g.Col, use: str) -> tuple[ColumnElement[Any], _Binding]:
        b = self._binding_for(c)
        self._check(b, c.name, use, c.pos)
        return b.table.c[c.name], b

    def _key(self, e: g.Col | g.Bucket) -> str:
        col = e.arg if isinstance(e, g.Bucket) else e
        b = self._binding_for(col)
        return f"{e.func}:{b.alias}.{col.name}" if isinstance(e, g.Bucket) else f"{b.alias}.{col.name}"

    def _bucket(self, e: g.Bucket, use: str) -> tuple[ColumnElement[Any], _Binding, str]:
        col, b = self._col(e.arg, use if use != "select" else "DATE/YEAR/MONTH")
        if not isinstance(col.type, (DateTime, Date)):
            raise QueryRejected("syntax", f"{e.func}() needs a date/time column.", e.pos)
        fn = {"DATE": func.date, "YEAR": func.year, "MONTH": func.month}[e.func]
        return fn(col), b, e.arg.name

    def _agg(self, e: g.Agg) -> tuple[ColumnElement[Any], Output]:
        if e.arg is None:
            return func.count(), Output("", "aggregate", None, None, None, numeric=True, func="COUNT")
        col, b = self._col(e.arg, "aggregates")
        if e.func in ("SUM", "AVG") and not _is_numeric(col):
            raise QueryRejected("syntax", f"{e.func}() needs a numeric column.", e.pos)
        if e.func == "COUNT":
            expr = func.count(distinct(col)) if e.distinct else func.count(col)
        else:
            expr = {"SUM": func.sum, "AVG": func.avg, "MIN": func.min, "MAX": func.max}[e.func](col)
        numeric = e.func in ("COUNT", "SUM", "AVG") or _is_numeric(col)
        return expr, Output("", "aggregate", b.resource, e.arg.name, None, numeric=numeric, func=e.func)

    # ------------------------------------------------------------------ conditions

    def _operand(self, o: g.Operand, ctx: str, allow_agg: bool) -> tuple[ColumnElement[Any] | None, Any]:
        """(sql expression, sql type) for column-like operands; (None, None) for literals."""
        if isinstance(o, g.Lit):
            return None, None
        if isinstance(o, g.Agg):
            if not allow_agg:
                raise QueryRejected("syntax", "Aggregates are not allowed in WHERE; use HAVING.", o.pos)
            expr, out = self._agg(o)
            return expr, Numeric() if out.numeric else String()
        if isinstance(o, g.Bucket):
            expr, _, _ = self._bucket(o, ctx)
            if ctx == "HAVING" and self._key(o) not in getattr(self, "_group_keys", set()):
                raise QueryRejected("syntax", "HAVING can only use grouped columns or aggregates.", o.pos)
            return expr, Date() if o.func == "DATE" else Integer()
        col, _ = self._col(o, ctx)
        if ctx == "HAVING" and self._key(o) not in getattr(self, "_group_keys", set()):
            raise QueryRejected("syntax", "HAVING can only use grouped columns or aggregates.", o.pos)
        return col, col.type

    @staticmethod
    def _coerce(lit: g.Lit, sqltype: Any, what: str) -> Any:
        bad = QueryRejected("invalid_value", f"{g.render_operand(lit)[:40]} is not a valid value for {what}.", lit.pos)
        v, k = lit.value, lit.kind
        if k == "null":
            raise QueryRejected("syntax", "Compare with NULL using IS NULL / IS NOT NULL.", lit.pos)
        if isinstance(sqltype, Enum):
            if k != "str" or v not in sqltype.enums:
                raise QueryRejected("invalid_value", f"Not a valid value for {what}. Allowed: {', '.join(sqltype.enums)}.", lit.pos)
            return v
        if isinstance(sqltype, Boolean):
            if k == "bool":
                return v
            if k == "int" and v in (0, 1):
                return bool(v)
            raise bad
        if isinstance(sqltype, Integer):
            if k != "int":
                raise bad
            return v
        if isinstance(sqltype, Numeric):
            if k not in ("int", "dec"):
                raise bad
            return Decimal(v)
        if isinstance(sqltype, (DateTime, Date)):
            if k != "str":
                raise bad
            try:
                d = datetime.fromisoformat(str(v))
            except ValueError:
                raise bad from None
            return d.date() if isinstance(sqltype, Date) and not isinstance(sqltype, DateTime) else d
        if isinstance(sqltype, (String, Text)):
            if k != "str":
                raise bad
            return v
        raise bad

    def _cond(self, c: g.Cond, ctx: str, allow_agg: bool) -> ColumnElement[bool]:
        if isinstance(c, g.BoolOp):
            parts = [self._cond(i, ctx, allow_agg) for i in c.items]
            return and_(*parts) if c.op == "AND" else or_(*parts)
        if isinstance(c, g.Not):
            return not_(self._cond(c.item, ctx, allow_agg))
        if isinstance(c, g.Compare):
            le, lt = self._operand(c.left, ctx, allow_agg)
            re_, rt = self._operand(c.right, ctx, allow_agg)
            if le is None and re_ is None:
                raise QueryRejected("syntax", "A comparison must involve a column.", getattr(c.left, "pos", None))
            if le is None:
                left = bindparam(None, self._coerce(c.left, rt, g.render_operand(c.right)), type_=rt)
                right = re_
            elif re_ is None:
                left = le
                right = bindparam(None, self._coerce(c.right, lt, g.render_operand(c.left)), type_=lt)
            else:
                left, right = le, re_
            return {"=": left == right, "!=": left != right, "<": left < right, "<=": left <= right,
                    ">": left > right, ">=": left >= right}[c.op]  # fmt: skip
        if isinstance(c, (g.InList, g.Between, g.IsNull, g.Like)):
            e, t = self._operand(c.operand, ctx, allow_agg)
            if e is None:
                raise QueryRejected("syntax", "The left side must be a column.", getattr(c.operand, "pos", None))
            what = g.render_operand(c.operand)
            if isinstance(c, g.IsNull):
                return e.is_not(None) if c.negated else e.is_(None)
            if isinstance(c, g.InList):
                vals = [self._coerce(v, t, what) for v in c.values]
                expr = e.in_([bindparam(None, v, type_=t) for v in vals])
                return not_(expr) if c.negated else expr
            if isinstance(c, g.Between):
                expr = e.between(bindparam(None, self._coerce(c.low, t, what), type_=t), bindparam(None, self._coerce(c.high, t, what), type_=t))
                return not_(expr) if c.negated else expr
            if not isinstance(t, (String, Text)):  # Enum columns are text too
                raise QueryRejected("syntax", "LIKE needs a text column.", getattr(c.operand, "pos", None))
            expr = type_coerce(e, String).like(bindparam(None, str(c.pattern.value), type_=String()))
            return not_(expr) if c.negated else expr
        raise QueryRejected("syntax", "Unsupported condition.")


def mask_rows(plan: Plan, rows: list[Any]) -> list[dict[str, Any]]:
    """Apply each output column's policy strategy. Never falls back to the stored value."""
    out = []
    for row in rows:
        m = row._mapping
        rec: dict[str, Any] = {}
        for o in plan.outputs:
            value = m[o.name]
            if o.kind == "column" and o.strategy and o.strategy != MaskingStrategy.NONE.value:
                try:
                    value = apply_strategy(o.strategy, value, reveal_first=o.reveal_first, reveal_last=o.reveal_last)
                except Exception:  # noqa: BLE001 - never return the original value
                    value = REDACTED
            rec[o.name] = _jsonable(value)
        out.append(rec)
    return out


__all__ = ["Output", "Plan", "Planner", "PolicyUnavailable", "QueryRejected", "accessible_tables", "mask_rows"]
