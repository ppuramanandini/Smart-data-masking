"""Deterministic detection of likely personal data in text and records (Task 03).

This is a pattern-and-validator BASELINE, not named-entity recognition. It finds identifiers with a
recognisable shape (email addresses, phone numbers, card numbers, Aadhaar- and PAN-format numbers,
account-like digit runs, customer references). It does NOT find personal names, addresses, dates of
birth or anything else without a fixed shape, and it does not cover every national format. Treat a
clean result as "nothing recognisable found", never as "contains no personal data".

Findings
--------
A ``Finding`` describes a span (``start``/``end`` offsets into the text that was passed in), its
category, how it was matched and the placeholder used when sanitising. It deliberately has NO field
holding the matched value: a caller that needs the value already holds the text in trusted memory.

* ``match_type=validated``: shape plus a structural check passed (Luhn for cards, Verhoeff for Aadhaar,
  holder-type letter for PAN). Well-formed, not proof that the identifier is real or whose it is.
* ``match_type=pattern``: shape only. Ambiguous digit runs (a bare 10-digit number may be a phone or an
  account number) get ``requires_review=True``; the category is a best guess.

Determinism
-----------
Candidates from every pattern are resolved in a fixed order (longer span first, then validated before
pattern, then category order, then position) and overlapping candidates are dropped, so sanitising the
same text always gives the same output and replacements never overlap.

Unicode and malformed input
---------------------------
Detection runs on a *folded view* of the text that maps each character to exactly one character
(other-script digits -> ASCII digits, fullwidth forms -> ASCII, Unicode dashes/spaces and invisible
format characters -> separators), so offsets in the view are offsets in the original. Lone surrogates
and control characters cannot match anything. ``sanitize`` additionally NFC-normalises its input and
replaces control and bidirectional-override characters with U+FFFD in the output.

NER extension point
-------------------
Anything implementing ``Detector`` (``detect(text) -> list[Finding]``) can be combined with the baseline
via ``CompositeDetector``; overlaps across detectors are resolved by ``resolve_overlaps``. No NER model is
bundled and no text is sent to an external service.
"""

from __future__ import annotations

import enum
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.checksums import luhn_valid, verhoeff_valid
from app.privacy.catalog import FieldKind, field_spec
from app.privacy.errors import MaskingError

MAX_TEXT_LENGTH = 65_535  # MySQL TEXT; longer input is refused (the engine then redacts the field)


class Category(enum.StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    CARD_NUMBER = "card_number"
    AADHAAR = "aadhaar"
    PAN = "pan"
    ACCOUNT_NUMBER = "account_number"
    CUSTOMER_REF = "customer_ref"


class MatchType(enum.StrEnum):
    VALIDATED = "validated"
    PATTERN = "pattern"
    SCHEMA = "schema"  # structured data: the column is classified as personal data


class Confidence(enum.StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


PLACEHOLDERS: dict[Category, str] = {
    Category.EMAIL: "[EMAIL]",
    Category.PHONE: "[PHONE]",
    Category.CARD_NUMBER: "[CARD]",
    Category.AADHAAR: "[AADHAAR]",
    Category.PAN: "[PAN]",
    Category.ACCOUNT_NUMBER: "[ACCOUNT]",
    Category.CUSTOMER_REF: "[CUSTOMER_REF]",
}
_CATEGORY_ORDER = {c: i for i, c in enumerate(Category)}


@dataclass(frozen=True)
class Finding:
    category: Category
    start: int
    end: int
    match_type: MatchType
    confidence: Confidence
    requires_review: bool

    @property
    def replacement(self) -> str:
        return PLACEHOLDERS[self.category]


class Detector(Protocol):
    def detect(self, text: str) -> list[Finding]: ...


# ---------------------------------------------------------------------------------------- folding

_DASHES = frozenset("‐‑‒–—―−﹣－")
_SPACES = frozenset("   　")


def _fold_char(ch: str) -> str:
    """Map one character to one character (keeps offsets valid)."""
    if ch.isascii():
        return ch
    cp = ord(ch)
    if 0xD800 <= cp <= 0xDFFF:
        return "�"  # lone surrogate
    if ch in _DASHES:
        return "-"
    if ch in _SPACES or unicodedata.category(ch) == "Zs":
        return " "
    digit = unicodedata.decimal(ch, None)
    if digit is not None:
        return str(digit)
    if 0xFF01 <= cp <= 0xFF5E:  # fullwidth ASCII
        return chr(cp - 0xFEE0)
    if unicodedata.category(ch) == "Cf":  # zero-width and other invisible characters used to split numbers
        return "-"
    return ch


def fold(text: str) -> str:
    return "".join(_fold_char(ch) for ch in text)


# ---------------------------------------------------------------------------------------- patterns

_EMAIL = re.compile(
    r"(?<![A-Za-z0-9._%+\-])"
    r"[A-Za-z0-9][A-Za-z0-9._%+\-]{0,63}"
    r"@(?:[A-Za-z0-9](?:[A-Za-z0-9\-]{0,61}[A-Za-z0-9])?\.){1,8}[A-Za-z]{2,24}"
    r"(?![A-Za-z0-9\-])"
)
# Digit runs: optional +country code, optional (area) group, then digit groups joined by ONE space or
# hyphen. Classification happens afterwards on the digits and the grouping.
_DIGITS = re.compile(
    r"(?<![A-Za-z0-9+])"
    r"(?:\+[0-9]{1,3}[ \-]?)?(?:\([0-9]{1,5}\)[ \-]?)?[0-9]+(?:[ \-][0-9]+){0,7}"
    r"(?![A-Za-z0-9])"
)
_PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[0-9]{4}[A-Za-z](?![A-Za-z0-9])")
_PAN_HOLDER_TYPES = frozenset("ABCFGHJLPT")
_CUSTOMER_REF = re.compile(r"(?<![A-Za-z0-9\-])CUS-[0-9]{4,8}(?:-[A-Z])?(?![A-Za-z0-9])")
_DATE_PREFIX = re.compile(r"^(?:(?:19|20)[0-9]{2}[\-][01][0-9][\-][0-3][0-9]|[0-3][0-9][\-][01][0-9][\-](?:19|20)[0-9]{2})")


def _classify_digits(raw: str) -> tuple[Category, MatchType, Confidence, bool] | None:
    if _DATE_PREFIX.match(raw):
        return None  # 2026-10-29 05 ... is a timestamp, not an identifier
    digits = "".join(ch for ch in raw if ch.isdigit())
    groups = [len(g) for g in re.split(r"[^0-9]+", raw.lstrip("+")) if g]
    n = len(digits)
    if raw.startswith("+"):
        if 8 <= n <= 15:  # E.164
            return Category.PHONE, MatchType.PATTERN, Confidence.MEDIUM, False
        return None
    if 13 <= n <= 19 and luhn_valid(digits):
        return Category.CARD_NUMBER, MatchType.VALIDATED, Confidence.HIGH, False
    if n == 12 and digits[0] in "23456789" and groups in ([12], [4, 4, 4]):
        if verhoeff_valid(digits):
            return Category.AADHAAR, MatchType.VALIDATED, Confidence.HIGH, False
        return Category.AADHAAR, MatchType.PATTERN, Confidence.LOW, True
    if (n == 10 and digits[0] in "6789") or (n == 11 and digits[0] == "0" and digits[1] in "6789") or (
        n == 12 and digits.startswith("91") and digits[2] in "6789"
    ):
        return Category.PHONE, MatchType.PATTERN, Confidence.MEDIUM, True
    if 9 <= n <= 19:
        return Category.ACCOUNT_NUMBER, MatchType.PATTERN, Confidence.LOW, True
    return None


class PatternDetector:
    """The deterministic baseline detector (see the module docstring for what it can and cannot find)."""

    def detect(self, text: str) -> list[Finding]:
        if not isinstance(text, str):
            raise MaskingError("detection needs text")
        if len(text) > MAX_TEXT_LENGTH:
            raise MaskingError("text is too long to scan")
        view = fold(text)
        found: list[Finding] = []
        for m in _EMAIL.finditer(view):
            found.append(Finding(Category.EMAIL, m.start(), m.end(), MatchType.PATTERN, Confidence.HIGH, False))
        for m in _CUSTOMER_REF.finditer(view):
            found.append(Finding(Category.CUSTOMER_REF, m.start(), m.end(), MatchType.PATTERN, Confidence.HIGH, False))
        for m in _PAN.finditer(view):
            if m.group().upper()[3] in _PAN_HOLDER_TYPES:
                found.append(Finding(Category.PAN, m.start(), m.end(), MatchType.VALIDATED, Confidence.MEDIUM, False))
            else:
                found.append(Finding(Category.PAN, m.start(), m.end(), MatchType.PATTERN, Confidence.LOW, True))
        for m in _DIGITS.finditer(view):
            if (c := _classify_digits(m.group())) is not None:
                found.append(Finding(c[0], m.start(), m.end(), c[1], c[2], c[3]))
        return resolve_overlaps(found)


class CompositeDetector:
    """Runs several detectors (e.g. the baseline plus a future NER detector) and resolves overlaps."""

    def __init__(self, detectors: Sequence[Detector]) -> None:
        self._detectors = tuple(detectors)

    def detect(self, text: str) -> list[Finding]:
        return resolve_overlaps(f for d in self._detectors for f in d.detect(text))


def resolve_overlaps(findings: Iterable[Finding]) -> list[Finding]:
    """Keep a deterministic, non-overlapping subset, ordered by position."""
    rank = {MatchType.VALIDATED: 0, MatchType.SCHEMA: 0, MatchType.PATTERN: 1}
    ordered = sorted(
        {f for f in findings if 0 <= f.start < f.end},
        key=lambda f: (-(f.end - f.start), rank[f.match_type], _CATEGORY_ORDER[f.category], f.start),
    )
    kept: list[Finding] = []
    for f in ordered:
        if all(f.end <= k.start or f.start >= k.end for k in kept):
            kept.append(f)
    return sorted(kept, key=lambda f: f.start)


DEFAULT_DETECTOR: Detector = PatternDetector()


# ---------------------------------------------------------------------------------------- sanitising

_BIDI_CONTROLS = frozenset("‪‫‬‭‮⁦⁧⁨⁩")


def _safe_char(ch: str) -> str:
    if ch in "\t\n\r":
        return ch
    if ch in _BIDI_CONTROLS or unicodedata.category(ch) in ("Cc", "Cs"):
        return "�"
    return ch


def sanitize(text: str, detector: Detector = DEFAULT_DETECTOR) -> str:
    """Return a copy of ``text`` with every detected span replaced by its category placeholder.

    The input is not modified (strings are immutable; stored records are never written). Raises
    ``MaskingError`` for non-text or over-long input, which the privacy engine turns into ``[REDACTED]``.
    """
    if not isinstance(text, str):
        raise MaskingError("sanitize needs text")
    if len(text) > MAX_TEXT_LENGTH:
        raise MaskingError("text is too long to sanitize")
    normalized = "".join(_safe_char(ch) for ch in unicodedata.normalize("NFC", text))
    findings = detector.detect(normalized)
    out, pos = [], 0
    for f in findings:  # sorted and non-overlapping (resolve_overlaps)
        out.append(normalized[pos : f.start])
        out.append(f.replacement)
        pos = f.end
    out.append(normalized[pos:])
    return "".join(out)


# ---------------------------------------------------------------------------------------- records

_KIND_CATEGORY: dict[FieldKind, str] = {
    FieldKind.NAME: "name",
    FieldKind.EMAIL: Category.EMAIL.value,
    FieldKind.PHONE: Category.PHONE.value,
    FieldKind.ACCOUNT: Category.ACCOUNT_NUMBER.value,
}
_TEXT_KINDS = frozenset({FieldKind.TEXT, FieldKind.FREE_TEXT})


@dataclass(frozen=True)
class FieldFinding:
    field: str
    category: str  # a Category value, "name", or "personal_data" for other classified columns
    match_type: MatchType
    sensitivity: str | None  # the column's classification, if any
    count: int = 1  # number of spans (content findings only)
    requires_review: bool = False  # Task 04: at least one span was an ambiguous pattern match


def scan_record(
    resource: str, record: Mapping[str, Any], detector: Detector = DEFAULT_DETECTOR
) -> list[FieldFinding]:
    """Report which fields of a record hold (likely) personal data. Never returns the values.

    * A column classified as personal data in the schema is reported from its classification
      (``match_type=schema``) whatever its content: a regex miss must not declassify it.
    * Text columns are also scanned for embedded identifiers (``match_type`` from the detector).
    * Fields not in the privacy catalog are ignored (unknown to the engine, and never returned by it).
    """
    out: list[FieldFinding] = []
    for name, value in record.items():
        spec = field_spec(resource, name)
        if spec is None:
            continue
        if spec.sensitivity is not None:
            out.append(FieldFinding(name, _KIND_CATEGORY.get(spec.kind, "personal_data"), MatchType.SCHEMA, spec.sensitivity.value))
        if spec.kind in _TEXT_KINDS and isinstance(value, str) and value:
            try:
                findings = detector.detect(value)
            except MaskingError:
                out.append(FieldFinding(name, "unscannable", MatchType.PATTERN, getattr(spec.sensitivity, "value", None)))
                continue
            counts: dict[tuple[Category, MatchType], int] = {}
            review: set[tuple[Category, MatchType]] = set()
            for f in findings:
                counts[(f.category, f.match_type)] = counts.get((f.category, f.match_type), 0) + 1
                if f.requires_review:
                    review.add((f.category, f.match_type))
            for (cat, mt), n in sorted(counts.items(), key=lambda kv: (_CATEGORY_ORDER[kv[0][0]], kv[0][1].value)):
                out.append(FieldFinding(name, cat.value, mt, getattr(spec.sensitivity, "value", None), n, (cat, mt) in review))
    return out
