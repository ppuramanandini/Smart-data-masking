"""``PrivacyEngine.protect_query`` (Task 03): decide, fetch only allowed fields, mask, audit. No database.

Rules come from the Task 02 engine-test fixture (``TEST_RULES``), which is NOT the application's policy.
"""

from __future__ import annotations

import pytest

from app.models.enums import AuditEventType, AuditOutcome
from app.privacy import PrivacyEngine, Reason
from app.privacy.engine import DataUnavailableError
from app.privacy.strategies import FULL_MASK, REDACTED
from tests.test_privacy_engine import CUSTOMER, RAW_VALUES, BrokenRepository, RecordingAudit, make, req, who


class Fetcher:
    """Records which fields the engine asked for; returns rows restricted to them, like a SELECT would."""

    def __init__(self, rows=None, fail: Exception | None = None) -> None:  # noqa: ANN001
        self.rows = [CUSTOMER] if rows is None else rows
        self.fail = fail
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, fields: tuple[str, ...]) -> list[dict]:
        self.calls.append(fields)
        if self.fail:
            raise self.fail
        return [{f: r[f] for f in fields if f in r} for r in self.rows]


def test_fetch_receives_only_allowed_fields_and_output_is_masked():
    engine, audit = make()
    fetch = Fetcher()
    result = engine.protect_query(who("support"), req(), fetch)
    assert fetch.calls == [result.decision.allowed_fields]
    assert "balance" not in fetch.calls[0]  # denied column never selected
    [rec] = result.records
    assert rec["phone"] == FULL_MASK + "3210" and "balance" not in rec
    assert [e["outcome"] for e in audit.events] == [AuditOutcome.SUCCESS]


@pytest.mark.parametrize("role", ["support", "analyst", "fraud", "loan", "admin"])
def test_no_raw_value_escapes_for_any_role(role):  # noqa: ANN001
    engine, _ = make()
    result = engine.protect_query(who(role), req(), Fetcher())
    allowed_unmasked = {f.field for f in result.decision.fields if f.allowed and f.strategy and f.strategy.value == "none"}
    for rec in result.records:
        for name, value in rec.items():
            if name in allowed_unmasked:
                continue
            assert not any(raw in str(value) for raw in RAW_VALUES), (role, name)


def test_denied_request_never_calls_fetch_and_is_audited_denied():
    engine, audit = make([])
    fetch = Fetcher()
    result = engine.protect_query(who("support"), req(), fetch)
    assert fetch.calls == [] and result.records == [] and result.decision.reason is Reason.NO_POLICY
    assert audit.events[0]["outcome"] is AuditOutcome.DENIED and audit.events[0]["reason"] == "no_policy"


def test_policy_store_outage_never_calls_fetch():
    audit = RecordingAudit()
    engine = PrivacyEngine(BrokenRepository(), audit)
    fetch = Fetcher()
    result = engine.protect_query(who("support"), req(), fetch)
    assert fetch.calls == [] and result.records == []
    assert audit.events[0]["outcome"] is AuditOutcome.FAILURE and audit.events[0]["reason"] == "policy_unavailable"


def test_filter_on_unmasked_field_is_allowed():
    engine, _ = make()
    result = engine.protect_query(who("support"), req(), Fetcher(), filter_fields=("customer_ref",))
    assert result.decision.allowed and result.records


@pytest.mark.parametrize(
    "field, why",
    [("phone", "masked"), ("balance", "denied"), ("segment", "no rule"), ("not_a_column", "unknown")],
)
def test_filter_on_field_not_visible_unmasked_denies_everything(field, why):  # noqa: ANN001
    engine, audit = make()
    fetch = Fetcher()
    result = engine.protect_query(who("support"), req(), fetch, filter_fields=(field,))
    assert not result.decision.allowed and result.decision.reason is Reason.FILTER_NOT_PERMITTED, why
    assert fetch.calls == [] and result.records == []
    assert audit.events[-1]["reason"] == "filter_not_permitted" and audit.events[-1]["outcome"] is AuditOutcome.DENIED


def test_fetch_failure_is_audited_and_raised_without_detail():
    engine, audit = make()
    secret = "mysql://user:hunter2@db/x"
    with pytest.raises(DataUnavailableError) as exc:
        engine.protect_query(who("support"), req(), Fetcher(fail=ConnectionError(secret)))
    assert secret not in str(exc.value)
    assert exc.value.__cause__ is None and exc.value.__context__ is None  # no chained driver error
    ev = audit.events[-1]
    assert ev["outcome"] is AuditOutcome.FAILURE and ev["reason"] == "data_unavailable"


def test_masking_failure_redacts_never_plaintext():
    engine, audit = make()
    rows = [dict(CUSTOMER, full_name=b"Ravi Kumar")]  # unsupported type under NAME
    result = engine.protect_query(who("support"), req(), Fetcher(rows))
    assert result.records[0]["full_name"] == REDACTED and result.reason is Reason.MASKING_FAILED
    assert audit.events[-1]["reason"] == "masking_failed"


def test_fetch_returning_garbage_returns_nothing():
    engine, audit = make()
    result = engine.protect_query(who("support"), req(), lambda fields: ["Ravi Kumar"])
    assert result.records == [] and result.reason is Reason.EVALUATION_ERROR
    assert audit.events[-1]["outcome"] is AuditOutcome.FAILURE


def test_single_record_not_found_is_audited_as_denied_with_record_id():
    engine, audit = make()
    result = engine.protect_query(who("support"), req(), Fetcher([]), record_id=42)
    assert result.records == [] and result.reason is Reason.NOT_FOUND
    ev = audit.events[-1]
    assert (ev["outcome"], ev["reason"], ev["record_id"]) == (AuditOutcome.DENIED, "not_found", "42")


def test_empty_list_is_success_not_not_found():
    engine, audit = make()
    result = engine.protect_query(who("support"), req(), Fetcher([]))
    assert result.records == [] and result.reason is not Reason.NOT_FOUND
    assert audit.events[-1]["outcome"] is AuditOutcome.SUCCESS


def test_audit_failure_propagates_after_fetch_and_returns_nothing():
    engine, _ = make(audit=RecordingAudit(fail=True))
    with pytest.raises(RuntimeError):
        engine.protect_query(who("support"), req(), Fetcher())


def test_exactly_one_audit_event_per_call_without_values():
    engine, audit = make()
    engine.protect_query(who("fraud"), req(), Fetcher([CUSTOMER, CUSTOMER]), http_request=None)
    assert len(audit.events) == 1
    ev = audit.events[0]
    assert ev["event_type"] is AuditEventType.DATA_ACCESS and ev["resource"] == "customers" and ev["operation"] == "read"
    assert not any(raw in repr(ev) for raw in RAW_VALUES)


def test_read_rules_do_not_grant_export():
    engine, _ = make()  # fraud has read rules only
    fetch = Fetcher()
    result = engine.protect_query(who("fraud"), req(operation="export"), fetch)
    assert not result.decision.allowed and fetch.calls == []


def test_existing_protect_and_protect_many_unchanged():
    engine, audit = make()
    one = engine.protect(who("support"), req(), CUSTOMER, record_id=17)
    many = engine.protect_many(who("support"), req(), [CUSTOMER, CUSTOMER])
    assert one.records[0] == many.records[0] == many.records[1]
    assert [e["record_id"] for e in audit.events] == ["17", None]
