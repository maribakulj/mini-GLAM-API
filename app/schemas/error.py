"""The error envelope every JSON error of the API answers (SPECS §10.4).

Declared in the OpenAPI document for the 4xx and 5xx answers of the
public operations (decision I-57): an independent validator checks real
answers against it.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class ErrorBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    # Safe for this caller: empty on a 5xx outside ``/admin``.
    details: dict[str, Any]
    request_id: str


class ErrorResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    error: ErrorBody


# The responses of every public operation besides its success: a request
# error (4xx, the 422 of a parameter that does not validate included) or
# a service error (5xx, ``Retry-After`` on a 503).
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    # The two limits of a public caller (decisions I-61, spec V1 §9.2): both
    # say when to come back.
    429: {
        "model": ErrorResponse,
        "description": (
            "Too many requests: quota_exceeded (the quota of the window) or "
            "concurrency_exceeded (too many requests at once from this caller)"
        ),
        "headers": {
            "Retry-After": {
                "description": "Seconds to wait before trying again",
                "schema": {"type": "integer"},
            }
        },
    },
    "4XX": {"model": ErrorResponse, "description": "Request refused (error envelope)"},
    "5XX": {"model": ErrorResponse, "description": "Service error (error envelope)"},
}
