"""AtoM, read through its OAI-PMH provider in Dublin Core (lot L5-g; D-5, I-43, I-44).

Silene reads AtoM anonymously at ``/;oai`` (arOaiPlugin), in ``oai_dc``
(EAD is out of the V1 qualification, D-5). What AtoM 2.10.2 serves there:

* ``ListRecords`` and ``GetRecord`` give published descriptions only, and
  only those the anonymous group may read (``QubitAcl``): a draft or a
  description whose read permission is denied is not served, by direct
  ``GetRecord`` either (``idDoesNotExist``);
* ``ListIdentifiers`` checks no permission: it lists the identifiers,
  datestamps and sets of published descriptions denied to the anonymous
  group, without metadata. Silene never asks for it;
* ``deletedRecord`` is ``no``: a description deleted or put back in draft
  is simply absent; its datestamp moves, but it is listed nowhere.

On Silene's side, fail closed:

* the level is assessed before anything is read (:func:`assess`): AtoM
  is confirmed only with two proofs of one origin, ``Identify`` on
  ``/;oai`` and the version its EAD export names (I-43); otherwise the
  level is C and the generic OAI-PMH path (B) is the fallback;
* withdrawal is by absence, at a full synchronisation only: each
  description the active generation serves and the run did not read is
  asked again by ``GetRecord`` first (:func:`still_served`). One still
  served joins the new generation (a page that shifted while it was
  read); ``idDoesNotExist`` confirms the withdrawal; any other answer
  stops the run before anything is withdrawn;
* an incremental run reads what changed in its window and withdraws
  nothing: a description put back in draft is withdrawn at the next full
  synchronisation, within ``visibility_max_age_hours`` (24 hours, I-44);
* AtoM's sets are its collection roots: they are the collections (the
  ``@sets`` field). The hierarchy below a root is not in its Dublin Core
  (no parent link), so none is kept (spec V1 §2.2).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from app.connectors.detection import ProbeBudget, detect, installation_url, normalize_target
from app.connectors.errors import ConnectorError
from app.connectors.levels import LevelAssessment, LiveChecks, SourceIdentity, support_level
from app.connectors.registry import load_registry
from app.errors import AppError
from app.importers.oaipmh import _NS, _parse_response, _text, dc_record_to_doc
from app.sync.harvest import NO_SET, SETS_FIELD, fetch
from app.sync.koha import _identify, capabilities

ATOM = "atom"
INTERFACE_PATH = "/;oai"
PREFIX = "oai_dc"
# The level check of a synchronisation (not the assistant's discovery,
# CON-03): Identify, the first ListRecords page and one EAD export, with
# the time a harvest request has.
CHECK_BUDGET = ProbeBudget(
    max_requests=3, concurrency=2, per_request_seconds=30.0, total_seconds=90.0
)
# Descriptions asked again per page of a withdrawal check.
CHECK_PAGE = 50


def oai_url(address: str) -> str:
    """AtoM's OAI-PMH interface for a site address, or for that interface itself.

    ``https://atom.example.org`` and ``https://atom.example.org/;oai`` both
    give the second. No credentials, query string or fragment.
    """
    target = normalize_target(address)
    return installation_url(target.url) + INTERFACE_PATH


def on_interface_path(url: str) -> bool:
    """Whether ``url`` is on AtoM's OAI-PMH path (where AtoM can be recognised)."""
    try:
        return normalize_target(url).url.endswith(INTERFACE_PATH)
    except ConnectorError:
        return False


def recognised(
    url: str, *, client: httpx.Client, budget: ProbeBudget | None = None
) -> SourceIdentity | None:
    """AtoM behind ``url``, as detection proves it, or ``None``."""
    if not on_interface_path(url):
        return None
    result = detect(url, budget=budget, client=client, products=frozenset({ATOM}))
    for candidate in result.candidates:
        if candidate.product == ATOM:
            return SourceIdentity(ATOM, candidate.detection_class, candidate.version)
    return None


def assess(url: str, *, client: httpx.Client, budget: ProbeBudget | None = None) -> LevelAssessment:
    """The level of an AtoM source read by the AtoM connector (I-2, I-43).

    Without the version proof the detection is probable: level C, with
    the generic OAI-PMH connector as the fallback.
    """
    identify = _identify(client, url)
    found = recognised(url, client=client, budget=budget) or SourceIdentity(ATOM, "unknown")
    return support_level(found, load_registry()[ATOM], LiveChecks(capabilities(identify)), "passed")


def refuse_unreadable(assessment: LevelAssessment) -> None:
    """``409 support_level_refused`` at D: nothing is read from the source (I-42)."""
    from app.sync.koha import refuse_unreadable as refuse

    refuse(assessment)


def _get_record(
    client: httpx.Client, url: str, identifier: str, sleep: Callable[[float], None]
) -> tuple[str, dict[str, Any]] | None:
    """The description ``identifier`` if AtoM still serves it, ``None`` if not.

    ``idDoesNotExist`` (a draft, a deleted description, one denied to the
    anonymous group) and a deleted header confirm the absence. Any other
    answer is an error: nothing is withdrawn on a doubt.
    """
    params = {"verb": "GetRecord", "metadataPrefix": PREFIX, "identifier": identifier}
    root = _parse_response(fetch(client, url, params, sleep=sleep))
    error = root.find("oai:error", _NS)
    if error is not None:
        code = (error.get("code") or "").strip()
        if code == "idDoesNotExist":
            return None
        raise AppError(
            "backend_unavailable",
            f"AtoM answered {code or 'an error'} when asked again for a description: "
            "nothing was withdrawn",
            {"scope": "atom", "oai_error": code},
            status_code=502,
        )
    record = root.find("oai:GetRecord/oai:record", _NS)
    header = record.find("oai:header", _NS) if record is not None else None
    if record is None or header is None:
        raise AppError(
            "backend_unavailable",
            "AtoM's GetRecord answer holds no record: nothing was withdrawn",
            {"scope": "atom"},
            status_code=502,
        )
    if _text(header.find("oai:identifier", _NS)) != identifier:
        raise AppError(
            "backend_unavailable",
            "AtoM answered another description than the one asked for: nothing was withdrawn",
            {"scope": "atom"},
            status_code=502,
        )
    if header.get("status", "").strip() == "deleted":
        return None
    doc = dc_record_to_doc(header, record.find("oai:metadata", _NS))
    if doc is None:
        return None
    sets = [s for s in (_text(e) for e in header.findall("oai:setSpec", _NS)) if s]
    doc[SETS_FIELD] = sets or [NO_SET]
    return identifier, doc


def still_served(
    client: httpx.Client,
    url: str,
    absent: list[str],
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """The absent descriptions AtoM still serves, asked one by one (``GetRecord``).

    ``absent`` are the records the active generation serves and the run
    did not read. Those still served are yielded, a page at a time, to
    join the new generation; the others are withdrawn when it is
    activated (absence confirmed).
    """
    identifiers = sorted({rid.split("#", 1)[0] for rid in absent})
    found: list[tuple[str, dict[str, Any]]] = []
    for identifier in identifiers:
        kept = _get_record(client, url, identifier, sleep)
        if kept is not None:
            found.append(kept)
        if len(found) >= CHECK_PAGE:
            yield found
            found = []
    if found:
        yield found
