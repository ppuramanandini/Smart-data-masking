"""Sensitive-data detection and free-text sanitisation (Task 03). No database.

All identifiers below are synthetic. Card numbers use test prefixes; the Aadhaar-format numbers are
built here to pass or fail the Verhoeff check on purpose.
"""

from __future__ import annotations

import logging
import time

import pytest

from app.core.checksums import luhn_complete, verhoeff_check_digit, verhoeff_valid
from app.models.enums import MaskingStrategy as S
from app.privacy.detection import (
    MAX_TEXT_LENGTH,
    Category,
    CompositeDetector,
    Confidence,
    Finding,
    MatchType,
    PatternDetector,
    fold,
    resolve_overlaps,
    sanitize,
    scan_record,
)
from app.privacy.errors import MaskingError
from app.privacy.strategies import apply_strategy

D = PatternDetector()
CARD = luhn_complete("400000123456789")  # 16 digits, Luhn-valid
AADHAAR_BODY = "23456789012"
AADHAAR_VALID = AADHAAR_BODY + str(verhoeff_check_digit(AADHAAR_BODY))
AADHAAR_INVALID = AADHAAR_BODY + str((verhoeff_check_digit(AADHAAR_BODY) + 1) % 10)


def cats(text: str) -> list[Category]:
    return [f.category for f in D.detect(text)]


def spans(text: str) -> list[str]:
    return [text[f.start : f.end] for f in D.detect(text)]


# ---------------------------------------------------------------------------------------- categories


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mail ravi.kumar@example.test now", "ravi.kumar@example.test"),
        ("x a_b+tag@mail.example.co.in.", "a_b+tag@mail.example.co.in"),
        ("<RAVI@EXAMPLE.TEST>", "RAVI@EXAMPLE.TEST"),
    ],
)
def test_email(text, expected):  # noqa: ANN001
    assert spans(text) == [expected] and cats(text) == [Category.EMAIL]


@pytest.mark.parametrize("text", ["user@localhost", "@example.test", "a@b.c", "name at example dot com", "a@@b.test"])
def test_not_an_email(text):  # noqa: ANN001
    assert Category.EMAIL not in cats(text)


@pytest.mark.parametrize(
    "text, expected, review",
    [
        ("call +91 98765 43210 today", "+91 98765 43210", False),
        ("call +1-415-555-0100", "+1-415-555-0100", False),
        ("call 98765 43210", "98765 43210", True),  # bare 10 digits: phone or account? needs review
        ("call 9876543210.", "9876543210", True),
        ("call 09876543210", "09876543210", True),
    ],
)
def test_phone(text, expected, review):  # noqa: ANN001
    [f] = D.detect(text)
    assert text[f.start : f.end] == expected and f.category is Category.PHONE
    assert f.match_type is MatchType.PATTERN and f.requires_review is review


def test_card_number_is_luhn_validated():
    assert luhn_complete("400000123456789") == CARD
    [f] = D.detect(f"card {CARD} lost")
    assert (f.category, f.match_type, f.confidence) == (Category.CARD_NUMBER, MatchType.VALIDATED, Confidence.HIGH)
    grouped = f"{CARD[:4]} {CARD[4:8]} {CARD[8:12]} {CARD[12:]}"
    assert spans(f"card {grouped} lost") == [grouped] and cats(f"card {grouped}") == [Category.CARD_NUMBER]


def test_luhn_invalid_16_digits_is_only_an_account_like_pattern():
    bad = CARD[:-1] + str((int(CARD[-1]) + 1) % 10)
    [f] = D.detect(f"ref {bad}")
    assert f.category is Category.ACCOUNT_NUMBER and f.match_type is MatchType.PATTERN and f.requires_review


def test_aadhaar_checksum_decides_validated_vs_pattern():
    assert verhoeff_valid(AADHAAR_VALID) and not verhoeff_valid(AADHAAR_INVALID)
    [ok] = D.detect(f"id {AADHAAR_VALID[:4]} {AADHAAR_VALID[4:8]} {AADHAAR_VALID[8:]}")
    assert (ok.category, ok.match_type, ok.requires_review) == (Category.AADHAAR, MatchType.VALIDATED, False)
    [bad] = D.detect(f"id {AADHAAR_INVALID}")
    # An unvalidated match is never reported as a confirmed identifier.
    assert (bad.category, bad.match_type, bad.confidence, bad.requires_review) == (
        Category.AADHAAR, MatchType.PATTERN, Confidence.LOW, True,
    )  # fmt: skip


def test_pan_holder_type_letter():
    [ok] = D.detect("PAN ABCPE1234F on file")
    assert (ok.category, ok.match_type) == (Category.PAN, MatchType.VALIDATED)
    [demo] = D.detect("PAN ABCZE1234F on file")  # 'Z' is not an assigned holder type (synthetic data uses it)
    assert (demo.category, demo.match_type, demo.requires_review) == (Category.PAN, MatchType.PATTERN, True)
    assert cats("pan abcpe1234f") == [Category.PAN]


def test_account_like_digit_run():
    [f] = D.detect("transfer to 123456789 please")
    assert (f.category, f.requires_review) == (Category.ACCOUNT_NUMBER, True)


def test_customer_reference():
    assert spans("see CUS-1007-T and CUS-1001.") == ["CUS-1007-T", "CUS-1001"]
    assert set(cats("see CUS-1007-T")) == {Category.CUSTOMER_REF}


# ---------------------------------------------------------------------------------------- false positives


@pytest.mark.parametrize(
    "text",
    [
        "Customer called about a delayed refund. Advised 5-7 working days.",
        "Card ending 4321 reported lost; replacement initiated.",  # last four only
        "Opened 2026-10-29 05:14:50 UTC",  # timestamp
        "on 29-10-2026 10 am",
        "Amount INR 1,25,000.00 credited",
        "Version 1.2.3, ticket TKT-2207, loan LN-30001",
        "Order 1234567",  # 7 digits
        "",
    ],
)
def test_false_positive_prone_text_is_left_alone(text):  # noqa: ANN001
    assert D.detect(text) == []
    assert sanitize(text) == text


def test_digits_glued_to_letters_are_not_split_out():
    assert D.detect("ref ABC9876543210XYZ") == []


# ---------------------------------------------------------------------------------------- multiple, overlap, offsets


SAMPLE = (
    "Verified identity over phone +91 98765 43210; customer requested statement by email "
    "ravi.kumar@example.test. Card " + CARD + " reported lost. Customer CUS-1001."
)


def test_multiple_matches_are_ordered_and_offsets_are_exact():
    found = D.detect(SAMPLE)
    assert [f.category for f in found] == [Category.PHONE, Category.EMAIL, Category.CARD_NUMBER, Category.CUSTOMER_REF]
    assert [SAMPLE[f.start : f.end] for f in found] == ["+91 98765 43210", "ravi.kumar@example.test", CARD, "CUS-1001"]
    assert all(a.end <= b.start for a, b in zip(found, found[1:]))


def test_sanitize_replaces_every_span_and_keeps_context():
    out = sanitize(SAMPLE)
    assert out == (
        "Verified identity over phone [PHONE]; customer requested statement by email [EMAIL]. "
        "Card [CARD] reported lost. Customer [CUSTOMER_REF]."
    )
    for raw in ("98765", "43210", "ravi.kumar", "example.test", CARD, CARD[-4:], "CUS-1001"):
        assert raw not in out


def test_overlaps_resolve_longest_then_validated_deterministically():
    f = lambda c, s, e, m=MatchType.PATTERN: Finding(c, s, e, m, Confidence.LOW, False)  # noqa: E731
    a, b, c = f(Category.PHONE, 0, 10), f(Category.ACCOUNT_NUMBER, 5, 20), f(Category.CARD_NUMBER, 0, 10, MatchType.VALIDATED)
    assert resolve_overlaps([a, b, c]) == [b]  # longest wins
    assert resolve_overlaps([a, c]) == [c]  # same span: validated wins
    assert resolve_overlaps([c, a]) == resolve_overlaps([a, c])  # input order does not matter
    assert resolve_overlaps([f(Category.PHONE, 3, 3)]) == []  # empty spans dropped


def test_email_containing_a_pan_shape_is_one_email():
    assert cats("write to abcpe1234f@example.test") == [Category.EMAIL]


def test_composite_detector_resolves_overlaps_across_detectors():
    class FakeNer:
        def detect(self, text: str) -> list[Finding]:
            i = text.index("Ravi Kumar")
            return [Finding(Category.CUSTOMER_REF, i, i + 10, MatchType.PATTERN, Confidence.LOW, True)]

    text = "Ravi Kumar, +91 98765 43210"
    found = CompositeDetector([D, FakeNer()]).detect(text)
    assert [text[x.start : x.end] for x in found] == ["Ravi Kumar", "+91 98765 43210"]
    assert sanitize(text, CompositeDetector([D, FakeNer()])) == "[CUSTOMER_REF], [PHONE]"


def test_sanitize_is_deterministic():
    assert len({sanitize(SAMPLE) for _ in range(5)}) == 1


# ---------------------------------------------------------------------------------------- Unicode and malformed input


def test_folding_preserves_length():
    text = "९८७६५४३२१० ９８７６ –   ​ \ud800 é"
    assert len(fold(text)) == len(text)


@pytest.mark.parametrize(
    "text",
    [
        "call ９８７６５４３２１０ now",  # fullwidth digits
        "call ९८७६५४३२१० now",  # Devanagari digits
        "call 98765​43210 now",  # zero-width space inside the number
        "call 98765–43210 now",  # en dash
        "call 98765 43210 now",  # no-break space
    ],
)
def test_unicode_digit_tricks_are_still_detected(text):  # noqa: ANN001
    [f] = D.detect(text)
    assert f.category is Category.PHONE and text[f.start : f.end].startswith(text[5])
    assert sanitize(text) == "call [PHONE] now"


def test_fullwidth_email_is_detected():
    text = "ｒａｖｉ＠ｅｘａｍｐｌｅ．ｔｅｓｔ"
    assert cats(text) == [Category.EMAIL] and sanitize(text) == "[EMAIL]"


def test_unicode_context_survives_and_offsets_stay_correct():
    text = "ग्राहक ने कॉल किया: +91 98765 43210 — धन्यवाद 🙏"
    [f] = D.detect(text)
    assert text[f.start : f.end] == "+91 98765 43210"
    assert sanitize(text) == "ग्राहक ने कॉल किया: [PHONE] — धन्यवाद 🙏"


def test_control_and_bidi_characters_are_neutralised_in_output():
    out = sanitize("ok\x00 ‮evil‬ line\nnext\tcol \ud800")
    assert out == "ok� �evil� line\nnext\tcol �"


def test_nfc_normalisation():
    assert sanitize("Café") == "Café"


@pytest.mark.parametrize("bad", [None, b"bytes", 42, ["list"], {"a": 1}])
def test_non_text_raises_masking_error_without_value(bad):  # noqa: ANN001
    with pytest.raises(MaskingError) as exc:
        sanitize(bad)
    assert str(bad) not in str(exc.value) or bad is None
    with pytest.raises(MaskingError):
        D.detect(bad)


def test_over_long_text_is_refused():
    with pytest.raises(MaskingError) as exc:
        sanitize("a" * (MAX_TEXT_LENGTH + 1))
    assert "aaaa" not in str(exc.value)


def test_adversarial_input_is_fast():
    nasty = ["a@" + "a." * 10_000, "1 " * 30_000, "+" + "1-" * 30_000, "x" * MAX_TEXT_LENGTH]
    start = time.perf_counter()
    for text in nasty:
        sanitize(text[:MAX_TEXT_LENGTH])
    assert time.perf_counter() - start < 5


# ---------------------------------------------------------------------------------------- strategy integration


def test_sanitize_strategy_via_apply_strategy():
    assert apply_strategy(S.SANITIZE, SAMPLE) == sanitize(SAMPLE)
    assert apply_strategy(S.SANITIZE, None) is None
    with pytest.raises(MaskingError):
        apply_strategy(S.SANITIZE, 12345)
    with pytest.raises(MaskingError):
        apply_strategy(S.SANITIZE, "text", reveal_first=1)


def test_source_text_is_not_modified():
    record = {"note_text": SAMPLE}
    before = dict(record)
    sanitize(record["note_text"])
    scan_record("crm_notes", record)
    assert record == before


def test_detection_logs_nothing(caplog):  # noqa: ANN001
    with caplog.at_level(logging.DEBUG):
        sanitize(SAMPLE)
        D.detect(SAMPLE)
    assert caplog.records == []


# ---------------------------------------------------------------------------------------- structured records


def test_scan_record_uses_schema_classification_even_when_content_looks_harmless():
    record = {"id": 1, "full_name": "x", "phone": "not a phone", "email": "nope", "account_number": "", "segment": "retail"}
    found = {(f.field, f.category, f.match_type) for f in scan_record("customers", record)}
    assert ("phone", "phone", MatchType.SCHEMA) in found  # classified column: no regex needed
    assert ("email", "email", MatchType.SCHEMA) in found
    assert ("full_name", "name", MatchType.SCHEMA) in found
    assert ("account_number", "account_number", MatchType.SCHEMA) in found
    assert not {f for f in found if f[0] in ("id", "segment")}


def test_scan_record_finds_identifiers_inside_text_columns():
    record = {"id": 1, "subject": "Call back on +91 98765 43210", "description": SAMPLE, "status": "open"}
    found = scan_record("support_tickets", record)
    subject = [f for f in found if f.field == "subject"]
    assert [(f.category, f.match_type, f.sensitivity) for f in subject] == [("phone", MatchType.PATTERN, None)]
    desc = {(f.category, f.match_type) for f in found if f.field == "description"}
    assert desc == {
        ("personal_data", MatchType.SCHEMA), ("phone", MatchType.PATTERN), ("email", MatchType.PATTERN),
        ("card_number", MatchType.VALIDATED), ("customer_ref", MatchType.PATTERN),
    }  # fmt: skip


def test_scan_record_never_returns_values_and_ignores_unknown_fields():
    found = scan_record("crm_notes", {"note_text": SAMPLE, "secret_column": "ravi.kumar@example.test"})
    assert all(f.field == "note_text" for f in found)
    dumped = repr(found)
    for raw in ("98765", "ravi.kumar", CARD):
        assert raw not in dumped


def test_scan_record_reports_unscannable_text():
    found = scan_record("crm_notes", {"note_text": "x" * (MAX_TEXT_LENGTH + 1)})
    assert ("note_text", "unscannable") in {(f.field, f.category) for f in found}
