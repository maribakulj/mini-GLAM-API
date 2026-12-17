"""Screen 1: what answers at an address, and which path it takes (§5.2, §6.2; I-36).

The address goes through the registry's detection (:mod:`app.connectors.detection`):
anonymous, bounded (CON-03), no redirect followed, nothing written. An
Omeka S address may be typed as the site (``…/s/<site>``) or its API
(``…/api``): the installation is tried as well, within the same probe
budget. The best verdict routes it:

* Omeka S of a supported version → ``omeka`` (the L4 path);
* Koha confirmed in its supported range → ``koha`` (lot L5-d): its OAI-PMH
  server, MARCXML, the flavour proposed from its first records; in a
  version that serves hidden records, or of unknown version → ``sheet``
  (level D, I-42); in a later version → ``oai``, its generic fallback
  (I-2), at its OAI-PMH address;
* AtoM (lot L5-g) → ``oai``, the generic mode at its OAI-PMH address
  (``/;oai``): the simple assistant has no AtoM path; the AtoM profile is
  declared on the imports page (kind ``atom``);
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

from app.admin_ui.assistant.state import Found
from app.connectors import detection
from app.errors import AppError
from app.network.egress import (
    AddressScope,
    Perimeter,
    SourceClient,
    address_class,
    perimeter_error,
    preflight,
    source_client,
)

OMEKA = "omeka-s"
KOHA = "koha"
ATOM = "atom"
OAI = "oai-pmh"
EXPERT_PRODUCTS = frozenset({"elasticsearch", "opensearch", "solr"})
SRU = "sru"
_RANK = {"confirmed": 5, "unsupported": 4, "probable": 3, "protocol_recognized": 2}


def probe_client(perimeter: Perimeter) -> SourceClient:
    """The anonymous client detection uses: bounded, no redirects (CON-03, I-58, I-60)."""
    budget = detection.ProbeBudget.from_env()
    return source_client(
        perimeter=perimeter,
        timeout=budget.per_request_seconds,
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


def _koha_route(detection_class: str, version: str | None) -> tuple[str, str | None]:
    """Koha's path by its proven version (I-42, I-43): never read unless it is safe."""
    from app.connectors.registry import load_registry

    entry = load_registry()[KOHA]
    # Both proofs, the version outside the supported range or not
    # (``unsupported``); anything less leaves the version unknown.
    if detection_class not in {"confirmed", "unsupported"} or version is None:
        return "sheet", "version_unknown"
    if entry.unsafe_range(version) is not None:
        return "sheet", "unsafe_version"
    if entry.qualification.in_supported_range(version):
        return "koha", None
    # A later version, outside every refused range: the generic fallback.
    return "oai", None


def _route(
    product: str, detection_class: str, version: str | None = None
) -> tuple[str, str | None]:
    if product == KOHA:
        return _koha_route(detection_class, version)
    if product == OMEKA:
        if detection_class in {"confirmed", "probable"}:
            return "omeka", None
        return "sheet", "unsupported_version"
    if product in {OAI, ATOM}:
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


def needs_confirmation(raw: str, address_scope: AddressScope = "auto") -> bool:
    """Whether the operator must first say the host is the institution's (I-60).

    The name is resolved only, before any request: a qualified name, not
    confirmed, that leads to an internal address asks the question; a
    reserved address, or a host confirmed internal that answers public,
    is ``400 invalid_parameter`` (with why).
    """
    address = candidate_addresses(raw)[0]
    verdict = preflight(address, address_scope)
    if verdict == "refused":
        raise perimeter_error(verdict, address, address_scope, field="address")
    return verdict == "needs_confirmation"


def find_source(
    raw: str,
    client_factory: Callable[[], SourceClient] | None = None,
    *,
    clock: Callable[[], float] = time.monotonic,
    address_scope: AddressScope = "auto",
) -> Found:
    """What answers at ``raw``, and the path it takes.

    Every address tried shares one probe budget (CON-03): requests and
    seconds spent on one are not available to the next. A confirmed
    verdict ends the search. ``address_scope`` is what the operator
    declared for the host (I-60): every candidate address shares it.
    """
    addresses = candidate_addresses(raw)
    perimeter = Perimeter.of(addresses[0], address_scope)
    budget = detection.ProbeBudget.from_env()
    started = clock()
    sent = 0
    best: tuple[int, str, str, str | None, str] | None = None  # rank, product, class, version, url
    auth_required = False
    with (client_factory or (lambda: probe_client(perimeter)))() as client:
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
        # The class the host is expected to have (I-60): said, not asked.
        host = urlsplit(addresses[0]).hostname or ""
        local = address_class(client, host) == "internal"
    if best is None:
        why = "auth_required" if auth_required else "unknown"
        return Found(
            address=addresses[0],
            route="sheet",
            reason=why,
            local_network=local,
            address_scope=address_scope,
        )
    _rank, product, detection_class, version, url = best
    route, reason = _route(product, detection_class, version)
    if product == KOHA:
        from app.sync.koha import oai_url

        url = oai_url(url)  # what Silene reads: Koha's OAI-PMH server
    elif product == ATOM:
        from app.sync.atom import oai_url as atom_oai_url

        url = atom_oai_url(url)  # AtoM's OAI-PMH provider, read generically
    return Found(
        address=url,
        route=route,
        product=product,
        detection_class=detection_class,
        version=version,
        reason=reason,
        local_network=local,
        address_scope=address_scope,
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


def propose_flavour(
    address: str,
    client_factory: Callable[[], SourceClient] | None = None,
    *,
    address_scope: AddressScope = "auto",
) -> str | None:
    """The MARC flavour Koha's first records show at ``address``, or ``None`` (I-46).

    One page of each MARCXML format Koha announces is read, items and
    local fields dropped, nothing kept: the operator confirms the flavour.
    """
    from app.sync import koha

    perimeter = Perimeter.of(address, address_scope)
    with (client_factory or (lambda: probe_client(perimeter)))() as client:
        chosen = koha.choose_prefix(client, address)
    return koha.propose_flavour(list(chosen.documents))
