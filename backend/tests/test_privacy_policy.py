"""Policy rule validation, conflict resolution and the field catalog (Task 02). No database."""

from __future__ import annotations

import pytest

from app.db.base import Base, Sensitivity
from app.models.enums import MaskingStrategy as S, PolicyEffect, PrivacyOperation
from app.privacy.catalog import CATALOG, KIND_STRATEGIES, FieldKind
from app.privacy.errors import PolicyValidationError
from app.privacy.policy import PolicyRule, parse_rule, resolve

ALLOW_EMAIL = {"role": "support", "resource": "customers", "field": "email", "operation": "read",
               "effect": "allow", "strategy": "email", "reveal_first": 1}  # fmt: skip


def rule(**over):  # noqa: ANN003, ANN201
    return {**ALLOW_EMAIL, **over}


# ------------------------------------------------------------------ catalog


APP_RESOURCES = {r: f for r, f in CATALOG.items() if not r.startswith("src_")}  # Task 09: src_* are not ORM models


def test_catalog_matches_the_models():
    for resource, fields in APP_RESOURCES.items():
        table = Base.metadata.tables[resource]
        assert set(fields) == {c.name for c in table.c} - {"created_at", "updated_at"}, resource


def test_every_classified_column_of_a_business_table_is_in_the_catalog():
    for resource in APP_RESOURCES:
        for col in Base.metadata.tables[resource].c:
            if "pii" in col.info:
                assert CATALOG[resource][col.name].sensitivity == Sensitivity(col.info["pii"])


def test_source_datasets_are_classified_and_never_shadow_application_resources():
    from app.privacy.source_catalog import SOURCE_TABLES, field_of

    assert {r for r in CATALOG if r.startswith("src_")} == {f"src_{t}" for t in SOURCE_TABLES}
    # same table names as some application resources (customers, accounts, ...), kept apart by the src_ namespace
    assert all(not r.startswith("src_") and r in Base.metadata.tables for r in APP_RESOURCES)
    for name, table in SOURCE_TABLES.items():
        assert set(CATALOG[f"src_{name}"]) == {field_of(c) for c in table.columns}
    sensitive = {("customers", "cust_nm"), ("customers", "mob_no"), ("kyc_records", "aadhaar_no"), ("kyc_records", "pan_no"),
                 ("international_customers", "ssn"), ("cards", "card_no"), ("accounts", "account_no")}  # fmt: skip
    for table, field in sensitive:
        assert CATALOG[f"src_{table}"][field].sensitivity == Sensitivity.HIGH, (table, field)


def test_staff_and_security_tables_are_not_resources():
    assert not {"users", "roles", "auth_sessions", "login_attempts", "audit_events", "privacy_policy_rules"} & set(CATALOG)


def test_every_kind_allows_the_opaque_strategies_and_free_text_never_partial():
    for kind, strategies in KIND_STRATEGIES.items():
        assert {S.NONE, S.FULL, S.REDACT} <= strategies, kind
    # Task 03 added SANITIZE (detected identifiers replaced); free text is still never PARTIAL.
    assert KIND_STRATEGIES[FieldKind.FREE_TEXT] == {S.NONE, S.FULL, S.REDACT, S.SANITIZE}
    assert S.PARTIAL not in KIND_STRATEGIES[FieldKind.FREE_TEXT]
    assert {k for k, s in KIND_STRATEGIES.items() if S.SANITIZE in s} == {FieldKind.TEXT, FieldKind.FREE_TEXT}
    assert CATALOG["crm_notes"]["note_text"].kind is FieldKind.FREE_TEXT


# ------------------------------------------------------------------ valid rules


@pytest.mark.parametrize(
    "data",
    [
        ALLOW_EMAIL,
        rule(effect="deny", strategy=None, reveal_first=None),
        rule(field="phone", strategy="phone", reveal_first=None, reveal_last=4),
        rule(field="account_number", strategy="account", reveal_first=None, reveal_last=4, operation="export"),
        rule(field="full_name", strategy="name", reveal_first=1),
        rule(field="customer_ref", strategy="partial", reveal_first=2, reveal_last=2),
        rule(resource="transactions", field="amount", strategy="none", reveal_first=None, operation="export"),
        rule(field="segment", strategy="none", reveal_first=None, operation="export"),  # not personal data
        rule(field="email", strategy="none", reveal_first=None),  # unmasked READ needs an explicit rule
        rule(role="admin", resource="crm_notes", field="note_text", strategy="redact", reveal_first=None),
    ],
)
def test_valid_rules(data):
    r = parse_rule(data)
    assert isinstance(r, PolicyRule) and r.effect in PolicyEffect and r.operation in PrivacyOperation


def test_parse_rule_accepts_an_already_validated_rule():
    r = parse_rule(ALLOW_EMAIL)
    assert parse_rule(r) is r


# ------------------------------------------------------------------ invalid rules


@pytest.mark.parametrize(
    ("data", "where"),
    [
        (rule(role="superadmin"), "role"),
        (rule(role="dba"), "role"),  # retired role
        (rule(role="compliance"), "role"),
        (rule(role="Admin"), "role"),
        (rule(role=None), "role"),
        (rule(operation="delete"), "operation"),
        (rule(operation="READ"), "operation"),
        (rule(effect="maybe"), "effect"),
        (rule(strategy="hash"), "strategy"),
        (rule(strategy="tokenise"), "strategy"),
        (rule(resource="Customers"), "resource"),
        (rule(resource="customers; DROP TABLE users"), "resource"),
        (rule(resource="customers' OR '1'='1"), "resource"),
        (rule(resource=""), "resource"),
        (rule(resource="c" * 65), "resource"),
        (rule(field="e-mail"), "field"),
        (rule(field="*"), "field"),  # no wildcards
        (rule(resource="users", field="email"), "catalog"),
        (rule(field="password_hash"), "catalog"),
        (rule(field="ssn"), "catalog"),
        (rule(reveal_first="1"), "reveal_first"),
        (rule(reveal_first=True), "reveal_first"),
        (rule(reveal_first=1.0), "reveal_first"),
        (rule(extra="x"), "extra"),
        (rule(user_id=1), "user_id"),
    ],
)
def test_malformed_rules_rejected(data, where):
    with pytest.raises(PolicyValidationError):
        parse_rule(data)


@pytest.mark.parametrize(
    "data",
    [
        rule(effect="deny"),  # deny with a strategy
        rule(effect="deny", strategy=None),  # deny with reveal counts
        rule(strategy=None, reveal_first=None),  # allow without strategy
        rule(strategy="phone"),  # EMAIL field with PHONE strategy
        rule(field="balance", strategy="partial", reveal_first=1),  # number field, partial
        rule(field="note_text", resource="crm_notes", strategy="partial", reveal_first=1),  # free text, partial
        rule(field="full_name", strategy="email", reveal_first=None),
        rule(strategy="email", reveal_first=2),  # too many characters
        rule(field="phone", strategy="phone", reveal_first=None, reveal_last=5),
        rule(field="account_number", strategy="account", reveal_first=None, reveal_last=8),
        rule(field="customer_ref", strategy="partial", reveal_first=3, reveal_last=3),
        rule(field="customer_ref", strategy="partial", reveal_first=None),  # partial with nothing to reveal
        rule(field="full_name", strategy="name", reveal_first=None),
        rule(strategy="full", reveal_first=1),
        rule(strategy="none", reveal_first=None, operation="export"),  # unmasked export of PII (medium)
        rule(field="account_number", strategy="none", reveal_first=None, operation="export"),  # high
        rule(field="balance", strategy="none", reveal_first=None, operation="export"),  # low is still personal data
        rule(field="note_text", resource="crm_notes", strategy="none", reveal_first=None, operation="export"),
    ],
)
def test_unsafe_or_inconsistent_rules_rejected(data):
    with pytest.raises(PolicyValidationError):
        parse_rule(data)


@pytest.mark.parametrize("data", [None, 42, "role=admin", ["role", "admin"]])
def test_non_mapping_rejected(data):
    with pytest.raises(PolicyValidationError):
        parse_rule(data)


def test_validation_errors_do_not_echo_submitted_values():
    marker = "sensitive-marker-9431"
    for bad in (rule(role=marker), rule(resource=marker), rule(strategy=marker), rule(**{marker: 1})):
        with pytest.raises(PolicyValidationError) as exc:
            parse_rule(bad)
        assert marker not in str(exc.value) or bad.get(marker) == 1  # an extra *key* name may be named
        assert exc.value.problems


def test_validation_error_does_not_echo_values_of_extra_keys():
    with pytest.raises(PolicyValidationError) as exc:
        parse_rule(rule(note="customer phone 9876543210"))
    assert "9876543210" not in str(exc.value)


# ------------------------------------------------------------------ conflict resolution


def r(**over):  # noqa: ANN003, ANN201
    return parse_rule(rule(**over))


def test_single_rule_resolves_to_itself():
    res = resolve([r()])
    assert (res.effect, res.strategy, res.reveal_first, res.conflict) == (PolicyEffect.ALLOW, S.EMAIL, 1, False)


def test_deny_overrides_allow_in_any_order():
    deny = r(effect="deny", strategy=None, reveal_first=None)
    for rules in ([r(), deny], [deny, r()], [r(strategy="none", reveal_first=None), deny, r()]):
        res = resolve(rules)
        assert res.effect is PolicyEffect.DENY and res.strategy is None and res.conflict


def test_identical_duplicates_are_not_a_conflict():
    res = resolve([r(), r(), r()])
    assert res.strategy is S.EMAIL and res.reveal_first == 1 and not res.conflict


def test_differing_allows_resolve_to_full_mask():
    res = resolve([r(strategy="none", reveal_first=None), r()])
    assert (res.effect, res.strategy, res.reveal_first, res.reveal_last, res.conflict) == (PolicyEffect.ALLOW, S.FULL, None, None, True)
    res = resolve([r(reveal_first=0), r(reveal_first=1)])
    assert res.strategy is S.FULL


def test_differing_allows_with_a_redaction_resolve_to_redact():
    res = resolve([r(strategy="none", reveal_first=None), r(strategy="redact", reveal_first=None), r()])
    assert res.strategy is S.REDACT and res.conflict


def test_resolution_is_order_independent():
    rules = [r(strategy="none", reveal_first=None), r(), r(strategy="full", reveal_first=None)]
    assert len({resolve(p) for p in (rules, rules[::-1], rules[1:] + rules[:1])}) == 1


def test_resolve_requires_rules():
    with pytest.raises(ValueError):
        resolve([])
