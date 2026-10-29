"""Errors raised by the Admin services (Task 04). Routes turn them into ``ApiError`` responses.

``detail`` is always a fixed, safe sentence. ``errors`` (optional) lists locations and codes, never
submitted values; ``ref_id`` points at an existing object (e.g. the dataset or rule a request conflicts with).
"""

from __future__ import annotations

from typing import Any


class AdminError(Exception):
    status_code = 400
    code = "invalid_request"
    detail = "The request could not be completed."

    def __init__(
        self, reason: str | None = None, *, detail: str | None = None, errors: list[dict[str, Any]] | None = None,
        ref_id: int | None = None,
    ) -> None:  # fmt: skip
        super().__init__(reason or self.code)
        self.reason = reason or self.code
        if detail is not None:
            self.detail = detail
        self.errors = errors
        self.ref_id = ref_id


class NotFound(AdminError):
    status_code, code, detail = 404, "not_found", "Not found."


class Conflict(AdminError):
    status_code, code, detail = 409, "conflict", "The request conflicts with the current state."


class InvalidInput(AdminError):
    status_code, code, detail = 422, "invalid_request", "Invalid request."
