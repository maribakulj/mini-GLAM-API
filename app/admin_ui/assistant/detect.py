"""Screen 1: what answers at an address, and which path it takes (§5.2, §6.2; I-36).

The address goes through the registry's detection (:mod:`app.connectors.detection`):
anonymous, bounded (CON-03), no redirect followed, nothing written. An
Omeka S address may be typed as the site (``…/s/<site>``) or its API
(``…/api``): the installation is tried as well, within the same probe
budget. The best verdict routes it:

* Omeka S of a supported version → ``omeka`` (the L4 path);
* an OAI-PMH repository → ``oai``, the generic mode, which the operator
  confirms (``verified_public_surface``, I-6);
* Elasticsearch, OpenSearch, Solr → ``expert``: explained, with a link to
  the expert configuration, never a failure (I-36);
* anything else (unknown, a password asked, an unsupported version or
  software) → ``sheet``: the §5.3 message and the support sheet (INS-13).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import replace
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.admin_ui.assistant.state import Found
from app.connectors import detection
from app.errors import AppError

OMEKA = "omeka-s"
OAI = "oai-pmh"
EXPERT_PRODUCTS = frozenset({"elasticsearch", "opensearch", "solr"})
SRU = "sru"
_RANK = {"confirmed": 5, "unsupported": 4, "probable": 3, "protocol_recognized": 2}


def probe_client() -> httpx.Client:
    """The anonymous client detection uses: bounded, no redirects (CON-03)."""
    budget = detection.ProbeBudget.from_env()
    return httpx.Client(
        timeout=budget.per_request_seconds,
        follow_redirects=False,
        headers={"User-Agent": "Silene"},
    )


def _invalid(message: str) -> AppError:
    return AppError("invalid_parameter", message, {"field": "address"}, status_code=400)


def candidate_addresses(raw: str) -> list[str]:
    """The addresses to probe for what the operator typed, the typed one first.

    ``…/api`` (or ``…/api/items``) is an Omeka S installation's API; a
    public Omeka S site lives under ``<installation>/s/<site>``. The
    address is normalised and checked first: no credentials, no query
    string (``400``).
    """
    from app.connectors.errors import ConnectorError

    try:
        target = detection.normalize_target(raw)
    except ConnectorError as exc:
        raise _invalid(exc.message) from None
    parts = urlsplit(target.url)
    segments = [s for s in parts.path.split("/") if s]
    trimmed = segments[: segments.index("api")] if "api" in segments else segments
    paths = ["/".join(segments), "/".join(trimmed)]
    if "s" in trimmed:
        paths.append("/".join(trimmed[: trimmed.index("s")]))
    urls: list[str] = []
    for path in paths:
        url = urlunsplit((parts.scheme, parts.netloc, f"/{path}" if path else "", "", ""))
        if url not in urls:
            urls.append(url)
    return urls


def _route(
    product: str, detection_class: str, version: str | None = None
) -> tuple[str, str | None]:
    if product == OMEKA:
        if detection_class in {"confirmed", "probable"}:
            return "omeka", None
        return "sheet", "unsupported_version"
    if product == OAI:
        return "oai", None
    if product in EXPERT_PRODUCTS:
        return "expert", None
    if product == SRU:
        # Mirror only, created with an acknowledgement (decision I-40): the
        # expert imports page, never the simple path. SRU 2.0 is outside.
        if version not in {"1.1", "1.2"}:
            return "sheet", "unsupported_version"
        return "expert", None
    return "sheet", "not_supported"


def find_source(
    raw: str,
    client_factory: Callable[[], httpx.Client] | None = None,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> Found:
    """What answers at ``raw``, and the path it takes.

    Every address tried shares one probe budget (CON-03): requests and
    seconds spent on one are not available to the next. A confirmed
    verdict ends the search.
    """
    addresses = candidate_addresses(raw)
    budget = detection.ProbeBudget.from_env()
    started = clock()
    sent = 0
    best: tuple[int, str, str, str | None, str] | None = None  # rank, product, class, version, url
    auth_required = False
    with (client_factory or probe_client)() as client:
        for url in addresses:
            seconds = budget.total_seconds - (clock() - started)
            if sent >= budget.max_requests or seconds <= 0:
                break
            share = replace(budget, max_requests=budget.max_requests - sent, total_seconds=seconds)
            result = detection.detect(url, budget=share, client=client, clock=clock)
            sent += result.requests_made
            auth_required = auth_required or result.detection_class == "auth_required"
            for candidate in result.candidates:
                rank = _RANK.get(candidate.detection_class, 0)
                if best is None or rank > best[0]:
                    best = (
                        rank,
                        candidate.product,
                        candidate.detection_class,
                        candidate.version,
                        url,
                    )
            if best is not None and best[2] == "confirmed":
                break
    if best is None:
        why = "auth_required" if auth_required else "unknown"
        return Found(address=addresses[0], route="sheet", reason=why)
    _rank, product, detection_class, version, url = best
    route, reason = _route(product, detection_class, version)
    return Found(
        address=url,
        route=route,
        product=product,
        detection_class=detection_class,
        version=version,
        reason=reason,
    )


def require_route(found: Found, route: str) -> None:
    """``422 source_not_recognised`` unless ``found`` takes ``route``.

    A forged next step (a form posted without the detection) is refused
    the same way: detection is the gate.
    """
    if found.route != route:
        raise AppError(
            "source_not_recognised",
            "This address does not answer as a source this assistant can set up",
            {"route": found.route, "product": found.product, "reason": found.reason},
            status_code=422,
        )
