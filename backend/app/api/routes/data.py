"""Business-data read endpoints (Task 03): every response passes through the privacy engine.

``GET /api/v1/{customers,transactions,support-tickets,loans,kyc-documents,crm-notes}`` (paged list) and
``GET /api/v1/<resource>/{record_id}`` (one record). Read-only: there is no write, export or unmask route.

Each route needs a valid session and the resource's read permission (``require_permission``), then calls
``ProtectedDataService``, which applies the record scope, the field policy (default deny), masking and
the ``data_access`` audit event. Nothing here touches the database directly. The role comes from the
session; no request parameter can change it, and unknown query parameters are rejected.

Not using ``from __future__ import annotations``: the route factory's annotations refer to local types.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from pydantic import BaseModel

from app.api.deps import get_protected_data
from app.auth.dependencies import require_permission
from app.auth.permissions import Permission
from app.auth.service import SessionContext
from app.core.errors import ApiError
from app.privacy import Principal
from app.schemas import data as schemas
from app.services.protected_data import DataAccessError, ProtectedDataService

PREFIX = "/api/v1"
router = APIRouter(prefix=PREFIX, tags=["business data"])

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "Not signed in"},
    403: {"description": "No access to this dataset, no policy for its fields, or filter not permitted"},
    404: {"description": "No such record, or outside the caller's record scope"},
    422: {"description": "Invalid or unknown query parameter"},
    503: {"description": "Policy store, database or audit log unavailable (no data returned)"},
}


def _api_error(exc: DataAccessError) -> ApiError:
    return ApiError(exc.status_code, exc.code, exc.detail)


def _register(
    path: str, resource: str, permission: Permission, out: type[BaseModel], query: type[schemas.PageQuery], label: str
) -> None:
    page_model = schemas.DataPage[out]  # type: ignore[valid-type]
    item_model = schemas.DataItem[out]  # type: ignore[valid-type]

    def list_records(
        request: Request,
        q: Annotated[query, Query()],  # type: ignore[valid-type]
        ctx: SessionContext = Depends(require_permission(permission)),
        service: ProtectedDataService = Depends(get_protected_data),
    ) -> Any:
        params = q.model_dump()
        limit, offset = params.pop("limit"), params.pop("offset")
        try:
            page = service.list(
                Principal.from_session(ctx), resource, limit=limit, offset=offset, filters=params, http_request=request
            )
        except DataAccessError as exc:
            raise _api_error(exc) from None
        return page_model(
            items=[out.model_validate(r) for r in page.items], fields=page.fields,
            limit=page.limit, offset=page.offset, has_more=page.has_more,
        )  # fmt: skip

    def get_record(
        request: Request,
        _q: Annotated[schemas.NoQuery, Query()],
        record_id: int = Path(ge=1, le=schemas.MAX_ID),
        ctx: SessionContext = Depends(require_permission(permission)),
        service: ProtectedDataService = Depends(get_protected_data),
    ) -> Any:
        try:
            found = service.get(Principal.from_session(ctx), resource, record_id, http_request=request)
        except DataAccessError as exc:
            raise _api_error(exc) from None
        return item_model(item=out.model_validate(found.item), fields=found.fields)

    list_records.__name__ = f"list_{resource}"
    list_records.__doc__ = f"{label}: page of records, fields masked per the caller's privacy policy (default deny)."
    get_record.__name__ = f"get_{resource}"
    get_record.__doc__ = f"{label}: one record by id, fields masked per the caller's privacy policy (default deny)."
    # exclude_unset: a field the caller may not see is absent from the JSON, not null.
    router.add_api_route(
        path, list_records, methods=["GET"], response_model=page_model, response_model_exclude_unset=True,
        responses=ERROR_RESPONSES, summary=f"List {label.lower()}",
    )  # fmt: skip
    router.add_api_route(
        f"{path}/{{record_id}}", get_record, methods=["GET"], response_model=item_model,
        response_model_exclude_unset=True, responses=ERROR_RESPONSES, summary=f"Get one of the {label.lower()}",
    )  # fmt: skip


_register("/customers", "customers", Permission.CUSTOMERS_READ, schemas.CustomerOut, schemas.CustomerQuery, "Customers")
_register("/transactions", "transactions", Permission.TRANSACTIONS_READ, schemas.TransactionOut, schemas.TransactionQuery, "Transactions")
_register("/support-tickets", "support_tickets", Permission.SUPPORT_TICKETS_READ, schemas.SupportTicketOut, schemas.SupportTicketQuery, "Support tickets")
_register("/loans", "loans", Permission.LOANS_READ, schemas.LoanOut, schemas.LoanQuery, "Loans")
_register("/kyc-documents", "kyc_documents", Permission.KYC_DOCUMENTS_READ, schemas.KycDocumentOut, schemas.KycDocumentQuery, "KYC documents")
_register("/crm-notes", "crm_notes", Permission.CRM_NOTES_READ, schemas.CrmNoteOut, schemas.CrmNoteQuery, "CRM notes")
_register("/accounts", "accounts", Permission.ACCOUNTS_READ, schemas.AccountOut, schemas.AccountQuery, "Accounts")  # Task 07
_register("/fraud-alerts", "fraud_alerts", Permission.FRAUD_ALERTS_READ, schemas.FraudAlertOut, schemas.FraudAlertQuery, "Fraud alerts")  # Task 07

DATA_PATHS = tuple(
    f"{PREFIX}{p}" for p in ("/customers", "/transactions", "/support-tickets", "/loans", "/kyc-documents", "/crm-notes", "/accounts", "/fraud-alerts")
)
