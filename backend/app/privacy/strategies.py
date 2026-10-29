"""Deterministic masking strategies.

Pure functions: the same (strategy, value, reveal counts) always gives the same output. This is
presentation only. It decides nothing about *whether* a caller may see a field (that is
``app.privacy.engine``), and a masked value is not proof that the caller was authorised to fetch the
record. Masking is not encryption, not tokenisation and not anonymisation: partial masks deliberately
keep a few characters visible.

Behaviour for awkward input (applies to every strategy unless noted):

==========================  ===========================================================================
input                       result
==========================  ===========================================================================
``None``                    FULL and REDACT still return their marker (presence is not revealed);
                            NONE and the partial strategies return ``None``
empty / whitespace-only     partial strategies return ``FULL_MASK`` (nothing safe to show)
malformed (bad email,       ``FULL_MASK``. Never the original value
too few phone digits,
control characters, ...)
too short for the reveal    ``FULL_MASK`` (at most half of a PARTIAL value may be revealed)
counts
unsupported Python type     ``MaskingError`` (the engine turns this into ``REDACTED``)
(bytes, list, dict, ...)
Unicode                     NFC-normalised first; lengths count code points
==========================  ===========================================================================

Masks have a fixed length, so the output does not reveal how long the hidden part was.

SANITIZE (Task 03, text fields only) is different: it returns the text with every span the deterministic
detector recognises (``app.privacy.detection``) replaced by a category placeholder such as ``[EMAIL]``.
Anything the detector does not recognise (personal names, addresses, ...) stays visible, so policies
should only use it where that residual risk is acceptable.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.models.enums import MaskingStrategy
from app.models.privacy import MAX_REVEAL
from app.privacy.detection import sanitize
from app.privacy.errors import MaskingError

MASK = "••••"
FULL_MASK = "••••••"
REDACTED = "[REDACTED]"

# Types that may be returned unchanged under NONE. bool is a subclass of int and is allowed on purpose.
PASSTHROUGH_TYPES = (str, int, float, Decimal, date)

ASCII_DIGITS = frozenset("0123456789")
PHONE_PUNCTUATION = frozenset(" +-().")
MIN_PHONE_DIGITS, MAX_PHONE_DIGITS = 7, 15  # E.164 allows at most 15 digits
MIN_ACCOUNT_CHARS, MAX_ACCOUNT_CHARS = 8, 34  # 34 = longest IBAN


@dataclass(frozen=True)
class RevealRule:
    """Allowed reveal counts for a strategy. ``None`` as a maximum means the count must not be set."""

    max_first: int | None
    max_last: int | None
    min_total: int = 0
    max_total: int = MAX_REVEAL


_NO_REVEAL = RevealRule(None, None)
REVEAL_RULES: dict[MaskingStrategy, RevealRule] = {
    MaskingStrategy.NONE: _NO_REVEAL,
    MaskingStrategy.FULL: _NO_REVEAL,
    MaskingStrategy.REDACT: _NO_REVEAL,
    MaskingStrategy.SANITIZE: _NO_REVEAL,
    MaskingStrategy.PARTIAL: RevealRule(MAX_REVEAL, MAX_REVEAL, min_total=1),
    MaskingStrategy.EMAIL: RevealRule(1, None),  # first character of the local part, at most
    MaskingStrategy.PHONE: RevealRule(None, 4),
    MaskingStrategy.ACCOUNT: RevealRule(None, 4),
    MaskingStrategy.NAME: RevealRule(2, None, min_total=1),  # leading characters per word; required
}


def reveal_problem(strategy: MaskingStrategy, first: Any, last: Any) -> str | None:
    """Return a safe description of what is wrong with the reveal counts, or None if they are valid."""
    rule = REVEAL_RULES[strategy]
    for name, value, maximum in (("reveal_first", first, rule.max_first), ("reveal_last", last, rule.max_last)):
        if value is None:
            continue
        if maximum is None:
            return f"{name} is not allowed for strategy {strategy.value}"
        if type(value) is not int or not 0 <= value <= maximum:
            return f"{name} must be an integer from 0 to {maximum} for strategy {strategy.value}"
    total = (first or 0) + (last or 0)
    if not rule.min_total <= total <= rule.max_total:
        return f"reveal counts must total {rule.min_total} to {rule.max_total} for strategy {strategy.value}"
    return None


def apply_strategy(
    strategy: MaskingStrategy | str, value: Any, *, reveal_first: int | None = None, reveal_last: int | None = None
) -> Any:
    """Mask ``value``. Raises ``MaskingError`` (with a message that never contains the value)."""
    try:
        strategy = MaskingStrategy(strategy)
    except ValueError:
        raise MaskingError("unsupported masking strategy") from None
    if problem := reveal_problem(strategy, reveal_first, reveal_last):
        raise MaskingError(problem)

    if strategy is MaskingStrategy.REDACT:
        return REDACTED
    if strategy is MaskingStrategy.FULL:
        return FULL_MASK
    if value is None:
        return None
    if strategy is MaskingStrategy.SANITIZE:
        if not isinstance(value, str):
            raise MaskingError(f"unsupported value type {type(value).__name__} for strategy sanitize")
        return sanitize(value)
    if strategy is MaskingStrategy.NONE:
        if not isinstance(value, PASSTHROUGH_TYPES) or (isinstance(value, float) and not math.isfinite(value)):
            raise MaskingError(f"unsupported value type {type(value).__name__} for strategy none")
        return value

    if not isinstance(value, str):  # includes str subclasses such as StrEnum members
        raise MaskingError(f"unsupported value type {type(value).__name__} for strategy {strategy.value}")
    text = _clean(value)
    if text is None:
        return FULL_MASK
    if strategy is MaskingStrategy.PARTIAL:
        return _partial(text, reveal_first or 0, reveal_last or 0)
    if strategy is MaskingStrategy.EMAIL:
        return _email(text, reveal_first or 0)
    if strategy is MaskingStrategy.PHONE:
        return _phone(text, reveal_last or 0)
    if strategy is MaskingStrategy.ACCOUNT:
        return _account(text, reveal_last or 0)
    if strategy is MaskingStrategy.NAME:
        return _name(text, reveal_first or 0)
    raise MaskingError("unsupported masking strategy")  # unreachable while every member is handled above


def _clean(value: str) -> str | None:
    """NFC-normalise and trim. None when empty or when it contains control/format characters."""
    text = unicodedata.normalize("NFC", str(value)).strip()
    if not text:
        return None
    if any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn") for ch in text if ch != " "):
        return None
    return text


def _partial(text: str, first: int, last: int) -> str:
    if 2 * (first + last) > len(text):  # never reveal more than half of the value
        return FULL_MASK
    return text[:first] + MASK + (text[-last:] if last else "")


def _email(text: str, first: int) -> str:
    if text.count("@") != 1:
        return FULL_MASK
    local, domain = text.split("@")
    labels = domain.split(".")
    if (
        not local
        or any(ch.isspace() for ch in text)
        or len(labels) < 2
        or not all(label and all(ch.isalnum() or ch == "-" for ch in label) for label in labels)
    ):
        return FULL_MASK
    shown = local[:first] if first and len(local) >= 3 else ""
    return f"{shown}{MASK}@{domain.lower()}"


def _phone(text: str, last: int) -> str:
    if not all(ch in ASCII_DIGITS or ch in PHONE_PUNCTUATION for ch in text):
        return FULL_MASK
    digits = "".join(ch for ch in text if ch in ASCII_DIGITS)
    if not MIN_PHONE_DIGITS <= len(digits) <= MAX_PHONE_DIGITS:
        return FULL_MASK
    return FULL_MASK + (digits[-last:] if last else "")


def _account(text: str, last: int) -> str:
    compact = text.replace(" ", "").replace("-", "")
    if not (compact.isascii() and compact.isalnum() and MIN_ACCOUNT_CHARS <= len(compact) <= MAX_ACCOUNT_CHARS):
        return FULL_MASK
    return MASK + (compact[-last:].upper() if last else "")


def _name(text: str, first: int) -> str:
    words = text.split()
    return " ".join(word[:first] + MASK if len(word) > first else MASK for word in words)
