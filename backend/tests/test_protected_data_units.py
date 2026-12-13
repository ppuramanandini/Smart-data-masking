"""Protected-data service, data routes and demo policies: checks that need no database (Task 03)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import current_session
from app.auth.permissions import ROLE_PERMISSIONS
from app.db.base import Sensitivity
from app.main import create_app
from app.models.enums import MaskingStrategy, PrivacyOperation, RoleCode
from app.privacy import Principal, StaticPolicyRepository
from app.privacy.catalog import CATALOG
from app.privacy.demo_policies import DEMO_POLICY, DESCRIPTION, DemoRefused, demo_rules, load_demo_policies
from app.privacy.engine import PrivacyEngine
from app.privacy.policy import parse_rule
from app.schemas import data as schemas
from app.services.protected_data import (
    MAX_LIMIT,
    RESOURCES,
    AccessDenied,
    InvalidQuery,
    ProtectedDataService,
    ProtectionUnavailable,
)
from tests.conftest import test_settings
from tests.test_auth_units import _dependency_calls, all_api_routes
from tests.test_privacy_engine import RecordingAudit

OUT_MODELS = {
    "customers": schemas.CustomerOut, "transactions": schemas.TransactionOut, "support_tickets": schemas.SupportTicketOut,
    "loans": schemas.LoanOut, "kyc_documents": schemas.KycDocumentOut, "crm_notes": schemas.CrmNoteOut,
    "accounts": schemas.AccountOut, "fraud_alerts": schemas.FraudAlertOut,  # Task 07
}  # fmt: skip
DATA_PATHS = {
    "customers": "/api/v1/customers", "transactions": "/api/v1/transactions", "support_tickets": "/api/v1/support-tickets",
    "loans": "/api/v1/loans", "kyc_documents": "/api/v1/kyc-documents", "crm_notes": "/api/v1/crm-notes",
    "accounts": "/api/v1/accounts", "fraud_alerts": "/api/v1/fraud-alerts",  # Task 07
}  # fmt: skip


# ---------------------------------------------------------------------------------------- invariants


APP_CATALOG = sorted(r for r in CATALOG if not r.startswith("src_"))  # Task 09: src_* are served by SourceDataService


def test_every_catalog_resource_has_a_spec_and_no_more():
    assert set(RESOURCES) == set(APP_CATALOG) == set(OUT_MODELS)


@pytest.mark.parametrize("resource", APP_CATALOG)
def test_response_schema_is_exactly_the_catalog_fields(resource):  # noqa: ANN001
    model = OUT_MODELS[resource]
    assert set(model.model_fields) == set(CATALOG[resource])
    assert model.model_config["extra"] == "forbid"
    assert all(not f.is_required() for f in model.model_fields.values())  # denied fields can be omitted


@pytest.mark.parametrize("resource", sorted(RESOURCES))
def test_record_scopes_exist_exactly_for_roles_with_the_permission(resource):  # noqa: ANN001
    spec = RESOURCES[resource]
    with_permission = {r for r, perms in ROLE_PERMISSIONS.items() if spec.read_permission in perms}
    assert set(spec.scopes) == with_permission


@pytest.mark.parametrize("resource", sorted(RESOURCES))
def test_filters_are_catalog_columns_and_never_free_text_or_identifiers(resource):  # noqa: ANN001
    spec = RESOURCES[resource]
    assert spec.filters <= set(CATALOG[resource])
    for f in spec.filters:
        assert CATALOG[resource][f].sensitivity is None, f  # never filter on personal data


def test_query_models_forbid_unknown_parameters_and_bound_pagination():
    for model in (schemas.CustomerQuery, schemas.TransactionQuery, schemas.SupportTicketQuery, schemas.LoanQuery,
                  schemas.KycDocumentQuery, schemas.CrmNoteQuery, schemas.NoQuery):  # fmt: skip
        assert model.model_config["extra"] == "forbid"
    limit = schemas.PageQuery.model_fields["limit"]
    assert {m.__class__.__name__: getattr(m, "le", getattr(m, "ge", None)) for m in limit.metadata} == {"Ge": 1, "Le": MAX_LIMIT}
    for resource, model in (("customers", schemas.CustomerQuery), ("transactions", schemas.TransactionQuery),
                            ("support_tickets", schemas.SupportTicketQuery), ("loans", schemas.LoanQuery),
                            ("kyc_documents", schemas.KycDocumentQuery), ("crm_notes", schemas.CrmNoteQuery)):  # fmt: skip
        assert set(model.model_fields) - {"limit", "offset"} == RESOURCES[resource].filters


# ---------------------------------------------------------------------------------------- routes


def _data_routes(app):  # noqa: ANN001, ANN202
    return [r for r in all_api_routes(app) if r.path.startswith(tuple(DATA_PATHS.values()))]


def test_data_routes_are_get_only_and_each_requires_its_permission():
    app = create_app(test_settings())
    routes = _data_routes(app)
    assert len(routes) == 16  # 6 datasets x 2 routes; Task 07: accounts, fraud alerts
    for route in routes:
        assert route.methods == {"GET"}, route.path
        resource = next(k for k, p in DATA_PATHS.items() if route.path in (p, p + "/{record_id}"))
        calls = _dependency_calls(route.dependant)
        perms = {getattr(c, "required_permission", None) for c in calls} - {None}
        assert current_session in calls and perms == {RESOURCES[resource].read_permission}, route.path


def test_no_other_route_reads_business_tables():
    """Guard: only the data router may depend on the protected-data service."""
    from app.api.deps import get_protected_data

    app = create_app(test_settings())
    users = {r.path for r in all_api_routes(app) if get_protected_data in _dependency_calls(r.dependant)}
    assert users == {p for p in DATA_PATHS.values()} | {p + "/{record_id}" for p in DATA_PATHS.values()}


def test_no_unmask_export_or_write_route_exists():
    # Task 06 adds the analyst's CSV/Excel export: it is the ONLY export route, it lives under /api/v1/analyst, needs
    # analyst:export and CSRF, and every exported field still needs an EXPORT policy rule (tests/mysql/test_mysql_analyst.py).
    # There is still no unmask route, and the business-data paths stay read-only.
    from app.auth.dependencies import require_csrf
    from app.auth.permissions import Permission
    from tests.test_auth_units import _dependency_calls

    app = create_app(test_settings())
    exports = []
    for route in all_api_routes(app):
        assert "unmask" not in route.path
        if "export" in route.path:
            assert route.path.startswith("/api/v1/analyst/")
            if route.methods == {"GET"}:  # the export history list: metadata only (format, status, row count)
                assert route.path == "/api/v1/analyst/exports"
                continue
            exports.append(route.path)
            calls = _dependency_calls(route.dependant)
            assert route.methods == {"POST"}
            assert require_csrf in calls and Permission.ANALYST_EXPORT in {getattr(c, "required_permission", None) for c in calls}
        if route.path.startswith(tuple(DATA_PATHS.values())):
            assert route.methods == {"GET"}
    assert exports == ["/api/v1/analyst/queries/history/{run_id}/export"]


def test_validation_errors_on_data_paths_are_safe_but_other_paths_unchanged():
    c = TestClient(create_app(test_settings()))
    # Login (not a data path) keeps FastAPI's default 422 body.
    r = c.post("/api/v1/auth/login", json={"email": "x"})
    assert r.status_code == 422 and isinstance(r.json()["detail"], list)


# ---------------------------------------------------------------------------------------- service (no DB reached)


def _service(rules=()):  # noqa: ANN001, ANN202
    audit = RecordingAudit()

    def no_db():  # noqa: ANN202
        raise AssertionError("the database must not be reached")

    return ProtectedDataService(no_db, PrivacyEngine(StaticPolicyRepository(rules), audit), audit), audit


@pytest.mark.parametrize("resource", ["users", "auth_sessions", "privacy_policy_rules", "customers; DROP TABLE x", "", None])
def test_unknown_resource_is_denied_and_audited(resource):  # noqa: ANN001
    svc, audit = _service()
    with pytest.raises(AccessDenied) as exc:
        svc.list(Principal(1, "admin"), resource)
    assert exc.value.reason == "unknown_resource" and audit.events[-1]["reason"] == "unknown_resource"


def test_missing_permission_is_denied_before_any_query():
    svc, audit = _service()
    with pytest.raises(AccessDenied) as exc:
        svc.list(Principal(1, "analyst"), "crm_notes")
    assert exc.value.reason == "missing_permission" and audit.events[-1]["outcome"].value == "denied"


@pytest.mark.parametrize("role", ["compliance", "dba", "", "ADMIN", "superuser"])
def test_unknown_role_is_denied(role):  # noqa: ANN001
    svc, _ = _service()
    with pytest.raises(AccessDenied):
        svc.list(Principal(1, role), "customers")


def test_export_is_never_inferred_from_read():
    svc, audit = _service()
    with pytest.raises(AccessDenied) as exc:
        svc.list(Principal(1, "support"), "customers", operation=PrivacyOperation.EXPORT.value)
    assert exc.value.reason == "operation_not_permitted" and audit.events[-1]["operation"] == "export"


@pytest.mark.parametrize("kwargs", [{"limit": 0}, {"limit": MAX_LIMIT + 1}, {"offset": -1}, {"offset": 10_001},
                                    {"limit": "10"}, {"limit": True}, {"filters": {"full_name": "x"}},
                                    {"filters": {"id": 1}}, {"filters": {"1=1 OR id": 1}}])  # fmt: skip
def test_invalid_page_or_filter_is_rejected_before_any_query(kwargs):  # noqa: ANN001
    svc, _ = _service()
    with pytest.raises(InvalidQuery):
        svc.list(Principal(1, "support"), "customers", **kwargs)


@pytest.mark.parametrize("record_id", [0, -1, 2**63, "1", 1.0, True])
def test_invalid_record_id_is_rejected(record_id):  # noqa: ANN001
    svc, _ = _service()
    with pytest.raises(InvalidQuery):
        svc.get(Principal(1, "support"), "customers", record_id)


def test_audit_failure_on_denial_is_reported_as_unavailable():
    svc, audit = _service()
    audit.fail = True
    with pytest.raises(ProtectionUnavailable):
        svc.list(Principal(1, "analyst"), "crm_notes")


# ---------------------------------------------------------------------------------------- demo policies


def test_demo_rules_all_validate_and_are_read_only():
    rules = [parse_rule(r) for r in demo_rules()]
    assert rules and all(r.operation is PrivacyOperation.READ for r in rules)
    keys = [(r.role, r.resource, r.field) for r in rules]
    assert len(keys) == len(set(keys))


def test_demo_rules_only_for_roles_with_permission_and_cover_every_field():
    for resource, roles in DEMO_POLICY.items():
        spec = RESOURCES[resource]
        for role, fields in roles.items():
            assert spec.read_permission in ROLE_PERMISSIONS[role] and role in spec.scopes, (role, resource)
            assert set(fields) == set(CATALOG[resource]), (role, resource)


def test_demo_rules_never_unmask_high_sensitivity_or_free_text():
    for r in map(parse_rule, demo_rules()):
        spec = CATALOG[r.resource][r.field]
        if spec.sensitivity is Sensitivity.HIGH or spec.kind.value == "free_text":
            assert r.strategy is not MaskingStrategy.NONE, (r.role, r.resource, r.field)


def test_demo_rules_do_not_give_any_role_every_resource():
    roles_per_resource = {res: set(roles) for res, roles in DEMO_POLICY.items()}
    for role in RoleCode:
        assert {res for res, roles in roles_per_resource.items() if role in roles} != set(CATALOG), role


def test_demo_loader_refuses_production_without_touching_the_database():
    class NoEngine:
        def begin(self):  # noqa: ANN201
            raise AssertionError("must not connect")

    settings = test_settings().model_copy(update={"app_env": "production"})
    with pytest.raises(DemoRefused) as exc:
        load_demo_policies(NoEngine(), settings)  # type: ignore[arg-type]
    assert exc.value.exit_code == 2
    assert DESCRIPTION.startswith("DEMO policy")
