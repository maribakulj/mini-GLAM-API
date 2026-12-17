"""Closed error taxonomy of the connectors (spec V1 §3.3, lot L2).

Every failure a connector reports is one of eight kinds (the seven of
spec V1 §3.3, plus ``saturated``, decision I-53). A kind fixes
which public error codes it may carry and its default HTTP status, so a
route never has to know which engine it talked to: an Elasticsearch
``403``, an OAI-PMH ``badArgument`` and an unreachable SRU server all
arrive as a :class:`ConnectorError` of a known kind.

``security_undetermined`` is the kind that blocks publication: Silene
could not establish which records are public (spec V1 §8.1), so nothing
is served rather than something that might be private.
"""

from __future__ import annotations

from typing import Literal, get_args

from app.errors import AppError

ConnectorErrorKind = Literal[
    "access_denied",
    "unsupported",
    "unavailable",
    "invalid_configuration",
    "invalid_data",
    "quota",
    "security_undetermined",
    # Silene's own ceiling of concurrent calls to the source is reached
    # (decision I-53): refused without touching the source.
    "saturated",
]

CONNECTOR_ERROR_KINDS: frozenset[str] = frozenset(get_args(ConnectorErrorKind))

# kind -> (allowed public codes, default HTTP status). The first code is
# the default. A 503 always carries Retry-After (see app.errors).
_TAXONOMY: dict[str, tuple[tuple[str, ...], int]] = {
    # The source refused our credentials or this resource (401/403).
    "access_denied": (("backend_access_denied",), 502),
    # The source cannot do what is asked: wrong product, version below the
    # floor, an operation it does not offer.
    "unsupported": (
        ("unsupported_operation", "unsupported_backend", "unsupported_backend_version"),
        503,
    ),
    # Unreachable, timed out, 5xx after retries.
    "unavailable": (("backend_unavailable",), 503),
    # Our configuration does not fit the source: a field it does not have,
    # a query it rejects (4xx), a missing datestamp.
    "invalid_configuration": (("invalid_configuration", "backend_rejected_request"), 502),
    # The source answered something unusable: not JSON, no _source, two
    # documents under one id.
    "invalid_data": (("bad_gateway",), 502),
    # The source asks us to slow down (429).
    "quota": (("backend_quota_exceeded",), 503),
    # Which records are public cannot be established: publication blocked.
    "security_undetermined": (("security_undetermined",), 503),
    # backend.max_concurrent_requests calls are already at the source and
    # no place freed within a second (I-53); Retry-After: 1.
    "saturated": (("backend_saturated",), 503),
}


def allowed_codes(kind: str) -> tuple[str, ...]:
    """Public codes a connector error of ``kind`` may carry."""
    return _TAXONOMY[kind][0]


class ConnectorError(AppError):
    """A typed connector failure: one kind, one of that kind's codes."""

    def __init__(
        self,
        kind: ConnectorErrorKind,
        message: str,
        details: dict[str, object] | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if kind not in _TAXONOMY:
            raise ValueError(f"unknown connector error kind: {kind!r}")
        codes, default_status = _TAXONOMY[kind]
        code = code or codes[0]
        if code not in codes:
            raise ValueError(f"code {code!r} is not a {kind!r} connector error")
        super().__init__(
            code,
            message,
            details,
            status_code if status_code is not None else default_status,
            headers=headers,
        )
        self.kind: ConnectorErrorKind = kind
        # A read or write time-out at the source (decision I-61): for the
        # circuit breaker only, never in the details nor the answer.
        self.timed_out = False
