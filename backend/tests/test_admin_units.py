"""Admin API contracts that need no database (Task 04): route protection, strict schemas, validators."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.routes.admin_datasets import _media
from app.auth.dependencies import require_csrf
from app.auth.permissions import Permission, permissions_for
from app.main import create_app
from app.models.enums import RoleCode
from app.schemas.admin import AuditQuery, PolicyCreate, PolicyUpdate, UploadQuery, UserCreate, UserUpdate
from app.services.admin_errors import InvalidInput
from app.services.monitoring import UNAVAILABLE, expected_revision
from app.services.policy_admin import InvalidPolicy, _check_description, _validate, role_reaches
from app.services.user_admin import _clean_name
from app.services.user_admin import like_escape as _like_escape
from tests.conftest import HEAD_REVISION, test_settings
from tests.test_auth_units import _dependency_calls, all_api_routes

ADMIN_MANAGE = {Permission.DATASETS_MANAGE, Permission.POLICIES_MANAGE, Permission.USERS_MANAGE}


def test_only_the_administrator_holds_the_new_permissions():
    for role in RoleCode:
        held = ADMIN_MANAGE & permissions_for(role.value)
        assert held == (ADMIN_MANAGE if role is RoleCode.ADMIN else set()), role


def test_every_state_changing_admin_route_requires_csrf():
    app = create_app(test_settings())
    unsafe = [(m, r) for r in all_api_routes(app) if r.path.startswith("/api/v1/admin/") for m in r.methods - {"GET", "HEAD"}]
    assert len(unsafe) == 15  # Task 04: 10; Task 05: support-tasks, access-approval decision and revoke; Task 08: fraud-cases POST + PATCH
    missing = [f"{m} {r.path}" for m, r in unsafe if require_csrf not in _dependency_calls(r.dependant)]
    assert missing == []


def test_admin_validation_errors_never_echo_the_submitted_body():
    # FastAPI's default 422 body includes the rejected input; on /api/v1/admin it must not (passwords).
    app = create_app(test_settings())

    @app.post("/api/v1/admin/_probe")
    def probe(body: UserCreate) -> None:  # noqa: ARG001
        return None

    secret = "Sup3r-secret-passphrase-" * 12
    with TestClient(app) as client:
        r = client.post("/api/v1/admin/_probe", json={"email": "a@b.test", "full_name": "A", "role": "support", "password": secret})
    assert r.status_code == 422 and r.json()["code"] == "invalid_request"
    assert "Sup3r-secret" not in r.text and "a@b.test" not in r.text


# ======================================================================== strict schemas


@pytest.mark.parametrize(
    "body",
    [
        {"role": "support", "resource": "customers", "field": "email", "operation": "read", "effect": "allow", "strategy": "email", "actor_role": "admin"},
        {"role": "superuser", "resource": "customers", "field": "email", "operation": "read", "effect": "deny"},
        {"role": "support", "resource": "Customers; DROP", "field": "email", "operation": "read", "effect": "deny"},
        {"role": "support", "resource": "customers", "field": "email", "operation": "read", "effect": "allow", "strategy": "email", "reveal_first": 5},
        {"role": "support", "resource": "customers", "field": "email", "operation": "read", "effect": "allow", "strategy": "email", "reveal_first": "1"},
    ],
)  # fmt: skip
def test_policy_create_rejects_unknown_members_roles_identifiers_and_loose_types(body):
    with pytest.raises(ValidationError):
        PolicyCreate.model_validate(body)


def test_policy_update_cannot_change_the_key_and_needs_a_change():
    for body in ({"role": "admin"}, {"field": "phone"}, {}, {"effect": None}):
        with pytest.raises(ValidationError):
            PolicyUpdate.model_validate(body)
    assert PolicyUpdate.model_validate({"strategy": None}).model_fields_set == {"strategy"}


def test_user_schemas_reject_client_supplied_privileges():
    base = {"email": "a@b.test", "full_name": "A", "role": "support"}
    for extra in ({"password_hash": "$argon2id$x"}, {"is_admin": True}, {"permissions": ["audit:read"]}, {"role": "dba"}):
        with pytest.raises(ValidationError):
            UserCreate.model_validate(base | extra)
    for body in ({}, {"is_active": "yes"}, {"role": None}, {"email": "x@y.test"}):
        with pytest.raises(ValidationError):
            UserUpdate.model_validate(body)


def test_validation_errors_do_not_contain_the_submitted_password():
    secret = "correct horse " * 30  # longer than the maximum
    with pytest.raises(ValidationError) as exc:
        UserCreate.model_validate({"email": "a@b.test", "full_name": "A", "role": "support", "password": secret})
    assert secret not in str(exc.value) and "correct horse" not in str(exc.value)


@pytest.mark.parametrize("name", ["../../etc/passwd.csv", "data.xls", "data.xlsm", "a" * 130 + ".csv", "C:\\x.csv", ".hidden.csv"])
def test_upload_filename_must_be_a_plain_csv_or_xlsx_basename(name):
    with pytest.raises(ValidationError):
        UploadQuery.model_validate({"resource": "customers", "display_name": "Q4", "filename": name})
    for ok in ("data.csv", "Customers (B1).CSV", "book.xlsx"):  # Task 10: Excel workbooks too
        assert UploadQuery.model_validate({"resource": "customers", "display_name": "Q4", "filename": ok}).filename == ok


def test_upload_target_must_be_an_allowlisted_table():
    for resource in ("users", "auth_sessions", "privacy_policy_rules", "datasets", "customers2", "src_users", "legacy_20261030_171628_customers"):
        with pytest.raises(ValidationError):
            UploadQuery.model_validate({"resource": resource, "display_name": "x"})
    for resource in ("auto", "pii_review", "src_customers", "src_loan_applications"):  # Task 10 targets
        assert UploadQuery.model_validate({"resource": resource, "display_name": "x"}).resource == resource
    with pytest.raises(ValidationError):
        UploadQuery.model_validate({"resource": "customers", "display_name": "bad\u202ename"})


def test_audit_query_date_range_is_validated_and_normalised_to_utc():
    with pytest.raises(ValidationError):
        AuditQuery.model_validate({"since": "2026-10-02T00:00:00", "until": "2026-10-01T00:00:00"})
    with pytest.raises(ValidationError):
        AuditQuery.model_validate({"since": "2024-01-01T00:00:00", "until": "2026-01-01T00:00:00"})
    with pytest.raises(ValidationError):
        AuditQuery.model_validate({"event_type": "made_up"})
    q = AuditQuery.model_validate({"since": "2026-10-01T05:30:00+05:30"})
    assert q.since == datetime(2026, 10, 1, 0, 0, 0)


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.mark.parametrize(
    ("header", "media"),
    [("text/csv", "csv"), ("text/csv; charset=utf-8", "csv"), ("application/csv", "csv"), ('text/csv; charset="UTF-8"', "csv"),
     (XLSX, "xlsx"), (XLSX.upper(), "xlsx"),  # Task 10: Excel workbooks
     ("text/csv; charset=latin-1", None), ("application/json", None), ("multipart/form-data; boundary=x", None), ("", None),
     ("application/vnd.ms-excel", None), ("application/vnd.ms-excel.sheet.macroEnabled.12", None)],
)  # fmt: skip
def test_upload_media_type(header, media):
    assert _media(header) == media


# ======================================================================== policy validation


def test_role_reaches_follows_permissions_and_record_scopes():
    assert role_reaches("support", "customers") and role_reaches("analyst", "loans")
    assert not role_reaches("analyst", "kyc_documents")  # no permission
    # Task 07: the administrator has dataset gates for oversight (fields still need explicit admin rules).
    assert role_reaches("admin", "transactions") and role_reaches("admin", "fraud_alerts")
    assert not role_reaches("support", "loans") and not role_reaches("support", "fraud_alerts")  # no permission
    assert not role_reaches("superuser", "customers")


def _rule(**kw):  # noqa: ANN003, ANN202
    base = {"role_code": "support", "resource": "customers", "field_name": "email", "operation": "read",
            "effect": "allow", "strategy": "email", "reveal_first": 1, "reveal_last": None}  # fmt: skip
    return base | kw


@pytest.mark.parametrize(
    "rule",
    [
        _rule(field_name="password_hash"),  # not a catalog field
        _rule(resource="users", field_name="email"),  # not an approved dataset
        _rule(field_name="balance", strategy="email", reveal_first=None),  # strategy not valid for the field kind
        _rule(effect="deny"),  # deny with a strategy
        _rule(strategy=None, reveal_first=None),  # allow without a strategy
        _rule(strategy="phone", field_name="phone", reveal_first=None, reveal_last=5),  # reveal above the limit
        _rule(operation="export", strategy="none", reveal_first=None),  # unmasked export of personal data
        _rule(role_code="analyst", resource="kyc_documents", field_name="document_number", strategy="account",
              reveal_first=None, reveal_last=4),  # role cannot reach the dataset
    ],
)  # fmt: skip
def test_invalid_or_inert_rules_are_refused(rule):
    with pytest.raises(InvalidPolicy):
        _validate(rule)


def test_deny_rules_are_accepted_even_where_the_role_has_no_access():
    _validate(_rule(role_code="analyst", resource="kyc_documents", field_name="document_number", effect="deny",
                    strategy=None, reveal_first=None))  # fmt: skip


def test_description_must_describe_the_rule_not_hold_data():
    assert _check_description("  Support needs the domain only  ") == "Support needs the domain only"
    assert _check_description("   ") is None
    for bad in ("For ravi.kumar@example.test", "call +91 98765 43210", "PAN ABCPE1234F", "zero\u200bwidth"):
        with pytest.raises(InvalidPolicy):
            _check_description(bad)


# ======================================================================== users and monitoring helpers


def test_search_wildcards_are_escaped_and_names_are_plain_text():
    assert _like_escape("100%_a\\b") == "100\\%\\_a\\\\b"
    assert _clean_name("  Ravi Kumar ") == "Ravi Kumar"
    for bad in ("", "   ", "x" * 151, "Ravi\x00", "Ravi\u202e"):
        with pytest.raises(InvalidInput):
            _clean_name(bad)


def test_monitoring_declares_unimplemented_metrics_instead_of_inventing_them():
    assert {m["metric"] for m in UNAVAILABLE} >= {"security_incidents", "emergency_unmask_approvals"}
    assert all(m["reason"] == "not_implemented" for m in UNAVAILABLE)
    assert expected_revision() == HEAD_REVISION
