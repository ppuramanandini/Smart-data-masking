"""/api/v1/admin/policies: privacy policy administration (Administrator only).

Rules are validated by the same function the privacy engine applies when it loads them, persisted in
``privacy_policy_rules`` and effective on the next request (no restart). There is no delete: deactivate
a rule instead. Default deny is unchanged: a field without an active ALLOW rule is never returned.
Nothing here, and nothing a client or the AI layer sends, can bypass the engine's decision at read time.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request, status

from app.api.deps import admin_api_error, get_policy_admin
from app.auth.dependencies import require_csrf, require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.privacy import Principal
from app.schemas.admin import MAX_ID, PolicyCatalogOut, PolicyCreate, PolicyOut, PolicyPage, PolicyQuery, PolicyUpdate
from app.services.admin_errors import AdminError
from app.services.policy_admin import PolicyAdminService

router = APIRouter(prefix="/api/v1/admin", tags=["admin: policies"])
RuleId = Annotated[int, Path(ge=1, le=MAX_ID)]
MANAGE = Permission.POLICIES_MANAGE
ERRORS = {
    401: {"description": "Not signed in"},
    403: {"description": "Not an administrator, or CSRF / Origin check failed"},
    404: {"description": "No such rule"},
    409: {"description": "A rule for the same role, dataset, field and operation exists (ref_id names it)"},
    422: {"description": "Invalid rule (unknown dataset/field, strategy not allowed for the field, unsafe export, ...)"},
    503: {"description": "Database unavailable; nothing was changed"},
}


def _enum_values(q: PolicyQuery) -> dict[str, object]:
    return {k: getattr(v, "value", v) for k, v in q.model_dump(exclude={"limit", "offset"}).items()}


@router.get("/policies/catalog", response_model=PolicyCatalogOut)
def policy_catalog(_: SessionContext = Depends(require_permission(MANAGE))) -> PolicyCatalogOut:
    """Everything a rule may refer to: roles, operations, effects, strategies (with reveal limits) and each
    dataset's fields with their kind, classification and permitted strategies."""
    return PolicyCatalogOut.model_validate(PolicyAdminService.catalog())


@router.get("/policies", response_model=PolicyPage)
def list_policies(
    q: Annotated[PolicyQuery, Query()],
    _: SessionContext = Depends(require_permission(MANAGE)),
    policies: PolicyAdminService = Depends(get_policy_admin),
) -> PolicyPage:
    items, more = policies.list(filters=_enum_values(q), limit=q.limit, offset=q.offset)
    return PolicyPage(items=[PolicyOut(**r) for r in items], limit=q.limit, offset=q.offset, has_more=more)


@router.post("/policies", response_model=PolicyOut, status_code=status.HTTP_201_CREATED, responses=ERRORS)
def create_policy(
    body: PolicyCreate,
    request: Request,
    ctx: SessionContext = Depends(require_permission(MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    policies: PolicyAdminService = Depends(get_policy_admin),
) -> PolicyOut:
    data = {k: getattr(v, "value", v) for k, v in body.model_dump().items()}
    try:
        return PolicyOut(**policies.create(Principal.from_session(ctx), data, request))
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.get("/policies/{rule_id}", response_model=PolicyOut, responses=ERRORS)
def get_policy(
    rule_id: RuleId,
    _: SessionContext = Depends(require_permission(MANAGE)),
    policies: PolicyAdminService = Depends(get_policy_admin),
) -> PolicyOut:
    try:
        return PolicyOut(**policies.get(rule_id))
    except AdminError as exc:
        raise admin_api_error(exc) from None


@router.patch("/policies/{rule_id}", response_model=PolicyOut, responses=ERRORS)
def update_policy(
    rule_id: RuleId,
    body: PolicyUpdate,
    request: Request,
    ctx: SessionContext = Depends(require_permission(MANAGE)),
    _csrf: SessionContext = Depends(require_csrf),
    policies: PolicyAdminService = Depends(get_policy_admin),
) -> PolicyOut:
    """Change the decision (effect, strategy, reveal counts) or description. The key cannot change."""
    changes = {k: getattr(v, "value", v) for k, v in body.model_dump(exclude_unset=True).items()}
    try:
        return PolicyOut(**policies.update(Principal.from_session(ctx), rule_id, changes, request))
    except AdminError as exc:
        raise admin_api_error(exc) from None


def _set_active(active: bool):  # noqa: ANN202
    def endpoint(
        rule_id: RuleId,
        request: Request,
        ctx: SessionContext = Depends(require_permission(MANAGE)),
        _csrf: SessionContext = Depends(require_csrf),
        policies: PolicyAdminService = Depends(get_policy_admin),
    ) -> PolicyOut:
        try:
            return PolicyOut(**policies.set_active(Principal.from_session(ctx), rule_id, active, request))
        except AdminError as exc:
            raise admin_api_error(exc) from None

    return endpoint


router.add_api_route(
    "/policies/{rule_id}/activate", _set_active(True), methods=["POST"], response_model=PolicyOut, responses=ERRORS,
    name="activate_policy", summary="Activate a rule (re-validated first; idempotent)",
)  # fmt: skip
router.add_api_route(
    "/policies/{rule_id}/deactivate", _set_active(False), methods=["POST"], response_model=PolicyOut, responses=ERRORS,
    name="deactivate_policy", summary="Deactivate a rule (its field falls back to default deny; idempotent)",
)  # fmt: skip
