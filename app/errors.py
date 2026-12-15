"""Canonical application error type and JSON renderer.

All user-visible failures flow through :class:`AppError`, which carries a
machine-readable ``code``, a human ``message``, a ``details`` mapping, and
the HTTP ``status_code`` to emit. :func:`to_error_response` renders the
payload in the shape specified in SPECS.md §19 and always includes the
request id so logs and client traces can be joined.
"""

from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse

from app.logging import get_logger
from app.logging.request_context import get_request_id

_logger = get_logger("silene.errors")

# A 503 is a promise that retrying later can work: every one says when
# (spec V1, error table). Errors that know better pass their own header.
DEFAULT_RETRY_AFTER_SECONDS = 10


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        details: dict[str, object] | None = None,
        status_code: int = 400,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.status_code = status_code
        # Response headers the error implies (``Retry-After`` on a 429).
        self.headers = dict(headers or {})


def public_details(request: Request, exc: AppError) -> dict[str, object]:
    """Details safe to return to this caller.

    Server-side failures (5xx) on non-admin surfaces never carry details:
    they describe our backend (hosts, indices, upstream messages), not the
    caller's request (audit 2026-12, P2.2). Operators get them in the log
    and on ``/admin`` responses.
    """
    if exc.status_code >= 500 and not request.url.path.startswith("/admin"):
        return {}
    return exc.details


def to_error_response(request: Request, exc: AppError) -> JSONResponse:
    request_id = get_request_id(request)
    if exc.status_code >= 500:
        _logger.warning(
            "app_error_5xx",
            code=exc.code,
            status_code=exc.status_code,
            details=exc.details,
            request_id=request_id,
        )
    headers = dict(exc.headers)
    if exc.status_code == 503:
        headers.setdefault("Retry-After", str(DEFAULT_RETRY_AFTER_SECONDS))
    return JSONResponse(
        status_code=exc.status_code,
        headers=headers or None,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "details": public_details(request, exc),
                "request_id": request_id,
            }
        },
    )
