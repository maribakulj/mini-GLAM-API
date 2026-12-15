"""HTTP caching helpers for public GET endpoints.

Implements ``Cache-Control`` and **weak** ``ETag`` validation with
``If-None-Match`` returning ``304 Not Modified``. The TTL is driven by
``CacheConfig.public_max_age_seconds``; when ``CacheConfig.enabled`` is
``False`` the helper is a no-op.

The ETag is a digest of the representation actually sent (phase 2,
R2.11, decision DP-3): the route always queries the backend and renders
the body first, then compares. A revalidation therefore always reflects
the current index, including writes made outside Silene (another indexer, a
reindex); the ``304`` only saves bandwidth, never a backend call. The
earlier scheme derived the tag from the request shape plus an internal
write counter, so a client revalidating with ``If-None-Match`` could get
``304`` forever after an external write. Freshness without revalidation
is bounded by ``max-age``.

The ``Cache-Control`` directive follows the publication status:

- ``public``, anonymous request → ``public, max-age=N`` (safe for shared
  caches).
- ``partners``/``private``, or any request carrying a key →
  ``private, max-age=N``. The
  response is keyed to a caller holding a specific API key; shared caches
  MUST NOT store it. Dropping the old ``Vary: x-api-key`` in favor of
  ``private`` is both more correct (intermediaries ignore ``Vary`` on secret
  headers inconsistently) and keeps the browser cache tight to the key
  that fetched the response.
"""

from __future__ import annotations

import hashlib
from typing import Any

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.dependencies import container

# Headers every cacheable response (and its 304) must carry.
CACHE_HEADERS: tuple[str, ...] = ("Cache-Control", "ETag", "Vary")


def etag_for(kind: str, media_type: str, body: bytes, revision: int = 1) -> str:
    """Weak ETag over the bytes, media type and publication revision.

    The revision makes every validator change when the publication policy
    changes (TST-08), even for a body that happens to be identical.
    """
    material = f"{media_type}\0{revision}\0".encode("ascii") + body
    digest = hashlib.sha256(material).hexdigest()[:32]
    return f'W/"{kind}-{digest}"'


def copy_cache_headers(source: Response, target: Response) -> None:
    for header in CACHE_HEADERS:
        if header in source.headers:
            target.headers[header] = source.headers[header]


def _strip_weak_prefix(tag: str) -> str:
    """Strip the ``W/`` prefix for weak ETag comparison (RFC 7232 §2.3.2)."""
    return tag[2:] if tag.startswith("W/") else tag


def _etag_matches(header_value: str, etag: str) -> bool:
    """Weak-comparison match against an ``If-None-Match`` header value.

    Per RFC 7232 §3.2 the weak comparison ignores the ``W/`` prefix, so
    ``W/"x"`` and ``"x"`` are equivalent. We normalize both sides before
    comparing; this also tolerates intermediaries that strip or add the
    prefix.
    """
    target = _strip_weak_prefix(etag)
    candidates = [c.strip() for c in header_value.split(",") if c.strip()]
    # ``*`` is deliberately not honoured: it would turn a request for a
    # resource we have not looked up yet (possibly missing) into a 304.
    # A full 200 is always a correct answer to a conditional GET.
    return any(_strip_weak_prefix(c) == target for c in candidates)


def _cache_control_directive(request: Request, max_age: int) -> str:
    # Only an anonymous answer of an open publication may sit in shared
    # caches. A keyed request may have been allowed by the key's own
    # capabilities (csv, oai, search beyond ``anonymous_capabilities``): a
    # shared cache must never hand it to a caller without them.
    status = container.config.publication.status
    anonymous = not request.headers.get("x-api-key")
    directive = "public" if status == "public" and anonymous else "private"
    return f"{directive}, max-age={max_age}"


def json_body(payload: Any) -> bytes:
    """Serialize exactly as FastAPI's ``JSONResponse`` would."""
    return JSONResponse(content=jsonable_encoder(payload)).body


def cacheable_response(
    request: Request,
    *,
    kind: str,
    body: bytes,
    media_type: str,
    headers: dict[str, str] | None = None,
) -> Response:
    """Build the response for an already-rendered body; ``304`` if unchanged.

    Refuses (``503 publication_changed``) when the publication was
    restricted while the body was being built (decision DP-12).
    """
    container.revalidate()
    response = Response(content=body, media_type=media_type, headers=headers)
    cache_cfg = container.config.cache
    if not cache_cfg.enabled:
        return response
    max_age = max(0, int(cache_cfg.public_max_age_seconds))
    response.headers["Cache-Control"] = _cache_control_directive(request, max_age)
    etag = etag_for(kind, media_type, body, container.config.publication.revision)
    response.headers["ETag"] = etag
    # The representation depends on content negotiation (JSON vs JSON-LD).
    response.headers["Vary"] = "Accept"
    inm = request.headers.get("if-none-match")
    if inm and _etag_matches(inm, etag):
        not_modified = Response(status_code=304)
        copy_cache_headers(response, not_modified)
        return not_modified
    return response
