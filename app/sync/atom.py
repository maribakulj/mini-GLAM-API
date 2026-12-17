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
  asked again by ``GetRecord`` first (:func:`still_served`), 100,000 at
  most within an hour. One still served joins the new generation (a page
  that shifted while it was read), unless the source reads one set and
  the header puts the description under another root; ``idDoesNotExist``
  confirms the withdrawal; any other answer stops the run before
  anything is withdrawn;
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
from app.importers.oaipmh import dc_record_to_doc
from app.network.egress import SourceClient
from app.sync import recheck
from app.sync.koha import _identify, capabilities
from app.sync.recheck import Repository

ATOM = "atom"
INTERFACE_PATH = "/;oai"
PREFIX = "oai_dc"
# The level check of a synchronisation (not the assistant's discovery,
# CON-03): Identify, the first ListRecords page and one EAD export, with
# the time a harvest request has.
CHECK_BUDGET = ProbeBudget(
    max_requests=3, concurrency=2, per_request_seconds=30.0, total_seconds=90.0
)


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
    url: str, *, client: SourceClient, budget: ProbeBudget | None = None
) -> SourceIdentity | None:
    """AtoM behind ``url``, as detection proves it, or ``None``."""
    if not on_interface_path(url):
        return None
    result = detect(url, budget=budget, client=client, products=frozenset({ATOM}))
    for candidate in result.candidates:
        if candidate.product == ATOM:
            return SourceIdentity(ATOM, candidate.detection_class, candidate.version)
    return None


def assess(url: str, *, client: SourceClient, budget: ProbeBudget | None = None) -> LevelAssessment:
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


def repository(url: str, set_spec: str | None = None) -> Repository:
    """AtoM's OAI-PMH provider as a full run asks it again (``GetRecord``, Dublin Core)."""
    return Repository(
        url=url, prefix=PREFIX, parser=dc_record_to_doc, name="AtoM", scope=ATOM, set_spec=set_spec
    )


def still_served(
    client: httpx.Client,
    url: str,
    absent: list[str],
    *,
    set_spec: str | None = None,
    max_checked: int | None = None,
    max_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """The absent descriptions AtoM still serves, asked one by one (``GetRecord``).

    ``absent`` are the records the active generation serves and the run
    did not read. Those still served, and under the chosen set's root
    when the source reads one, are yielded a page at a time to join the
    new generation; the others are withdrawn when it is activated
    (absence confirmed). ``idDoesNotExist`` (a draft, a deleted
    description, one denied to the anonymous group) and a deleted header
    confirm the absence; any other answer is an error: nothing is
    withdrawn on a doubt. Bounded in count and time
    (:func:`app.sync.recheck.still_served`).
    """
    return recheck.still_served(
        client,
        repository(url, set_spec),
        absent,
        max_checked=max_checked,
        max_seconds=max_seconds,
        sleep=sleep,
        clock=clock,
    )
