"""A bounded sample of a declared source, read without writing anything (MAP-01).

The sample is read the way a synchronisation reads the source (same
parsers, same anonymous Omeka S client, same filtering of private values
by :func:`app.sync.omeka.flatten_item`), then kept in memory for the
request only: it is never written to the store, logged or persisted.

* target 100 records, at most :data:`MAX_LIMIT`;
* one deadline, :data:`MAX_SECONDS`, for the whole sample: every request
  of it, and every ``Retry-After`` wait (a wait that would end past it is
  not waited: ``503 backend_unavailable``);
* OAI-PMH: ``ListRecords`` pages until the sample is full, at most
  :data:`MAX_PAGES` pages;
* Koha (lot L5-d): its version is proven first (nothing is read at
  level D, I-42), then its MARCXML pages as for OAI-PMH, item and local
  fields dropped;
* SRU: the explain, then ``cql.allRecords`` pages until the sample is
  full, with the record schema checks of a synchronisation;
* CollectiveAccess (lot L5-i): with the source's dedicated account, the
  public objects by page, read as a synchronisation reads them;
* Omeka S: the public items, by page, until the sample is full; then the
  public item sets and the classes these items refer to, asked for by id
  (never the whole list of item sets);
* a file source has no stored file to read (its upload is removed once
  its job ends): ``409 sample_unavailable``; the simple assistant (lot
  L6-f) samples the file it keeps until the copy (``file_path``).

A sample proves nothing about the records it did not read: neither the
absence of private data nor the global uniqueness of an identifier.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.errors import AppError
from app.importers import OAIPMH_KINDS
from app.network.egress import Perimeter, SourceClient, source_client

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
# OAI-PMH pages read at most for one sample, and seconds for one sample.
MAX_PAGES = 50
MAX_SECONDS = 120.0


def default_client(params: dict[str, Any]) -> SourceClient:
    """An anonymous client, as a synchronisation job uses (no redirects).

    Within the source's declared perimeter, which ``params`` carry (I-60).
    """
    perimeter = Perimeter.of(params.get("url"), str(params.get("address_scope") or "auto"))
    return source_client(perimeter=perimeter, timeout=30.0)


@dataclass(frozen=True)
class Sample:
    """Records read from one source: ``(source_record_id, document)`` pairs."""

    kind: str
    records: list[tuple[str, dict[str, Any]]]


def _unavailable(kind: str) -> AppError:
    return AppError(
        "sample_unavailable",
        "Silene keeps no copy of an uploaded file: a file source cannot be sampled",
        {"kind": kind},
        status_code=409,
    )


def _oai(
    client: SourceClient,
    params: dict[str, Any],
    limit: int,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> list[tuple[str, dict[str, Any]]]:
    from app.sync.harvest import harvest_pages
    from app.sync.koha import check_generic_source
    from app.sync.task import _oai_parser

    check_generic_source(str(params["url"]), client=client)
    out: list[tuple[str, dict[str, Any]]] = []
    pages = harvest_pages(
        client,
        str(params["url"]),
        metadata_prefix=str(params.get("metadata_prefix") or "oai_dc"),
        set_spec=params.get("set_spec") or None,
        parser=_oai_parser(
            str(params.get("parser") or "dc"), str(params.get("marc_flavor") or "marc21")
        ),
        sleep=sleep,
        max_seconds=MAX_SECONDS,
        deadline=deadline,
        clock=clock,
    )
    for count, page in enumerate(pages, start=1):
        out.extend(page.upserts)
        if len(out) >= limit or count >= MAX_PAGES:
            break  # nothing more is requested
    return out[:limit]


def _collectiveaccess(
    client: SourceClient,
    params: dict[str, Any],
    limit: int,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> list[tuple[str, dict[str, Any]]]:
    """The first public objects of a CollectiveAccess source, as its synchronisation reads them.

    With the dedicated account of this source, ``checkAccess`` sent and
    every row's access read again; the level is assessed first (at D
    nothing is read, I-42).
    """
    from app.importers.source_credentials import load_credential
    from app.sync import collectiveaccess as ca
    from app.sync.koha import refuse_unreadable

    url = str(params["url"])
    credential = load_credential(int(params["source"]), str(params["source_created_at"]), url)
    public = ca.public_codes(params.get("public_codes"))
    session = ca.Session(client, url, credential)
    refuse_unreadable(ca.assess(session))
    out: list[tuple[str, dict[str, Any]]] = []
    pages = ca.object_pages(
        session, public, page_size=min(limit, ca.PAGE_SIZE), max_seconds=MAX_SECONDS, clock=clock
    )
    for count, (_position, objects) in enumerate(pages, start=1):
        out.extend(objects)
        if len(out) >= limit or count >= MAX_PAGES or clock() > deadline:
            break  # nothing more is requested
    return out[:limit]


def _atom(
    client: SourceClient,
    params: dict[str, Any],
    limit: int,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> list[tuple[str, dict[str, Any]]]:
    """The first records of an AtoM source, read as its synchronisation reads them.

    The level is assessed first: at D nothing is read (I-42).
    """
    from app.sync import atom
    from app.sync.harvest import harvest_pages

    url = str(params["url"])
    atom.refuse_unreadable(atom.assess(url, client=client, budget=atom.CHECK_BUDGET))
    out: list[tuple[str, dict[str, Any]]] = []
    pages = harvest_pages(
        client,
        url,
        metadata_prefix=atom.PREFIX,
        set_spec=params.get("set_spec") or None,
        sleep=sleep,
        max_seconds=MAX_SECONDS,
        deadline=deadline,
        clock=clock,
    )
    for count, page in enumerate(pages, start=1):
        out.extend(page.upserts)
        if len(out) >= limit or count >= MAX_PAGES:
            break  # nothing more is requested
    return out[:limit]


def _koha(
    client: SourceClient,
    params: dict[str, Any],
    limit: int,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> list[tuple[str, dict[str, Any]]]:
    """The first records of a Koha source, read as its synchronisation reads them.

    The version is proven first: at D nothing is read (I-42). The MARC
    flavour may still be unconfirmed: each document keeps the evidence
    the assistant proposes it from (``@marc_flavour``, never published).
    """
    from app.sync import koha
    from app.sync.harvest import harvest_pages

    url = str(params["url"])
    flavour = str(params.get("marc_flavor") or "") or None
    koha.refuse_unreadable(
        koha.assess(koha.KOHA, url, client=client, variant=flavour, budget=koha.CHECK_BUDGET)
    )
    set_spec = params.get("set_spec") or None
    chosen = koha.choose_prefix(client, url, set_spec=set_spec, sleep=sleep)
    out: list[tuple[str, dict[str, Any]]] = []
    pages = harvest_pages(
        client,
        url,
        metadata_prefix=chosen.prefix,
        set_spec=set_spec,
        parser=koha.record_parser(False),
        sleep=sleep,
        max_seconds=MAX_SECONDS,
        deadline=deadline,
        clock=clock,
    )
    for count, page in enumerate(pages, start=1):
        out.extend(page.upserts)
        if len(out) >= limit or count >= MAX_PAGES:
            break  # nothing more is requested
    return out[:limit]


def _omeka(
    client: SourceClient,
    params: dict[str, Any],
    limit: int,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> list[tuple[str, dict[str, Any]]]:
    from app.sync import omeka

    url = str(params["url"])
    kwargs: dict[str, Any] = {"sleep": sleep, "deadline": deadline, "clock": clock}
    items: list[dict[str, Any]] = []
    # A page no larger than the sample needs (and than a sync page).
    per_page = min(omeka.PAGE_SIZE, max(limit, 20))
    for page in omeka.raw_item_pages(client, url, per_page=per_page, **kwargs):
        items.extend(page)
        if sum(1 for item in items if omeka.is_public(item)) >= limit:
            break  # nothing more is requested
    vocabulary = omeka.referenced_vocabulary(client, url, items, **kwargs)
    out = [f for f in (omeka.flatten_item(item, vocabulary) for item in items) if f is not None]
    return out[:limit]


def _sru(
    client: SourceClient,
    params: dict[str, Any],
    limit: int,
    sleep: Callable[[float], None],
    deadline: float,
    clock: Callable[[], float],
) -> list[tuple[str, dict[str, Any]]]:
    """The first records of one SRU database, read as its synchronisation reads them."""
    from app.sync import sru
    from app.sync.harvest import NO_SET, SETS_FIELD

    url = str(params["url"])
    fmt = sru.check_record_format(params.get("record_format"))
    database = sru.database_name(url)
    kwargs: dict[str, Any] = {"sleep": sleep, "deadline": deadline, "clock": clock}
    info = sru.explain(client, url, **kwargs)
    out: list[tuple[str, dict[str, Any]]] = []
    pages = sru.record_pages(
        client, url, info, fmt, page_size=min(limit, sru.PAGE_SIZE), max_pages=MAX_PAGES, **kwargs
    )
    for page in pages:
        for rid, doc in page.documents:
            doc[SETS_FIELD] = [database or NO_SET]
            out.append((rid, doc))
        if len(out) >= limit:
            break  # nothing more is requested
    return out[:limit]


def _file(params: dict[str, Any], limit: int) -> list[tuple[str, dict[str, Any]]]:
    """The first records of a file the assistant keeps until its copy (lot L6-f)."""
    from itertools import islice

    from app.runtime_paths import staged_file
    from app.sync.files import iter_path

    try:
        path = staged_file(params["file_path"])
    except AppError:
        raise _unavailable(str(params.get("file_format") or "file")) from None
    if not path.is_file():
        raise _unavailable(str(params.get("file_format") or "file"))
    # Closed once the first records are read: the file is not held open.
    with contextlib.closing(iter_path(str(params.get("file_format") or ""), path)) as records:
        return list(islice(records, limit))


def sample_source(
    kind: str,
    params: dict[str, Any],
    limit: int = DEFAULT_LIMIT,
    *,
    client_factory: Callable[[], SourceClient] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Sample:
    """Read up to ``limit`` records of a pulled source described by job ``params``.

    ``params`` are those a synchronisation job of the source takes
    (``url``, and for OAI-PMH ``parser``, ``metadata_prefix``,
    ``set_spec``, ``marc_flavor``). Network failures raise the
    :class:`AppError` the readers raise (``backend_unavailable``...).
    """
    limit = max(1, min(int(limit), MAX_LIMIT))
    if params.get("file_path"):
        return Sample(kind, _file(params, limit))
    if kind == "omeka_s":
        reader = _omeka
    elif kind in OAIPMH_KINDS:
        reader = _oai
    elif kind == "sru":
        reader = _sru
    elif kind == "koha":
        reader = _koha
    elif kind == "atom":
        reader = _atom
    elif kind == "collectiveaccess":
        reader = _collectiveaccess
    else:
        raise _unavailable(kind)
    if not params.get("url"):
        raise _unavailable(kind)
    factory = client_factory or (lambda: default_client(params))
    deadline = clock() + MAX_SECONDS
    with factory() as client:
        return Sample(kind, reader(client, params, limit, sleep, deadline, clock))
