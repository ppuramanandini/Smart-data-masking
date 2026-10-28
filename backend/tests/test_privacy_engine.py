"""Privacy engine decisions, default deny, masking integration and audit calls (Task 02). No database.

The policy below is a TEST FIXTURE chosen to exercise every path. It is not the application's policy:
the application starts with no rules at all (deny everything).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.auth.permissions import permissions_for
from app.auth.service import SessionContext
from app.models.enums import AuditEventType, AuditOutcome, MaskingStrategy as S, RoleCode
from app.privacy import AccessRequest, PrivacyEngine, Principal, Reason, StaticPolicyRepository
from app.privacy.catalog import CATALOG
from app.privacy.strategies import FULL_MASK, MASK, REDACTED

CUSTOMER = {
    "id": 17, "customer_ref": "CUS-1017", "full_name": "Ravi Kumar", "phone": "+91 98765 43210",
    "email": "ravi.kumar@example.com", "account_number": "123456789012", "card_number": "4111111111111234",
    "balance": Decimal("152340.75"), "segment": "premium", "risk_level": "low",
}  # fmt: skip
RAW_VALUES = ["Ravi Kumar", "Ravi", "Kumar", "98765 43210", "9876543210", "ravi.kumar", "123456789012", "4111111111111234", "152340.75"]


def _r(role, field, strategy=None, first=None, last=None, *, effect="allow", operation="read", resource="customers"):  # noqa: ANN001, ANN202
    return {"role": role, "resource": resource, "field": field, "operation": operation, "effect": effect,
            "strategy": strategy, "reveal_first": first, "reveal_last": last}  # fmt: skip


def _deny(role, field, **kw):  # noqa: ANN001, ANN003, ANN202
    return _r(role, field, effect="deny", **kw)


TEST_RULES = [
    # admin
    _r("admin", "customer_ref", "none"), _r("admin", "full_name", "name", 1), _r("admin", "email", "email", 1),
    _r("admin", "phone", "phone", None, 4), _r("admin", "account_number", "account", None, 4),
    _deny("admin", "card_number"), _r("admin", "balance", "full"),
    # support
    _r("support", "customer_ref", "none"), _r("support", "full_name", "name", 1), _r("support", "email", "email", 0),
    _r("support", "phone", "phone", None, 4), _r("support", "account_number", "account", None, 4),
    _r("support", "card_number", "redact"), _deny("support", "balance"),
    _r("support", "customer_ref", "none", operation="export"), _r("support", "email", "email", operation="export"),
    # analyst: aggregates only, no direct identifiers
    _r("analyst", "customer_ref", "partial", 0, 2), _r("analyst", "segment", "none"), _r("analyst", "risk_level", "none"),
    _r("analyst", "balance", "none"), _deny("analyst", "full_name"), _deny("analyst", "email"), _deny("analyst", "phone"),
    # fraud
    _r("fraud", "customer_ref", "none"), _r("fraud", "full_name", "name", 2), _r("fraud", "phone", "phone", None, 4),
    _r("fraud", "account_number", "account", None, 4), _r("fraud", "balance", "none"), _r("fraud", "risk_level", "none"),
    # loan (no phone rule at all)
    _r("loan", "customer_ref", "none"), _r("loan", "full_name", "name", 1), _r("loan", "account_number", "account", None, 4),
    _r("loan", "balance", "none"),
]  # fmt: skip


class RecordingAudit:
    def __init__(self, fail: bool = False) -> None:
        self.events: list[dict] = []
        self.fail = fail

    def record(self, event_type, outcome, **kwargs) -> None:  # noqa: ANN001, ANN003
        if self.fail:
            raise RuntimeError("audit store unavailable")
        self.events.append({"event_type": event_type, "outcome": outcome, **kwargs})


class BrokenRepository:
    def load(self, *_):  # noqa: ANN002, ANN201
        raise ConnectionError("database is down")


def make(rules=TEST_RULES, audit=None):  # noqa: ANN001, ANN201
    audit = audit or RecordingAudit()
    return PrivacyEngine(StaticPolicyRepository(rules), audit), audit


def req(resource="customers", operation="read", fields=None, views=None):  # noqa: ANN001, ANN201
    return AccessRequest(resource=resource, operation=operation, fields=fields, views=views or {})


def who(role: str | RoleCode, uid: int = 7) -> Principal:
    return Principal(user_id=uid, role=str(role))


def protect(engine, role, request=None, record=CUSTOMER):  # noqa: ANN001, ANN201
    return engine.protect(who(role), request or req(), record, record_id=record.get("id"))


# ======================================================================== the five roles


def test_admin_view():
    engine, _ = make()
    res = protect(engine, RoleCode.ADMIN)
    assert res.decision.allowed and res.reason is Reason.PARTIALLY_DENIED
    assert res.records == [{
        "customer_ref": "CUS-1017", "full_name": "R" + MASK + " K" + MASK, "email": "r" + MASK + "@example.com",
        "phone": FULL_MASK + "3210", "account_number": MASK + "9012", "balance": FULL_MASK,
    }]  # fmt: skip
    assert res.decision.field("card_number").reason is Reason.DENIED_BY_POLICY
    assert res.decision.field("segment").reason is Reason.NO_FIELD_RULE


def test_support_view():
    engine, _ = make()
    out = protect(engine, RoleCode.SUPPORT).records[0]
    assert out == {
        "customer_ref": "CUS-1017", "full_name": "R" + MASK + " K" + MASK, "email": MASK + "@example.com",
        "phone": FULL_MASK + "3210", "account_number": MASK + "9012", "card_number": REDACTED,
    }  # fmt: skip
    assert "balance" not in out


def test_analyst_view_has_no_direct_identifiers():
    engine, _ = make()
    res = protect(engine, RoleCode.ANALYST)
    assert res.records == [{"customer_ref": MASK + "17", "balance": Decimal("152340.75"), "segment": "premium", "risk_level": "low"}]
    for f in ("full_name", "email", "phone"):
        assert res.decision.field(f).reason is Reason.DENIED_BY_POLICY
    assert res.decision.field("account_number").reason is Reason.NO_FIELD_RULE


def test_fraud_view():
    engine, _ = make()
    out = protect(engine, RoleCode.FRAUD).records[0]
    assert out == {
        "customer_ref": "CUS-1017", "full_name": "Ra" + MASK + " Ku" + MASK, "phone": FULL_MASK + "3210",
        "account_number": MASK + "9012", "balance": Decimal("152340.75"), "risk_level": "low",
    }  # fmt: skip
    assert "card_number" not in out and "email" not in out


def test_loan_view_without_phone_rule():
    engine, _ = make()
    res = protect(engine, RoleCode.LOAN)
    assert set(res.records[0]) == {"customer_ref", "full_name", "account_number", "balance"}
    assert res.decision.field("phone").reason is Reason.NO_FIELD_RULE


@pytest.mark.parametrize("role", list(RoleCode))
def test_no_role_receives_card_number_in_plaintext(role):
    engine, _ = make()
    out = protect(engine, role).records[0]
    assert out.get("card_number") in (None, REDACTED)
    assert "4111111111111234" not in str(out)


@pytest.mark.parametrize("role", list(RoleCode))
def test_every_role_is_denied_everything_by_an_empty_policy(role):
    engine, audit = make(rules=[])
    for resource in CATALOG:
        for operation in ("read", "export"):
            res = engine.protect(who(role), req(resource, operation), {"id": 1})
            assert not res.decision.allowed and res.records == [] and res.reason is Reason.NO_POLICY
    assert {e["outcome"] for e in audit.events} == {AuditOutcome.DENIED}


# ======================================================================== operations


def test_read_rules_do_not_grant_export():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(operation="export"))
    assert res.records == [{"customer_ref": "CUS-1017", "email": MASK + "@example.com"}]
    assert res.decision.field("phone").reason is Reason.NO_FIELD_RULE


@pytest.mark.parametrize("role", [RoleCode.ADMIN, RoleCode.ANALYST, RoleCode.FRAUD, RoleCode.LOAN])
def test_export_needs_its_own_rules(role):
    engine, _ = make()
    res = protect(engine, role, req(operation="export"))
    assert not res.decision.allowed and res.reason is Reason.NO_POLICY and res.records == []


@pytest.mark.parametrize("operation", ["delete", "write", "update", "READ", "Read", "", "read;", "unmask", "*"])
def test_invalid_operations_denied(operation):
    engine, audit = make()
    res = protect(engine, RoleCode.ADMIN, req(operation=operation))
    assert not res.decision.allowed and res.reason is Reason.INVALID_OPERATION and res.records == []
    assert audit.events[-1]["outcome"] is AuditOutcome.DENIED


# ======================================================================== resources and fields


@pytest.mark.parametrize("resource", ["users", "roles", "auth_sessions", "audit_events", "privacy_policy_rules",
                                      "Customers", "customers;--", "", "../customers", "customer"])  # fmt: skip
def test_unknown_resources_denied(resource):
    engine, _ = make()
    res = protect(engine, RoleCode.ADMIN, req(resource=resource))
    assert not res.decision.allowed and res.reason is Reason.UNKNOWN_RESOURCE and res.records == []


def test_unknown_fields_denied_individually():
    engine, _ = make()
    res = protect(engine, RoleCode.ADMIN, req(fields=("email", "password_hash", "EMAIL", "email ")),
                  record={**CUSTOMER, "password_hash": "$argon2id$x", "EMAIL": "x@y.z"})  # fmt: skip
    assert res.records == [{"email": "r" + MASK + "@example.com"}]
    for f in ("password_hash", "EMAIL", "email "):
        assert res.decision.field(f).reason is Reason.UNKNOWN_FIELD
    assert "$argon2id$x" not in str(res.records)


def test_requesting_a_subset_returns_only_that_subset():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("phone",)))
    assert res.records == [{"phone": FULL_MASK + "3210"}] and res.reason is Reason.ALLOWED


def test_all_requested_fields_denied():
    engine, _ = make()
    res = protect(engine, RoleCode.ANALYST, req(fields=("full_name", "email")))
    assert not res.decision.allowed and res.reason is Reason.ALL_FIELDS_DENIED and res.records == []


def test_missing_policy_for_a_resource():
    engine, _ = make()
    res = engine.protect(who(RoleCode.SUPPORT), req("crm_notes"), {"id": 1, "note_text": "Customer said PIN is 4321"})
    assert not res.decision.allowed and res.reason is Reason.NO_POLICY and res.records == []


def test_fields_missing_from_the_record_are_omitted_not_invented():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, record={"customer_ref": "CUS-9"})
    assert res.records == [{"customer_ref": "CUS-9"}]


# ======================================================================== roles and escalation


@pytest.mark.parametrize("role", ["superadmin", "root", "dba", "compliance", "ADMIN", "Admin", " admin", "", "admin,support", "*"])
def test_unknown_or_retired_roles_denied(role):
    engine, audit = make()
    res = engine.protect(Principal(user_id=9, role=role), req(), CUSTOMER)
    assert not res.decision.allowed and res.reason is Reason.UNKNOWN_ROLE and res.records == []
    assert audit.events[-1]["outcome"] is AuditOutcome.DENIED


def test_retired_role_still_denied_if_rules_exist_for_it():
    rules = [{**r, "role": "dba"} for r in TEST_RULES if r["role"] == "admin"]
    engine, _ = make(rules=rules)
    assert protect(engine, "dba").reason is Reason.UNKNOWN_ROLE


@pytest.mark.parametrize(
    "extra",
    [{"role": "admin"}, {"user_id": 1}, {"permissions": ["audit:read"]}, {"rules": TEST_RULES[:1]},
     {"strategy": "none"}, {"unmask": True}, {"principal": {"role": "admin"}}, {"bypass": True}],
)  # fmt: skip
def test_access_request_cannot_carry_identity_or_rules(extra):
    with pytest.raises(ValidationError):
        AccessRequest.model_validate({"resource": "customers", "operation": "read", **extra})


def test_principal_comes_from_the_server_session_only():
    ctx = SessionContext(
        session_id=1, user_id=42, email="s@nishjay.test", full_name="S", role="support",
        permissions=permissions_for("support"), csrf_token="x", idle_expires_at=datetime(2026, 1, 1),
        absolute_expires_at=datetime(2026, 1, 1),
    )  # fmt: skip
    p = Principal.from_session(ctx)
    assert p == Principal(user_id=42, role="support")
    engine, _ = make()
    res = engine.protect(p, req(fields=("balance",)), CUSTOMER)
    assert not res.decision.allowed and res.decision.field("balance").reason is Reason.DENIED_BY_POLICY


def test_support_cannot_obtain_admin_only_fields():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("balance",)))
    assert res.records == [] and not res.decision.allowed


# ======================================================================== client-requested views


def test_client_cannot_request_unmasked_values():
    engine, audit = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("phone", "email", "account_number"),
                                               views={"phone": "none", "email": "none", "account_number": "none"}))  # fmt: skip
    assert not res.decision.allowed and res.records == []
    assert {f.reason for f in res.decision.fields} == {Reason.UNMASK_NOT_PERMITTED}
    assert audit.events[-1]["outcome"] is AuditOutcome.DENIED
    assert "9876543210" not in str(audit.events) and "43210" not in str(res)


def test_client_cannot_request_a_weaker_partial_view():
    engine, _ = make()
    res = protect(engine, RoleCode.ANALYST, req(fields=("customer_ref",), views={"customer_ref": "account"}))
    assert res.decision.field("customer_ref").reason is Reason.VIEW_NOT_PERMITTED and res.records == []


def test_client_may_ask_for_a_more_restrictive_view():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("phone", "email"), views={"phone": "redact", "email": "full"}))
    assert res.records == [{"phone": REDACTED, "email": FULL_MASK}]


def test_requesting_the_policy_view_itself_is_fine_including_none_where_allowed():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("customer_ref", "phone"), views={"customer_ref": "none", "phone": "phone"}))
    assert res.records == [{"customer_ref": "CUS-1017", "phone": FULL_MASK + "3210"}]


@pytest.mark.parametrize("view", ["NONE", "plain", "raw", "", "decrypt"])
def test_unknown_view_denies_that_field(view):
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("phone", "customer_ref"), views={"phone": view}))
    assert res.decision.field("phone").reason is Reason.INVALID_REQUEST
    assert res.records == [{"customer_ref": "CUS-1017"}]


def test_view_for_a_field_that_was_not_requested_denies_the_request():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("customer_ref",), views={"phone": "none"}))
    assert not res.decision.allowed and res.reason is Reason.INVALID_REQUEST and res.records == []


def test_view_cannot_override_a_deny():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("balance",), views={"balance": "full"}))
    assert res.decision.field("balance").reason is Reason.DENIED_BY_POLICY and res.records == []


# ======================================================================== invalid and conflicting policies


@pytest.mark.parametrize(
    "bad",
    [
        _r("support", "phone", "hash"),  # unsupported strategy
        _r("support", "phone", "email"),  # wrong strategy for the field kind
        _r("support", "phone", "phone", None, 9),  # reveal count too large
        _r("support", "full_name", "name", None),  # name without reveal count
        _deny("support", "phone") | {"strategy": "none"},  # deny with a strategy
        _r("support", "nonexistent", "full"),  # not in catalog
        _r("support", "phone", "phone", None, 4) | {"surprise": 1},  # unknown key
        _r("support", "email", "none", operation="export"),  # unsafe: unmasked export of PII
    ],
)
def test_one_invalid_rule_denies_the_whole_request(bad):
    engine, audit = make(rules=[*TEST_RULES, bad])
    res = protect(engine, RoleCode.SUPPORT, req(operation=bad["operation"]))
    assert not res.decision.allowed and res.reason is Reason.INVALID_POLICY and res.records == []
    assert audit.events[-1]["outcome"] is AuditOutcome.FAILURE and audit.events[-1]["reason"] == "invalid_policy"


def test_invalid_rule_for_another_role_does_not_affect_this_role():
    engine, _ = make(rules=[*TEST_RULES, _r("admin", "phone", "hash")])
    assert protect(engine, RoleCode.SUPPORT).decision.allowed
    assert protect(engine, RoleCode.ADMIN).reason is Reason.INVALID_POLICY


def test_repository_returning_rules_for_another_role_is_rejected():
    class Confused:
        def load(self, role, resource, operation):  # noqa: ANN001, ANN201
            return [_r("admin", "phone", "none")]

    engine = PrivacyEngine(Confused(), RecordingAudit())
    res = engine.protect(who(RoleCode.SUPPORT), req(), CUSTOMER)
    assert res.reason is Reason.INVALID_POLICY and res.records == []


def test_conflicting_rules_resolve_conservatively():
    engine, _ = make(rules=[*TEST_RULES, _r("support", "phone", "none"), _r("support", "email", "redact")])
    res = protect(engine, RoleCode.SUPPORT, req(fields=("phone", "email")))
    assert res.records == [{"phone": FULL_MASK, "email": REDACTED}]
    assert {f.reason for f in res.decision.fields} == {Reason.CONFLICT_RESOLVED}


def test_deny_wins_over_conflicting_allow():
    engine, _ = make(rules=[*TEST_RULES, _deny("support", "phone")])
    res = protect(engine, RoleCode.SUPPORT, req(fields=("phone",)))
    assert res.records == [] and res.decision.field("phone").reason is Reason.DENIED_BY_POLICY


# ======================================================================== failures never return plaintext


def test_repository_failure_denies_everything():
    audit = RecordingAudit()
    engine = PrivacyEngine(BrokenRepository(), audit)
    res = engine.protect(who(RoleCode.ADMIN), req(), CUSTOMER, record_id=17)
    assert not res.decision.allowed and res.reason is Reason.POLICY_UNAVAILABLE and res.records == []
    assert audit.events[-1]["outcome"] is AuditOutcome.FAILURE


def test_unexpected_evaluation_error_denies_everything(monkeypatch):
    import app.privacy.engine as engine_module

    def explode(_rules):  # noqa: ANN001, ANN202
        raise RuntimeError("bug in resolver")

    monkeypatch.setattr(engine_module, "resolve", explode)
    engine, audit = make()
    res = protect(engine, RoleCode.ADMIN)
    assert not res.decision.allowed and res.reason is Reason.EVALUATION_ERROR and res.records == []
    assert audit.events[-1]["outcome"] is AuditOutcome.FAILURE


def test_masking_failure_becomes_redacted_never_plaintext():
    engine, audit = make()
    record = {**CUSTOMER, "email": b"ravi.kumar@example.com", "phone": ["+91 98765 43210"]}
    res = protect(engine, RoleCode.SUPPORT, req(fields=("email", "phone", "customer_ref")), record)
    assert res.records == [{"email": REDACTED, "phone": REDACTED, "customer_ref": "CUS-1017"}]
    assert res.reason is Reason.MASKING_FAILED and audit.events[-1]["reason"] == "masking_failed"


def test_unsupported_type_under_none_is_redacted():
    engine, _ = make()
    res = protect(engine, RoleCode.SUPPORT, req(fields=("customer_ref",)), {"customer_ref": {"nested": "CUS-1"}})
    assert res.records == [{"customer_ref": REDACTED}]


@pytest.mark.parametrize("record", [None, "ravi.kumar@example.com", 42, ["ravi.kumar@example.com"]])
def test_non_mapping_record_returns_nothing(record):
    engine, audit = make()
    res = engine.protect(who(RoleCode.SUPPORT), req(), record)
    assert res.records == [] and res.reason is Reason.EVALUATION_ERROR and not res.decision.allowed
    assert audit.events[-1]["outcome"] is AuditOutcome.FAILURE


def test_non_access_request_is_denied():
    engine, _ = make()
    res = engine.protect(who(RoleCode.ADMIN), {"resource": "customers", "operation": "read", "role": "admin"}, CUSTOMER)
    assert res.records == [] and res.reason is Reason.INVALID_REQUEST


def test_audit_failure_returns_no_data():
    engine, _ = make(audit=RecordingAudit(fail=True))
    with pytest.raises(RuntimeError, match="audit store unavailable"):
        protect(engine, RoleCode.SUPPORT)


# ======================================================================== audit content and determinism


def test_audit_event_has_identifiers_and_no_values():
    engine, audit = make()
    protect(engine, RoleCode.SUPPORT)
    protect(engine, RoleCode.SUPPORT, req(views={"phone": "none"}, fields=("phone",)))
    engine.protect_many(who(RoleCode.FRAUD), req(), [CUSTOMER, CUSTOMER])
    first, denied, batch = audit.events
    assert first == {
        "event_type": AuditEventType.DATA_ACCESS, "outcome": AuditOutcome.SUCCESS, "request": None,
        "actor_user_id": 7, "actor_role": "support", "reason": "partially_denied",
        "resource": "customers", "operation": "read", "record_id": "17",
    }  # fmt: skip
    assert denied["outcome"] is AuditOutcome.DENIED and denied["reason"] == "all_fields_denied"
    assert batch["record_id"] is None and batch["actor_role"] == "fraud"
    blob = str(audit.events)
    for raw in RAW_VALUES + ["example.com", "CUS-1017"]:
        assert raw not in blob


def test_protect_many_masks_each_record_with_one_audit_event():
    engine, audit = make()
    other = {**CUSTOMER, "full_name": "Anita Desai", "phone": "+91 90000 11111"}
    res = engine.protect_many(who(RoleCode.SUPPORT), req(fields=("full_name", "phone")), [CUSTOMER, other])
    assert res.records == [
        {"full_name": "R" + MASK + " K" + MASK, "phone": FULL_MASK + "3210"},
        {"full_name": "A" + MASK + " D" + MASK, "phone": FULL_MASK + "1111"},
    ]
    assert len(audit.events) == 1


def test_evaluate_is_deterministic_and_has_no_side_effects():
    engine, audit = make()
    decisions = {engine.evaluate(who(role), req()) for role in RoleCode for _ in range(3)}
    assert len(decisions) == len(RoleCode)
    assert audit.events == []


def test_returned_records_never_contain_unauthorised_plaintext_for_any_role():
    engine, _ = make()
    for role in RoleCode:
        out = str(protect(engine, role).records)
        for raw in ("4111111111111234", "123456789012", "ravi.kumar", "98765 43210", "Ravi Kumar"):
            assert raw not in out, (role, raw)


def test_denied_fields_are_absent_not_masked():
    engine, _ = make()
    out = protect(engine, RoleCode.ANALYST).records[0]
    assert not {"full_name", "email", "phone", "account_number", "card_number"} & set(out)


def test_strategy_is_reported_per_field():
    engine, _ = make()
    d = engine.evaluate(who(RoleCode.SUPPORT), req())
    assert d.field("phone").strategy is S.PHONE and d.field("phone").reveal_last == 4
    assert d.field("balance").strategy is None and not d.field("balance").allowed
    assert d.allowed_fields == ("customer_ref", "full_name", "phone", "email", "account_number", "card_number")
