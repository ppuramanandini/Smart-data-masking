"""Masking strategies (Task 02): pure, deterministic, never a plaintext fallback. No database."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from app.models.enums import CustomerSegment, MaskingStrategy as S
from app.privacy.errors import MaskingError
from app.privacy.strategies import FULL_MASK, MASK, REDACTED, REVEAL_RULES, apply_strategy, reveal_problem


def m(strategy, value, first=None, last=None):  # noqa: ANN001, ANN201
    return apply_strategy(strategy, value, reveal_first=first, reveal_last=last)


# ------------------------------------------------------------------ each strategy, valid input


@pytest.mark.parametrize(
    ("strategy", "value", "first", "last", "expected"),
    [
        (S.NONE, "Ravi Kumar", None, None, "Ravi Kumar"),
        (S.NONE, Decimal("1234.50"), None, None, Decimal("1234.50")),
        (S.NONE, 742, None, None, 742),
        (S.FULL, "Ravi Kumar", None, None, FULL_MASK),
        (S.FULL, Decimal("99.00"), None, None, FULL_MASK),
        (S.REDACT, "9876543210", None, None, REDACTED),
        (S.PARTIAL, "CUS-1001", 2, 2, "CU" + MASK + "01"),
        (S.PARTIAL, "CUS-1001", 0, 3, MASK + "001"),
        (S.PARTIAL, "CUS-1001", 1, None, "C" + MASK),
        (S.EMAIL, "ravi.kumar@example.com", None, None, MASK + "@example.com"),
        (S.EMAIL, "ravi.kumar@Example.COM", 1, None, "r" + MASK + "@example.com"),
        (S.PHONE, "+91 98765 43210", None, 4, FULL_MASK + "3210"),
        (S.PHONE, "(022) 2345-6789", None, 2, FULL_MASK + "89"),
        (S.PHONE, "9876543210", None, 0, FULL_MASK),
        (S.ACCOUNT, "123456789012", None, 4, MASK + "9012"),
        (S.ACCOUNT, "4111 1111 1111 1234", None, 4, MASK + "1234"),
        (S.ACCOUNT, "abcde1234f", None, 1, MASK + "F"),
        (S.NAME, "Ravi Kumar", 1, None, "R" + MASK + " K" + MASK),
        (S.NAME, "Ravi  Kumar  Sharma", 2, None, "Ra" + MASK + " Ku" + MASK + " Sh" + MASK),
    ],
)
def test_strategy_output(strategy, value, first, last, expected):
    assert m(strategy, value, first, last) == expected


def test_strategies_accept_string_names():
    assert m("partial", "CUS-1001", 2, 2) == m(S.PARTIAL, "CUS-1001", 2, 2)


def test_every_strategy_has_reveal_limits():
    assert set(REVEAL_RULES) == set(S)


def test_outputs_are_deterministic():
    cases = [(S.EMAIL, "a.person@example.com", 1, None), (S.PHONE, "+91 90000 12345", None, 4),
             (S.ACCOUNT, "000123456789", None, 4), (S.NAME, "Ana María", 1, None), (S.PARTIAL, "TKT-2207", 1, 1)]  # fmt: skip
    for c in cases:
        assert len({m(*c) for _ in range(50)}) == 1


def test_mask_length_does_not_depend_on_hidden_length():
    assert len(m(S.ACCOUNT, "12345678", None, 4)) == len(m(S.ACCOUNT, "1234567890123456789012", None, 4))
    assert len(m(S.EMAIL, "ab@example.com")) == len(m(S.EMAIL, "a-very-long-local-part@example.com"))
    assert m(S.FULL, "x") == m(S.FULL, "x" * 500)


# ------------------------------------------------------------------ null, empty, whitespace, short


@pytest.mark.parametrize("strategy", [S.NONE, S.PARTIAL, S.EMAIL, S.PHONE, S.ACCOUNT, S.NAME])
def test_none_stays_none(strategy):
    first, last = {S.PARTIAL: (1, 1), S.NAME: (1, None), S.PHONE: (None, 4), S.ACCOUNT: (None, 4)}.get(strategy, (None, None))
    assert m(strategy, None, first, last) is None


def test_full_and_redact_hide_presence_of_null():
    assert m(S.FULL, None) == FULL_MASK
    assert m(S.REDACT, None) == REDACTED


@pytest.mark.parametrize("value", ["", " ", "\t\n  ", "　"])
@pytest.mark.parametrize(
    ("strategy", "first", "last"),
    [(S.PARTIAL, 1, 1), (S.EMAIL, 1, None), (S.PHONE, None, 4), (S.ACCOUNT, None, 4), (S.NAME, 1, None)],
)
def test_empty_or_whitespace_gives_full_mask(strategy, first, last, value):
    assert m(strategy, value, first, last) == FULL_MASK


@pytest.mark.parametrize(
    ("value", "first", "last"),
    [("AB", 1, 1), ("ABC", 1, 1), ("ABCDEFG", 2, 2), ("X", 1, None)],
)
def test_partial_never_reveals_more_than_half(value, first, last):
    assert m(S.PARTIAL, value, first, last) == FULL_MASK


def test_partial_at_exactly_half_is_allowed():
    assert m(S.PARTIAL, "ABCD", 1, 1) == "A" + MASK + "D"


def test_name_hides_short_words_completely():
    assert m(S.NAME, "Li Wei", 2, None) == MASK + " We" + MASK
    assert m(S.NAME, "A", 1, None) == MASK


def test_email_short_local_part_reveals_nothing():
    assert m(S.EMAIL, "ab@example.com", 1, None) == MASK + "@example.com"


# ------------------------------------------------------------------ malformed values never fall back to plaintext


@pytest.mark.parametrize(
    "value",
    ["not-an-email", "two@@example.com", "a@b@example.com", "@example.com", "ravi@", "ravi@localhost",
     "ravi@exa mple.com", "ravi kumar@example.com", "ravi@example..com", "ravi@exa_mple.com"],
)  # fmt: skip
def test_malformed_email(value):
    out = m(S.EMAIL, value, 1, None)
    assert out == FULL_MASK and value not in out


@pytest.mark.parametrize("value", ["12345", "1234567890123456", "98765abc10", "+91 98765 43210 ext 5", "٩٨٧٦٥٤٣٢١٠"])
def test_malformed_phone(value):
    assert m(S.PHONE, value, None, 4) == FULL_MASK


@pytest.mark.parametrize("value", ["1234567", "1234/5678/9012", "ACC#12345678", "１２３４５６７８９０", "x" * 35])
def test_malformed_account(value):
    assert m(S.ACCOUNT, value, None, 4) == FULL_MASK


@pytest.mark.parametrize("value", ["Ravi\x00Kumar", "Ravi​Kumar", "CUS\x1b[31m-1001", "Ravi\nKumar\x07"])
def test_control_and_format_characters_give_full_mask(value):
    assert m(S.NAME, value, 1, None) == FULL_MASK
    assert m(S.PARTIAL, value, 1, 1) == FULL_MASK


# ------------------------------------------------------------------ Unicode and special characters


def test_unicode_names_mask_by_code_point_after_nfc():
    assert m(S.NAME, "José Ñúñez", 1, None) == "J" + MASK + " Ñ" + MASK
    decomposed = "José"  # 'e' + combining acute accent
    # NFC makes it 4 code points, so the accent stays attached to its letter instead of being split off.
    assert m(S.PARTIAL, decomposed, None, 1) == MASK + "é"
    assert m(S.PARTIAL, decomposed, 1, 1) == "J" + MASK + "é"
    assert m(S.NAME, "राहुल शर्मा", 1, None) == "र" + MASK + " श" + MASK
    assert m(S.NAME, "王小明", 1, None) == "王" + MASK


def test_unicode_email_domain_and_special_local_part():
    assert m(S.EMAIL, "o'brien+tag@例え.jp", 1, None) == "o" + MASK + "@例え.jp"
    assert m(S.EMAIL, "user@münchen.de") == MASK + "@münchen.de"


def test_emoji_partial():
    assert m(S.PARTIAL, "🙂abcdef🙂", 1, 1) == "🙂" + MASK + "🙂"


def test_str_enum_values_are_masked_as_text():
    assert m(S.PARTIAL, CustomerSegment.PREMIUM, 1, None) == "p" + MASK
    assert m(S.NONE, CustomerSegment.SME) == "sme"


# ------------------------------------------------------------------ unexpected types


@pytest.mark.parametrize("value", [b"9876543210", ["9876543210"], {"v": "x"}, object(), 9876543210, Decimal("10")])
@pytest.mark.parametrize(
    ("strategy", "first", "last"),
    [(S.PARTIAL, 1, 1), (S.EMAIL, None, None), (S.PHONE, None, 4), (S.ACCOUNT, None, 4), (S.NAME, 1, None)],
)
def test_partial_strategies_reject_non_text(strategy, first, last, value):
    with pytest.raises(MaskingError) as exc:
        m(strategy, value, first, last)
    assert "9876543210" not in str(exc.value)


@pytest.mark.parametrize("value", [b"raw", ["a"], {"a": 1}, object(), float("nan"), float("inf")])
def test_none_rejects_unexpected_types(value):
    with pytest.raises(MaskingError):
        m(S.NONE, value)


@pytest.mark.parametrize("value", [True, 0, 1.5, date(2026, 1, 2), datetime(2026, 1, 2, 3, 4, 5), Decimal("0.00")])
def test_none_passes_supported_scalars(value):
    assert m(S.NONE, value) == value


@pytest.mark.parametrize("value", [b"raw", ["a"], object(), float("nan")])
def test_full_and_redact_handle_any_type(value):
    assert m(S.FULL, value) == FULL_MASK
    assert m(S.REDACT, value) == REDACTED


# ------------------------------------------------------------------ strategies and reveal counts


@pytest.mark.parametrize("strategy", ["", "NONE", "hash", "token", "fpe", None, 3])
def test_unsupported_strategy(strategy):
    with pytest.raises(MaskingError, match="unsupported masking strategy"):
        m(strategy, "secret-value")


@pytest.mark.parametrize(
    ("strategy", "first", "last"),
    [
        (S.NONE, 1, None), (S.FULL, None, 1), (S.REDACT, 0, None),       # no reveal for opaque strategies
        (S.PARTIAL, None, None), (S.PARTIAL, 0, 0), (S.PARTIAL, 3, 2),   # 1..4 characters in total
        (S.PARTIAL, 5, None), (S.PARTIAL, -1, 2),
        (S.EMAIL, 2, None), (S.EMAIL, None, 1),
        (S.PHONE, 1, 4), (S.PHONE, None, 5), (S.PHONE, None, 10),
        (S.ACCOUNT, None, 5), (S.ACCOUNT, 2, None),
        (S.NAME, None, None), (S.NAME, 3, None), (S.NAME, 1, 1),
        (S.PARTIAL, True, None), (S.PHONE, None, "4"), (S.ACCOUNT, None, 4.0),
    ],
)  # fmt: skip
def test_prohibited_reveal_counts(strategy, first, last):
    assert reveal_problem(strategy, first, last) is not None
    with pytest.raises(MaskingError):
        m(strategy, "SECRET-1234567890", first, last)


@pytest.mark.parametrize(
    ("strategy", "first", "last"),
    [(S.PARTIAL, 4, None), (S.PARTIAL, 2, 2), (S.PARTIAL, None, 1), (S.EMAIL, 0, None), (S.EMAIL, 1, None),
     (S.PHONE, None, 0), (S.PHONE, None, 4), (S.ACCOUNT, None, 4), (S.NAME, 1, None), (S.NAME, 2, None)],
)  # fmt: skip
def test_permitted_reveal_counts(strategy, first, last):
    assert reveal_problem(strategy, first, last) is None


def test_reveal_problem_messages_contain_no_values():
    assert reveal_problem(S.PHONE, None, 9) == "reveal_last must be an integer from 0 to 4 for strategy phone"
