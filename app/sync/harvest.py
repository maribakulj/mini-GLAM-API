"""Page-by-page OAI-PMH harvest for the mirror (decision D-2, SYN-03 to SYN-05).

Unlike the import of the frozen importers, a harvest here yields one
:class:`HarvestedPage` per OAI response, so the sync task writes a page
and its checkpoint in one transaction and can stop between two pages.

* the key of a record is ``(source, OAI header identifier)`` (SYN-03);
  a hierarchical record (EAD) yielding several documents keys the others
  ``<identifier>#<document id>``;
* ``status="deleted"`` headers become deletions (SYN-05);
* ``from``/``until`` select a window; an incremental harvest starts at the
  previous ``responseDate`` minus an overlap (SYN-04), at the repository's
  granularity;
* ``503``/``429`` with ``Retry-After`` is waited for (bounded), then retried;
* a resumption token seen twice aborts (a cycle), and so does
  ``badResumptionToken``: the window must then be restarted explicitly.
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from app.errors import AppError
from app.importers.oaipmh import (
    _NS,
    MAX_RESPONSE_BYTES,
    RecordParser,
    _detect_oaipmh_error,
    _parse_response,
    _text,
    _too_large,
    dc_record_to_doc,
)

MAX_RETRIES = 5
MAX_WAIT_SECONDS = 120.0
DEFAULT_WAIT_SECONDS = 10.0
DEFAULT_OVERLAP_SECONDS = 300
# A repository is a third party: a hostile or broken one must not keep a
# harvest (and its job) alive forever with endless pages of fresh tokens
# (audit 2026-12, P3.9).
MAX_PAGES = 10_000
MAX_HARVEST_SECONDS = 6 * 3600.0


@dataclass
class HarvestedPage:
    """One OAI response: records to write, identifiers to delete, what follows."""

    upserts: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    deletions: list[str] = field(default_factory=list)
    # The token of the *next* page; ``None`` on the last one.
    token: str | None = None
    response_date: str | None = None


def _retry_after(value: str | None) -> float:
    if not value:
        return DEFAULT_WAIT_SECONDS
    value = value.strip()
    if value.isdigit():
        seconds = float(value)
    else:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return DEFAULT_WAIT_SECONDS
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return max(0.0, min(seconds, MAX_WAIT_SECONDS))


# The ``scope`` an error of each kind of source carries.
_SCOPES = {"OAI-PMH": "oaipmh", "Omeka S": "omeka_s", "SRU": "sru"}


def fetch(
    client: httpx.Client,
    url: str,
    params: Mapping[str, str | Sequence[str]],
    *,
    max_bytes: int = MAX_RESPONSE_BYTES,
    sleep: Callable[[float], None] = time.sleep,
    what: str = "OAI-PMH",
    headers_out: dict[str, str] | None = None,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> bytes:
    """GET with a size cap, waiting out ``503``/``429`` ``Retry-After`` (bounded).

    ``what`` names the source in errors (``OAI-PMH``, ``Omeka S``, ``SRU``);
    ``headers_out`` receives the answer's headers, lower-cased. With a
    ``deadline`` (a ``clock()`` value), a wait that would end past it is
    not waited: ``503 backend_unavailable`` at once.
    """
    scope = _SCOPES.get(what, "oaipmh")
    for attempt in range(MAX_RETRIES + 1):
        try:
            with client.stream("GET", url, params=params) as resp:
                if resp.status_code in {429, 503} and attempt < MAX_RETRIES:
                    wait = _retry_after(resp.headers.get("retry-after"))
                    resp.close()
                    if deadline is not None and clock() + wait > deadline:
                        raise AppError(
                            "backend_unavailable",
                            f"The {what} source asked to wait past the time limit",
                            {"scope": scope, "retry_after": wait},
                            status_code=503,
                        )
                    sleep(wait)
                    continue
                resp.raise_for_status()
                if headers_out is not None:
                    headers_out.update({k.lower(): v for k, v in resp.headers.items()})
                declared = resp.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > max_bytes:
                    raise _too_large(max_bytes)
                chunks: list[bytes] = []
                size = 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise _too_large(max_bytes)
                    chunks.append(chunk)
                return b"".join(chunks)
        except httpx.HTTPError as exc:
            raise AppError(
                "backend_unavailable",
                f"{what} request failed: {type(exc).__name__}",
                {"scope": scope},
                status_code=502,
            ) from exc
    raise AppError(
        "backend_unavailable",
        f"The {what} source kept answering 'retry later'",
        {"scope": scope, "retries": MAX_RETRIES},
        status_code=503,
    )


def incremental_from(previous_response_date: str, granularity: str, overlap_seconds: int) -> str:
    """The ``from`` of an incremental harvest: the last ``responseDate`` minus an overlap.

    Re-reading a few records is harmless (an upsert); missing one is not.
    At day granularity the overlap is a whole day.
    """
    stamp = datetime.fromisoformat(previous_response_date.replace("Z", "+00:00"))
    if granularity == "YYYY-MM-DD":
        return (stamp - timedelta(days=1)).date().isoformat()
    moved = stamp - timedelta(seconds=max(0, overlap_seconds))
    return moved.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _keyed(header_id: str, docs: list[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
    if len(docs) == 1:
        return [(header_id, docs[0])]
    out = []
    for index, doc in enumerate(docs):
        suffix = str(doc.get("id") or index)
        out.append((header_id if index == 0 else f"{header_id}#{suffix}", doc))
    return out


# The sets a harvested record belongs to, as the repository lists them in
# its header, or ``NO_SET`` (decision I-37: a collection predicate selects
# them; ``@`` cannot start a setSpec, nor a source field Silene reads).
SETS_FIELD = "@sets"
NO_SET = "@none"


def parse_page(root: ET.Element, parser: RecordParser) -> HarvestedPage:
    page = HarvestedPage(response_date=_text(root.find("oai:responseDate", _NS)) or None)
    error = root.find("oai:error", _NS)
    if error is not None:
        code = (error.get("code") or "").strip()
        if code == "noRecordsMatch":
            return page
        if code == "badResumptionToken":
            raise AppError(
                "bad_resumption_token",
                "The repository no longer accepts the resumption token: restart the window",
                {"scope": "oaipmh"},
                status_code=502,
            )
        _detect_oaipmh_error(root)
    records = root.find("oai:ListRecords", _NS)
    if records is None:
        return page
    for record in records.findall("oai:record", _NS):
        header = record.find("oai:header", _NS)
        if header is None:
            continue
        header_id = _text(header.find("oai:identifier", _NS))
        if not header_id:
            continue
        if header.get("status", "").strip() == "deleted":
            page.deletions.append(header_id)
            continue
        produced = parser(header, record.find("oai:metadata", _NS))
        docs = [d for d in (produced if isinstance(produced, list) else [produced]) if d]
        sets = [s for s in (_text(e) for e in header.findall("oai:setSpec", _NS)) if s]
        for doc in docs:
            doc[SETS_FIELD] = sets or [NO_SET]
        page.upserts.extend(_keyed(header_id, docs))
    token_el = records.find("oai:resumptionToken", _NS)
    page.token = (_text(token_el) or None) if token_el is not None else None
    return page


def harvest_pages(
    client: httpx.Client,
    url: str,
    *,
    metadata_prefix: str = "oai_dc",
    set_spec: str | None = None,
    from_: str | None = None,
    until: str | None = None,
    token: str | None = None,
    parser: RecordParser | None = None,
    sleep: Callable[[float], None] = time.sleep,
    max_pages: int = MAX_PAGES,
    max_seconds: float = MAX_HARVEST_SECONDS,
    clock: Callable[[], float] = time.monotonic,
    deadline: float | None = None,
) -> Iterator[HarvestedPage]:
    """``ListRecords`` page by page, from ``token`` when resuming.

    At most ``max_pages`` pages and ``max_seconds`` per call (or until
    ``deadline``, a ``clock()`` value, if sooner): past either, the
    harvest stops with an error instead of running forever (P3.9); a
    ``Retry-After`` that would end past it is not waited.
    """
    parse = parser or dc_record_to_doc
    deadline = min(clock() + max_seconds, deadline if deadline is not None else float("inf"))
    pages = 0
    if token:
        params = {"verb": "ListRecords", "resumptionToken": token}
    else:
        params = {"verb": "ListRecords", "metadataPrefix": metadata_prefix}
        if set_spec:
            params["set"] = set_spec
        if from_:
            params["from"] = from_
        if until:
            params["until"] = until
    seen: set[str] = {token} if token else set()
    while True:
        if pages >= max_pages or clock() >= deadline:
            raise AppError(
                "backend_unavailable",
                "The OAI-PMH harvest went past its page or time limit: harvest stopped",
                {"scope": "oaipmh", "max_pages": max_pages, "max_seconds": max_seconds},
                status_code=502,
            )
        pages += 1
        body = fetch(client, url, params, sleep=sleep, deadline=deadline, clock=clock)
        page = parse_page(_parse_response(body), parse)
        if page.token and page.token in seen:
            raise AppError(
                "backend_unavailable",
                "The OAI-PMH repository repeated a resumption token: harvest stopped",
                {"scope": "oaipmh"},
                status_code=502,
            )
        yield page
        if not page.token:
            return
        seen.add(page.token)
        params = {"verb": "ListRecords", "resumptionToken": page.token}
