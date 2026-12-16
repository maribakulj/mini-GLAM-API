"""Ask an OAI-PMH repository again, record by record, before a withdrawal.

A full synchronisation withdraws by absence what the active generation
serves and the run did not read. A repository may skip a record from a
list (a page that shifted while it was read), so the AtoM (lot L5-g) and
Koha (lot L5-d) connectors first ask for each absent record by
``GetRecord`` (:func:`still_served`):

* a record still served, live, and in the set the source reads (when it
  reads one) joins the new generation;
* ``idDoesNotExist``, a deleted header, a record that holds no document
  or one that the header puts outside the chosen set confirms the
  withdrawal;
* any other answer stops the run before anything is withdrawn.

The check is bounded: at most :data:`MAX_CHECKED` records
(``409 source_changed`` past it) and :data:`CHECK_SECONDS`
(``502 backend_unavailable`` past it, a ``Retry-After`` that would end
past it included), as the Omeka S, CollectiveAccess and SRU checks are.
Only ``GET`` is ever sent.
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from app.errors import AppError
from app.importers.oaipmh import _NS, _parse_response, _text
from app.sync.harvest import NO_SET, SETS_FIELD, fetch

# Records checked one by one before a withdrawal, and the time it may take
# (the Omeka S, CollectiveAccess and SRU checks have the same bounds).
MAX_CHECKED = 100_000
CHECK_SECONDS = 3600.0
# Records found again per page written.
CHECK_PAGE = 50

Parser = Callable[[ET.Element, "ET.Element | None"], "dict[str, Any] | None"]


@dataclass(frozen=True)
class Repository:
    """The repository asked again, as the source reads it."""

    url: str
    prefix: str
    parser: Parser
    name: str
    scope: str
    set_spec: str | None = None


def _bad_answer(repo: Repository, message: str, **details: object) -> AppError:
    return AppError(
        "backend_unavailable",
        f"{message}: nothing was withdrawn",
        {"scope": repo.scope, **details},
        status_code=502,
    )


def get_record(
    client: httpx.Client,
    repo: Repository,
    identifier: str,
    *,
    sleep: Callable[[float], None] = time.sleep,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[str, dict[str, Any]] | None:
    """The record ``identifier`` if the repository still serves it, ``None`` if not."""
    params = {"verb": "GetRecord", "metadataPrefix": repo.prefix, "identifier": identifier}
    body = fetch(client, repo.url, params, sleep=sleep, deadline=deadline, clock=clock)
    root = _parse_response(body)
    error = root.find("oai:error", _NS)
    if error is not None:
        code = (error.get("code") or "").strip()
        if code == "idDoesNotExist":
            return None
        raise _bad_answer(
            repo,
            f"{repo.name} answered {code or 'an error'} when asked again for a record",
            oai_error=code,
        )
    record = root.find("oai:GetRecord/oai:record", _NS)
    header = record.find("oai:header", _NS) if record is not None else None
    if record is None or header is None:
        raise _bad_answer(repo, f"{repo.name}'s GetRecord answer holds no record")
    if _text(header.find("oai:identifier", _NS)) != identifier:
        raise _bad_answer(repo, f"{repo.name} answered another record than the one asked for")
    if header.get("status", "").strip() == "deleted":
        return None
    sets = [s for s in (_text(e) for e in header.findall("oai:setSpec", _NS)) if s]
    if repo.set_spec and repo.set_spec not in sets:
        return None  # moved to another set: outside what this source reads
    doc = repo.parser(header, record.find("oai:metadata", _NS))
    if doc is None:
        return None
    doc[SETS_FIELD] = sets or [NO_SET]
    return identifier, doc


def still_served(
    client: httpx.Client,
    repo: Repository,
    absent: Iterable[str],
    *,
    max_checked: int | None = None,
    max_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Of the records a full run did not read, those the repository still serves.

    ``absent`` are the records the active generation serves and the run
    did not read. Those still served are yielded, a page at a time, to
    join the new generation; the others are withdrawn when it is
    activated. Past ``max_checked`` records or ``max_seconds``, the run
    fails and withdraws nothing.
    """
    identifiers = sorted({rid.split("#", 1)[0] for rid in absent})
    max_checked = MAX_CHECKED if max_checked is None else max_checked
    if len(identifiers) > max_checked:
        raise AppError(
            "source_changed",
            f"{len(identifiers)} published records are no longer listed by {repo.name}: "
            f"Silene checks at most {max_checked} one by one before withdrawing them; "
            "nothing was withdrawn",
            {"scope": repo.scope, "absent": len(identifiers), "max_checked": max_checked},
            status_code=409,
        )
    seconds = CHECK_SECONDS if max_seconds is None else max_seconds
    deadline = clock() + seconds
    found: list[tuple[str, dict[str, Any]]] = []
    for identifier in identifiers:
        if clock() > deadline:
            raise _bad_answer(
                repo,
                f"The check of {repo.name}'s absent records went past its time limit",
                max_seconds=seconds,
            )
        kept = get_record(client, repo, identifier, sleep=sleep, deadline=deadline, clock=clock)
        if kept is not None:
            found.append(kept)
        if len(found) >= CHECK_PAGE:
            yield found
            found = []
    if found:
        yield found
