"""Deterministic natural-language → SQL fallback (Task 06). Used when no AI model is configured.

Transparent and deliberately small. It understands, for ONE table and only the columns the analyst may compute on
(policy strategy ``none``):

* "count / number of / how many <table> [by <field> | by month|day|year]"
* "average|avg|mean / total|sum / max|highest / min|lowest <numeric field> [by <field> | by month|day|year]"
* "show / list <field>, <field> ..." (any permitted field, masked values included)
* optional "in the last N days" / "last N days" (needs a date/time column the analyst may filter on)

Anything else returns ``None`` with an explanation; nothing is guessed. The SQL it produces is validated by the
same parser and planner as hand-written SQL before it can run.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Column:
    name: str
    kind: str  # catalog kind: number, code, datetime, text, ...
    computable: bool  # policy strategy none
    selectable: bool  # any allow rule


@dataclass(frozen=True)
class NlResult:
    sql: str | None
    explanation: str


SUPPORTED = (
    "Supported phrasings without an AI model: 'count transactions by status', 'average amount by month', "
    "'total amount by channel in the last 30 days', 'how many loans', 'show id, status, amount'."
)
_AGG = [
    (r"\b(average|avg|mean)\b", "AVG"), (r"\b(total|sum)\b", "SUM"), (r"\b(max|maximum|highest|largest)\b", "MAX"),
    (r"\b(min|minimum|lowest|smallest)\b", "MIN"), (r"\b(count|counts|number of|how many)\b", "COUNT"),
]  # fmt: skip
_BUCKETS = {"month": "MONTH", "monthly": "MONTH", "year": "YEAR", "yearly": "YEAR", "day": "DATE", "daily": "DATE", "date": "DATE"}


def _variants(name: str) -> list[str]:
    spaced = name.replace("_", " ")
    out = {name, spaced}
    if spaced.endswith(" id"):
        out.add(spaced[:-3])
    out |= {v + "s" for v in list(out)} | {v + "es" for v in list(out)}
    return sorted(out, key=len, reverse=True)


def _find(text: str, columns: list[Column], *, start: int = 0) -> list[tuple[int, Column]]:
    hits = []
    for c in columns:
        for v in _variants(c.name):
            m = re.search(rf"\b{re.escape(v)}\b", text[start:])
            if m:
                hits.append((start + m.start(), c))
                break
    return sorted(hits, key=lambda h: h[0])


def generate(request: str, table: str, columns: list[Column], now: datetime) -> NlResult:
    text = " ".join(request.lower().replace(",", " , ").split())
    if not text:
        return NlResult(None, "Describe what you want to analyse. " + SUPPORTED)
    computable = [c for c in columns if c.computable]
    dates = [c for c in computable if c.kind == "datetime"]
    numeric = [c for c in computable if c.kind == "number" and c.name != "id" and not c.name.endswith("_id")]

    where = ""
    m = re.search(r"\b(?:in the )?(?:last|past) (\d{1,4}) days?\b", text)
    if m:
        if not dates:
            return NlResult(None, "A date filter needs a date/time column you may filter on unmasked; this table has none for your role.")
        since = (now - timedelta(days=int(m.group(1)))).strftime("%Y-%m-%d")
        where = f" WHERE {dates[0].name} >= '{since}'"
        text = text[: m.start()] + text[m.end():]

    agg = next((fn for pat, fn in _AGG if re.search(pat, text)), None)
    by = re.search(r"\b(?:by|per|for each|grouped by) ", text)
    if agg is None:
        if re.match(r"^(show|list|display|select|get)\b", text):
            fields = [c for _, c in _find(text, [c for c in columns if c.selectable])]
            if not fields:
                return NlResult(None, "Name the fields to show (only fields your policy allows). " + SUPPORTED)
            return NlResult(f"SELECT {', '.join(c.name for c in fields)} FROM {table}{where} LIMIT 100",
                            f"Lists {', '.join(c.name for c in fields)} from {table} (deterministic fallback, no AI model).")  # fmt: skip
        return NlResult(None, "The request was not understood without an AI model. " + SUPPORTED)

    measure = None
    if agg != "COUNT":
        head = text[: by.start()] if by else text
        found = [c for _, c in _find(head, numeric)]
        if not found:
            return NlResult(None, f"{agg} needs a numeric field you may aggregate unmasked (allowed here: "
                                  f"{', '.join(c.name for c in numeric) or 'none'}). " + SUPPORTED)  # fmt: skip
        measure = found[0]

    group = None
    if by:
        tail = text[by.end():]
        word = tail.split(" ")[0] if tail else ""
        if word in _BUCKETS:
            if not dates:
                return NlResult(None, "Grouping by month/day/year needs a date/time column you may use unmasked; none is available here.")
            group = f"{_BUCKETS[word]}({dates[0].name})"
            label = word if word in ("month", "year", "day") else _BUCKETS[word].lower()
            group_sel = f"{group} AS {label}"
        else:
            found = [c for _, c in _find(tail, computable)]
            if not found:
                return NlResult(None, "The grouping field is not one you may group by (it must be visible unmasked). " + SUPPORTED)
            group = found[0].name
            group_sel = group
    value = "COUNT(*) AS count" if agg == "COUNT" else f"{agg}({measure.name}) AS {agg.lower()}_{measure.name}"  # type: ignore[union-attr]
    if group:
        order = "count DESC" if agg == "COUNT" and not group.startswith(("MONTH", "YEAR", "DATE")) else group_sel.split(" AS ")[-1]
        sql = f"SELECT {group_sel}, {value} FROM {table}{where} GROUP BY {group} ORDER BY {order}"
        what = f"{value.split(' AS ')[0]} by {group}"
    else:
        sql = f"SELECT {value} FROM {table}{where}"
        what = value.split(" AS ")[0]
    return NlResult(sql, f"Computes {what} on {table}{' for the requested period' if where else ''} (deterministic fallback, no AI model).")
