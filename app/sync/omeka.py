"""Reading an Omeka S installation through its public REST API (lot L4, D-5).

Silene reads Omeka S anonymously: the API then serves public resources
only (registry visibility ``public_api_scope``). What it reads is still
treated as untrusted, and anything that could carry a private value is
left out on Silene's side as well (fail closed, SEC-04):

* an item, value or item set marked ``is_public: false`` is dropped (an
  anonymous answer never holds one; a key that sees everything would);
* a value linking another resource (``resource:*``, or any value with a
  ``value_resource_id``) is dropped: its ``display_title`` is the linked
  resource's, which may be private;
* other values are read by their shape, whatever module made them: one
  with an ``@id`` is a URI (its label, else the URI), one with an
  ``@value`` is a literal;
* ``o:title`` is not read: Omeka stores the first title value there,
  private or not; the title comes from the public ``dcterms:title``
  values only;
* media and thumbnails are not read in V1 (a private primary media would
  otherwise show through the item's thumbnail);
* an item's item sets are the public ones the API lists anonymously.

Resources are read by page (``page``, ``per_page``: Omeka ignores
``offset``/``limit``), by ``o:id`` ascending, always with a bounded page
size (``per_page=0`` would return everything). An item deleted (or made
private) at the source while a run reads shifts the next pages back:
one item falls between two pages and is not read. A full run therefore
never withdraws on absence alone: each record the active generation
serves and the run did not read is asked for again by id
(:func:`still_public`); one the API still shows anonymously is kept,
one it no longer shows is withdrawn (I-7). An item skipped that was not
published yet (just added or made public) waits for the next run. The
read itself tolerates a catalogue that changes; it only fails
(``409 source_changed``) when what it read does not add up to the count
the last page announced (``Omeka-S-Total-Results``), which a consistent
API never answers, and when the small lists of item sets and resource
classes move while read (a set missed there would change how the items
read are published, and no later check would see it).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.errors import AppError
from app.sync.harvest import NO_SET, SETS_FIELD, fetch

PAGE_SIZE = 100
MAX_PAGES = 10_000
MAX_SECONDS = 6 * 3600
# Resources asked for by id in one request (``id[]=``, Omeka S 4.1 and 4.2).
ID_BATCH = 50
# Records checked one by one before a withdrawal, and the time it may take.
MAX_CHECKED = 100_000
CHECK_SECONDS = 3600.0


def installation_url(raw: str) -> str:
    """The installation address of an Omeka S source, as the operator typed it.

    No credentials, query string or fragment (``400 invalid_parameter``):
    nothing secret is stored in an address, and the API is always read
    anonymously. ``…/api`` or ``…/api/items`` is cut back to the
    installation. Nothing is fetched.
    """
    from app.connectors.detection import normalize_target
    from app.connectors.errors import ConnectorError

    try:
        target = normalize_target(raw)
    except ConnectorError as exc:
        raise AppError(
            "invalid_parameter", exc.message, {"field": "url"}, status_code=400
        ) from None
    parts = urlsplit(target.url)
    segments = [s for s in parts.path.split("/") if s]
    if "api" in segments:
        segments = segments[: segments.index("api")]
    path = "/" + "/".join(segments) if segments else ""
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def api_base(url: str) -> str:
    """The ``/api`` endpoint of the installation at ``url``."""
    base = url.rstrip("/")
    return base if base.endswith("/api") else base + "/api"


def _bad_answer(message: str) -> AppError:
    return AppError("backend_unavailable", message, {"scope": "omeka_s"}, status_code=502)


def _get_list(
    client: httpx.Client,
    url: str,
    params: dict[str, str | list[str]],
    sleep: Callable[[float], None],
    *,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[list[dict[str, Any]], int]:
    """One page of resources and the total the source announces."""
    headers: dict[str, str] = {}
    body = fetch(
        client,
        url,
        params,
        sleep=sleep,
        what="Omeka S",
        headers_out=headers,
        deadline=deadline,
        clock=clock,
    )
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _bad_answer("The Omeka S API did not answer JSON") from exc
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        raise _bad_answer("The Omeka S API did not answer a list of resources")
    total = headers.get("omeka-s-total-results", "")
    if not total.isdigit():
        raise _bad_answer(
            "The Omeka S API did not say how many resources it holds (Omeka-S-Total-Results)"
        )
    return data, int(total)


def _changed(read: int, total: int) -> AppError:
    return AppError(
        "source_changed",
        "The Omeka S catalogue changed while it was read: nothing was withdrawn; "
        "run the synchronisation again",
        {"read": read, "total": total},
        status_code=409,
    )


@dataclass(frozen=True)
class Position:
    """Where a paged read stands: the next page, what was read, the total seen.

    ``done``: the last page was read (a resumed run reads no page again).
    """

    page: int = 1
    read: int = 0
    total: int | None = None
    done: bool = False

    def as_dict(self) -> dict[str, int | bool | None]:
        out: dict[str, int | bool | None] = {
            "page": self.page,
            "read": self.read,
            "total": self.total,
        }
        if self.done:
            out["done"] = True
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Position:
        total = data.get("total")
        return cls(
            page=int(data.get("page", 1)),
            read=int(data.get("read", 0)),
            total=int(total) if total is not None else None,
            done=bool(data.get("done", False)),
        )


def _paged(
    client: httpx.Client,
    url: str,
    *,
    start: Position | None = None,
    per_page: int | None = None,
    max_pages: int = MAX_PAGES,
    max_seconds: float = MAX_SECONDS,
    deadline: float | None = None,
    strict: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[tuple[Position, list[dict[str, Any]]]]:
    """``(position after the page, resources)`` until a short page.

    Stops at ``max_pages``, after ``max_seconds`` or at ``deadline`` (a
    ``clock()`` value), whichever comes first. Raises ``409
    source_changed`` when what was read does not add up to the total the
    last page announced and, with ``strict``, as soon as the announced
    total moves.
    """
    per_page = PAGE_SIZE if per_page is None else per_page
    if per_page < 1:
        raise ValueError("a page holds at least one resource")
    position = start or Position()
    if position.done:
        return
    limit = clock() + max_seconds
    if deadline is not None:
        limit = min(limit, deadline)
    for _ in range(max_pages):
        if clock() > limit:
            break
        params: dict[str, str | list[str]] = {
            "page": str(position.page),
            "per_page": str(per_page),
            "sort_by": "id",
            "sort_order": "asc",
        }
        resources, total = _get_list(client, url, params, sleep, deadline=limit, clock=clock)
        if strict and position.total is not None and total != position.total:
            raise _changed(position.read, total)
        read = position.read + len(resources)
        if len(resources) < per_page:
            if read != total:
                raise _changed(read, total)
            yield Position(position.page + 1, read, total, done=True), resources
            return
        position = Position(position.page + 1, read, total)
        yield position, resources
    raise AppError(
        "backend_unavailable",
        "The Omeka S API went past its page or time limit",
        {"scope": "omeka_s", "max_pages": max_pages},
        status_code=502,
    )


def by_ids(
    client: httpx.Client,
    url: str,
    kind: str,
    ids: Iterable[int],
    *,
    batch: int | None = None,
    deadline: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[dict[str, Any]]]:
    """The resources of ``kind`` (``items``, ``item_sets``...) the API shows among ``ids``.

    One request per ``batch`` ids (``id[]=``). An id the API does not
    show anonymously (private, deleted) is simply absent. An answer
    holding a resource that was not asked for (an API that ignores the
    filter) is an error, never a partial answer.
    """
    batch = ID_BATCH if batch is None else batch
    wanted = sorted(set(ids))
    endpoint = api_base(url) + "/" + kind
    for offset in range(0, len(wanted), batch):
        if deadline is not None and clock() > deadline:
            raise AppError(
                "backend_unavailable",
                "The Omeka S API went past its time limit",
                {"scope": "omeka_s"},
                status_code=502,
            )
        chunk = wanted[offset : offset + batch]
        params: dict[str, str | list[str]] = {
            "id[]": [str(i) for i in chunk],
            "per_page": str(len(chunk)),
            "page": "1",
        }
        resources, total = _get_list(
            client, endpoint, params, sleep, deadline=deadline, clock=clock
        )
        asked = set(chunk)
        if total > len(chunk) or any(r.get("o:id") not in asked for r in resources):
            raise _bad_answer("The Omeka S API did not filter its answer by id (id[])")
        yield resources


def is_public(resource: dict[str, Any]) -> bool:
    """Absent means the API did not say: an anonymous answer holds public
    resources only. ``False`` (a key that sees everything) is dropped."""
    return resource.get("o:is_public") is not False


def _oid(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _set_title(item_set: dict[str, Any]) -> str:
    titles = values(item_set, "dcterms:title")
    return titles[0] if titles else str(item_set["o:id"])


def public_item_sets(client: httpx.Client, url: str, **kwargs: Any) -> dict[str, str]:
    """The public item sets: ``{id: title}`` (the title from public values only).

    The list is read whole and must not move while read (``strict``): a
    set missed here would change how the items read are published.
    """
    found: dict[str, str] = {}
    for _position, sets in _paged(client, api_base(url) + "/item_sets", strict=True, **kwargs):
        for item_set in sets:
            if is_public(item_set) and _oid(item_set.get("o:id")) is not None:
                found[str(item_set["o:id"])] = _set_title(item_set)
    return found


def items_in_set(
    client: httpx.Client,
    url: str,
    set_id: str,
    per_page: int,
    *,
    sleep: Callable[[float], None] = time.sleep,
    deadline: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[list[dict[str, Any]], int]:
    """The first public items of item set ``set_id`` and how many it holds (lot L6-f).

    Omeka S counts them itself (``Omeka-S-Total-Results``), anonymously:
    a measured count, public items only.
    """
    params: dict[str, str | list[str]] = {
        "item_set_id": str(set_id),
        "page": "1",
        "per_page": str(max(1, per_page)),
        "sort_by": "id",
        "sort_order": "asc",
    }
    return _get_list(
        client, api_base(url) + "/items", params, sleep, deadline=deadline, clock=clock
    )


def resource_classes(client: httpx.Client, url: str, **kwargs: Any) -> dict[int, str]:
    """``{o:id: term}`` of the resource classes (public vocabulary metadata)."""
    found: dict[int, str] = {}
    for _position, classes in _paged(
        client, api_base(url) + "/resource_classes", strict=True, **kwargs
    ):
        for cls in classes:
            oid = _oid(cls.get("o:id"))
            if oid is not None and isinstance(cls.get("o:term"), str):
                found[oid] = cls["o:term"]
    return found


def _text(value: dict[str, Any]) -> str | None:
    """The public text of one value, read by its shape (any data type module)."""
    kind = value.get("type")
    if not isinstance(kind, str) or value.get("is_public") is False:
        return None
    if kind.startswith("resource") or "value_resource_id" in value:
        return None  # a link: the linked resource's title may be private
    text: Any
    if "@id" in value:  # a URI: ``uri``, ``valuesuggest:*``, ``customvocab:*``...
        label = value.get("o:label")
        text = label if isinstance(label, str) and label.strip() else value.get("@id")
    else:  # a literal: ``literal``, ``numeric:*``, a suggested or custom term...
        text = value.get("@value")
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        text = str(text)
    return text.strip() if isinstance(text, str) and text.strip() else None


def values(resource: dict[str, Any], term: str) -> list[str]:
    """The public text values of property ``term`` (``dcterms:title``...)."""
    raw = resource.get(term)
    if not isinstance(raw, list):
        return []
    out = []
    for value in raw:
        if isinstance(value, dict):
            text = _text(value)
            if text is not None:
                out.append(text)
    return out


def _terms(resource: dict[str, Any]) -> dict[str, list[str]]:
    """Every property ``prefix:local`` with at least one public text value."""
    out: dict[str, list[str]] = {}
    for key in resource:
        if ":" not in key or key.startswith(("o:", "o-", "@")):
            continue
        found = values(resource, key)
        if found:
            out[key] = found
    return out


def _date(resource: dict[str, Any], key: str) -> str | None:
    value = resource.get(key)
    if isinstance(value, dict) and isinstance(value.get("@value"), str):
        return str(value["@value"])
    return None


@dataclass(frozen=True)
class Vocabulary:
    """What an item refers to and a job reads once: public sets, classes."""

    item_sets: dict[str, str]
    classes: dict[int, str]


def referenced_vocabulary(
    client: httpx.Client, url: str, items: list[dict[str, Any]], **kwargs: Any
) -> Vocabulary:
    """The public item sets and the classes ``items`` refer to, asked for by id.

    For a sample: a few requests instead of every item set of the
    installation. ``kwargs`` go to :func:`by_ids`.
    """
    set_ids: set[int] = set()
    class_ids: set[int] = set()
    for item in items:
        if not is_public(item):
            continue
        sets = item.get("o:item_set")
        for ref in sets if isinstance(sets, list) else []:
            oid = _oid(ref.get("o:id")) if isinstance(ref, dict) else None
            if oid is not None:
                set_ids.add(oid)
        cls = item.get("o:resource_class")
        oid = _oid(cls.get("o:id")) if isinstance(cls, dict) else None
        if oid is not None:
            class_ids.add(oid)
    item_sets: dict[str, str] = {}
    for found in by_ids(client, url, "item_sets", set_ids, **kwargs):
        for item_set in found:
            if is_public(item_set):
                item_sets[str(item_set["o:id"])] = _set_title(item_set)
    classes: dict[int, str] = {}
    for found in by_ids(client, url, "resource_classes", class_ids, **kwargs):
        for cls in found:
            if isinstance(cls.get("o:term"), str):
                classes[cls["o:id"]] = cls["o:term"]
    return Vocabulary(item_sets, classes)


def flatten_item(item: dict[str, Any], vocabulary: Vocabulary) -> tuple[str, dict[str, Any]] | None:
    """One public item → ``(source_record_id, flat document)``; ``None`` to skip.

    The flat document holds named fields for the mapping profile
    ``omeka-s-dcterms-v1`` and, under ``properties``, every public property
    for the mapping proposal (MAP-01).
    """
    oid = _oid(item.get("o:id"))
    if oid is None or not is_public(item):
        return None
    terms = _terms(item)
    doc: dict[str, Any] = {"id": str(oid), "properties": terms}

    def first(term: str) -> str | None:
        found = terms.get(term)
        return found[0] if found else None

    def many(term: str) -> list[str]:
        return list(terms.get(term, []))

    title = first("dcterms:title")
    if title is not None:
        doc["title"] = title
    descriptions = many("dcterms:description")
    if descriptions:
        doc["description"] = "\n\n".join(descriptions)
    for name, term in (
        ("creators", "dcterms:creator"),
        ("contributors", "dcterms:contributor"),
        ("subjects", "dcterms:subject"),
        ("languages", "dcterms:language"),
        ("identifiers", "dcterms:identifier"),
    ):
        found = many(term)
        if found:
            doc[name] = found
    for name, term in (
        ("date", "dcterms:date"),
        ("publisher", "dcterms:publisher"),
        ("rights", "dcterms:rights"),
    ):
        value = first(term)
        if value is not None:
            doc[name] = value
    cls = item.get("o:resource_class")
    class_id = _oid(cls.get("o:id")) if isinstance(cls, dict) else None
    class_term = vocabulary.classes.get(class_id) if class_id is not None else None
    if class_term is not None:
        doc["resource_class"] = class_term
    doc["type"] = first("dcterms:type") or class_term or "item"
    sets = item.get("o:item_set")
    if isinstance(sets, list):
        public = [
            str(s["o:id"])
            for s in sets
            if isinstance(s, dict)
            and _oid(s.get("o:id")) is not None
            and str(s["o:id"]) in vocabulary.item_sets
        ]
        if public:
            doc["item_sets"] = public
            doc["item_set_titles"] = [vocabulary.item_sets[s] for s in public]
            doc["collection"] = doc["item_set_titles"][0]
        # The public item sets, for the collections of the scope (I-37).
        doc[SETS_FIELD] = public or [NO_SET]
    else:
        doc[SETS_FIELD] = [NO_SET]
    for name, key in (("created", "o:created"), ("modified", "o:modified")):
        stamp = _date(item, key)
        if stamp is not None:
            doc[name] = stamp
    return str(oid), doc


def raw_item_pages(client: httpx.Client, url: str, **kwargs: Any) -> Iterator[list[dict[str, Any]]]:
    """The items as the API serves them, by page (a sample flattens them later)."""
    for _position, items in _paged(client, api_base(url) + "/items", **kwargs):
        yield items


def item_pages(
    client: httpx.Client,
    url: str,
    vocabulary: Vocabulary,
    *,
    start: Position | None = None,
    **kwargs: Any,
) -> Iterator[tuple[Position, list[tuple[str, dict[str, Any]]]]]:
    """``(position after the page, [(source_record_id, flat document)])`` of the public items."""
    for position, items in _paged(client, api_base(url) + "/items", start=start, **kwargs):
        flat = [f for f in (flatten_item(item, vocabulary) for item in items) if f is not None]
        yield position, flat


def still_public(
    client: httpx.Client,
    url: str,
    vocabulary: Vocabulary,
    record_ids: Iterable[str],
    *,
    max_checked: int | None = None,
    max_seconds: float | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Of the published records a full run did not read, those still public.

    Each is asked for again by id, anonymously, by batches: what the API
    shows is a public item a shifted page skipped (flattened as usual, to
    be kept); what it does not show (``404`` alone, private, deleted) is
    a confirmed withdrawal. Past ``max_checked`` records or
    ``max_seconds``, the run fails and withdraws nothing.
    """
    max_checked = MAX_CHECKED if max_checked is None else max_checked
    max_seconds = CHECK_SECONDS if max_seconds is None else max_seconds
    ids = sorted({int(r) for r in record_ids if r.isascii() and r.isdigit()})
    if len(ids) > max_checked:
        raise AppError(
            "source_changed",
            f"{len(ids)} published records are no longer listed by the Omeka S API: Silene "
            f"checks at most {max_checked} one by one before withdrawing them; nothing was "
            "withdrawn",
            {"absent": len(ids), "max_checked": max_checked},
            status_code=409,
        )
    deadline = clock() + max_seconds
    for found in by_ids(client, url, "items", ids, deadline=deadline, sleep=sleep, clock=clock):
        yield [f for f in (flatten_item(item, vocabulary) for item in found) if f is not None]
