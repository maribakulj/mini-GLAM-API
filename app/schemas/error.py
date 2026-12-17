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


_RETRY_AFTER = {
    "Retry-After": {
        "description": "Seconds to wait before trying again",
        "schema": {"type": "integer"},
    }
}
_TEXT = {"schema": {"type": "string"}}

# What the operations that do not always answer JSON declare besides the
# envelope (second review of L8, F6): the media types they really send.
SEARCH_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "A page of results (JSON), its JSON-LD form, or a CSV export",
        "content": {"application/ld+json": {"schema": {"type": "object"}}, "text/csv": _TEXT},
    }
}
RECORD_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "A record (JSON) or its JSON-LD form",
        "content": {"application/ld+json": {"schema": {"type": "object"}}},
    }
}
OAI_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "An OAI-PMH 2.0 answer, an OAI error included",
        "content": {"text/xml": _TEXT},
    },
    503: {
        "description": (
            "Not published (error envelope), or the source is unavailable: plain text, "
            "so a harvester keeps its resumption token (OAI-PMH flow control)"
        ),
        "content": {
            "application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}},
            "text/plain": _TEXT,
        },
        "headers": _RETRY_AFTER,
    },
}
MANIFEST_RESPONSES: dict[int | str, dict[str, Any]] = {
    302: {
        "description": "Redirect to the record's IIIF manifest",
        "headers": {"Location": {"description": "The manifest", "schema": {"type": "string"}}},
    }
}
