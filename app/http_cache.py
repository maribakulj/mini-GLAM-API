"""HTTP caching helpers for public GET endpoints.

Implements ``Cache-Control`` and **weak** ``ETag`` validation with
``If-None-Match`` returning ``304 Not Modified``. The TTL is driven by
``CacheConfig.public_max_age_seconds``; when ``CacheConfig.enabled`` is
``False`` the helper is a no-op.

The ETags are weak (``W/"…"`` per RFC 7232) because they're derived from
the *request shape* (normalized query key, record id) rather than a hash
of the response body. That gives semantic equivalence across equivalent
requests without committing to byte-level identity — which would require
hashing the rendered body and defeat the fast-path win of 304 responses
for unchanged queries.

Staleness is bounded by the ``index_epoch`` counter on the DI container:
every successful backend write (``Container.ingest``) bumps it, and
every public ETag hashes it in, as does a config reload. So an ingest
rotates *every* cached 304 atomically — clients transparently re-fetch
the next call. Writes made to the index *outside* EGG are invisible to
the epoch: such deployments should keep ``max-age`` short. Operators who want an even tighter window (sub-ingest
freshness) should lower ``CacheConfig.public_max_age_seconds`` or
disable caching entirely.

The ``Cache-Control`` directive follows the auth mode:

- ``anonymous_allowed`` → ``public, max-age=N`` (safe for shared caches).
- ``api_key_optional``/``api_key_required`` → ``private, max-age=N``. The
  response is keyed to a caller holding a specific API key; shared caches
  MUST NOT store it. Dropping the old ``Vary: x-api-key`` in favor of
  ``private`` is both more correct (intermediaries ignore ``Vary`` on secret
  headers inconsistently) and keeps the browser cache tight to the key
  that fetched the response.
"""

from __future__ import annotations

import hashlib
import json
import secrets

from fastapi import Request, Response

from app.dependencies import container

# Per-process nonce: the epoch counter restarts at 0 on boot, so without
# it an ETag minted before a restart (and an import or config change)
# could validate against a different representation afterwards.
_BOOT_ID = secrets.token_hex(8)

# Headers every cacheable response (and its 304) must carry.
CACHE_HEADERS: tuple[str, ...] = ("Cache-Control", "ETag", "Vary")


def build_etag(kind: str, *parts: object) -> str:
    """Weak ETag over the request shape, negotiated format and data epoch.

    Parts are hashed (never echoed), so arbitrary record ids — Unicode,
    quotes — cannot produce an invalid header (audit 2026-12, P3.3).
    """
    material = json.dumps(
        [_BOOT_ID, container.index_epoch, kind, *parts], default=str, ensure_ascii=True
    )
    digest = hashlib.sha256(material.encode("ascii")).hexdigest()[:32]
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


def _cache_control_directive(max_age: int) -> str:
    mode = container.config_manager.config.auth.public_mode
    directive = "public" if mode == "anonymous_allowed" else "private"
    return f"{directive}, max-age={max_age}"


def apply_cache_headers(
    request: Request,
    response: Response,
    etag: str,
) -> Response | None:
    """Set Cache-Control + ETag; return a 304 Response if the client has it.

    Returns ``None`` when the response should be built normally. Callers must
    still produce the body in the non-304 branch.
    """
    cache_cfg = container.config_manager.config.cache
    if not cache_cfg.enabled:
        return None

    max_age = max(0, int(cache_cfg.public_max_age_seconds))
    cache_control = _cache_control_directive(max_age)
    response.headers["Cache-Control"] = cache_control
    response.headers["ETag"] = etag
    # The representation depends on content negotiation (JSON vs JSON-LD).
    response.headers["Vary"] = "Accept"

    inm = request.headers.get("if-none-match")
    if inm and _etag_matches(inm, etag):
        not_modified = Response(status_code=304)
        copy_cache_headers(response, not_modified)
        return not_modified
    return None
