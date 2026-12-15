from __future__ import annotations

import re
import uuid

from fastapi import Request

# Allow UUIDs, ULIDs, short tokens. Reject anything with whitespace, control
# chars or >64 length so a malicious client cannot smuggle headers or inject
# newlines into the structured log stream.
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def get_request_id(request: Request) -> str:
    """Return THE request id of this request, computing it once.

    Audit 2026-12 (P3.7): every call site (audit log, error bodies,
    lockout and validation responses, ``usage_events``, the
    ``X-Request-ID`` response header) used to derive its own value — a
    fresh UUID each time, or the raw header. The first call now stores the
    id on ``request.state`` (shared by every middleware and handler of the
    same ASGI scope) and later calls return it unchanged.
    """
    cached = getattr(request.state, "request_id", None)
    if isinstance(cached, str):
        return cached
    rid = request.headers.get("x-request-id")
    if not (rid and _REQUEST_ID_RE.match(rid)):
        rid = str(uuid.uuid4())
    request.state.request_id = rid
    return rid
