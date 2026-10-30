"""Errors raised by the Task 05 services (Customer Support workspace, temporary access, AI gateway).

Same shape as the Admin errors (fixed, safe ``detail``; optional ``errors`` with locations and codes only),
so routes convert them with ``app.api.deps.admin_api_error``.
"""

from __future__ import annotations

from app.services.admin_errors import AdminError, Conflict, InvalidInput, NotFound

__all__ = ["AdminError", "Conflict", "Forbidden", "InvalidInput", "NotFound", "RateLimited", "Unavailable"]


class Forbidden(AdminError):
    status_code, code, detail = 403, "forbidden", "You are not allowed to do this."


class RateLimited(AdminError):
    status_code, code, detail = 429, "rate_limited", "Too many requests. Please wait and try again."


class Unavailable(AdminError):
    status_code, code, detail = 503, "service_unavailable", "The service is not available right now."
