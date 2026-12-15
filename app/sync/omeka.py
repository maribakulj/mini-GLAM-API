"""Reading an Omeka S installation through its public REST API (lot L4, D-5).

Silene reads Omeka S anonymously: the API then serves public resources
only (registry visibility ``public_api_scope``). What it reads is still
treated as untrusted, and anything that could carry a private value is
left out on Silene's side as well (fail closed, SEC-04):

* an item, value or item set marked ``is_public: false`` is dropped (an
  anonymous answer never holds one; a key that sees everything would);
* a value linking another resource (``resource:*``) is dropped: its
  ``display_title`` is the linked resource's, which may be private;
* ``o:title`` is not read: Omeka stores the first title value there,
  private or not; the title comes from the public ``dcterms:title``
  values only;
* media and thumbnails are not read in V1 (a private primary media would
  otherwise show through the item's thumbnail);
* an item's item sets are the public ones the API lists anonymously.

Resources are read by page (``page``, ``per_page``: Omeka ignores
``offset``/``limit``), by ``o:id`` ascending, always with a bounded page
size (``per_page=0`` would return everything). A resource deleted at the
source while a run reads shifts the next pages back, and one of them
would fall between two pages: every page carries the count of what the
source shows (``Omeka-S-Total-Results``), and a run whose count moved, or
that read a different number of resources, fails (``409
source_changed``) rather than delete what it missed. A short page ends
the list. An Omeka S source is
synchronised in full: its API lists no deletions, and a record absent
from a full run is deleted (I-7).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from app.errors import AppError
from app.sync.harvest import fetch

PAGE_SIZE = 100
MAX_PAGES = 10_000
MAX_SECONDS = 6 * 3600

# The value types whose text Silene may publish; ``resource:*`` (a link to
# another resource) is never read.
_TEXT_TYPES = ("literal", "uri", "numeric:", "valuesuggest:", "customvocab:")


def api_base(url: str) -> str:
    """The ``/api`` endpoint of the installation at ``url``."""
    base = url.rstrip("/")
    return base if base.endswith("/api") else base + "/api"


def _get_list(
    client: httpx.Client,
    url: str,
    params: dict[str, str],
    sleep: Callable[[float], None],
) -> tuple[list[dict[str, Any]], int]:
    """One page of resources and the total the source announces."""
    headers: dict[str, str] = {}
    body = fetch(client, url, params, sleep=sleep, what="Omeka S", headers_out=headers)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise AppError(
            "backend_unavailable",
            "The Omeka S API did not answer JSON",
            {"scope": "omeka_s"},
            status_code=502,
        ) from exc
    if not isinstance(data, list) or not all(isinstance(d, dict) for d in data):
        raise AppError(
            "backend_unavailable",
            "The Omeka S API did not answer a list of resources",
            {"scope": "omeka_s"},
            status_code=502,
        )
    total = headers.get("omeka-s-total-results", "")
    if not total.isdigit():
        raise AppError(
            "backend_unavailable",
            "The Omeka S API did not say how many resources it holds (Omeka-S-Total-Results)",
            {"scope": "omeka_s"},
            status_code=502,
        )
    return data, int(total)


def _changed(read: int, total: int) -> AppError:
    return AppError(
        "source_changed",
        "The Omeka S catalogue changed while it was read: the synchronisation will run again",
        {"read": read, "total": total},
        status_code=409,
    )


@dataclass(frozen=True)
class Position:
    """Where a paged read stands: the next page, what was read, the total seen."""

    page: int = 1
    read: int = 0
    total: int | None = None

    def as_dict(self) -> dict[str, int | None]:
        return {"page": self.page, "read": self.read, "total": self.total}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Position:
        total = data.get("total")
        return cls(
            page=int(data.get("page", 1)),
            read=int(data.get("read", 0)),
            total=int(total) if total is not None else None,
        )


def _paged(
    client: httpx.Client,
    url: str,
    *,
    start: Position | None = None,
    per_page: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
    max_seconds: float = MAX_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[tuple[Position, list[dict[str, Any]]]]:
    """``(position after the page, resources)`` until a short page.

    Raises ``409 source_changed`` when the announced total moves, or when
    the resources read do not add up to it.
    """
    if per_page < 1:
        raise ValueError("a page holds at least one resource")
    position = start or Position()
    deadline = clock() + max_seconds
    for _ in range(max_pages):
        if clock() > deadline:
            break
        params = {
            "page": str(position.page),
            "per_page": str(per_page),
            "sort_by": "id",
            "sort_order": "asc",
        }
        resources, total = _get_list(client, url, params, sleep)
        if position.total is not None and total != position.total:
            raise _changed(position.read, total)
        position = Position(position.page + 1, position.read + len(resources), total)
        if len(resources) < per_page:
            if position.read != total:
                raise _changed(position.read, total)
            yield position, resources
            return
        yield position, resources
    raise AppError(
        "backend_unavailable",
        "The Omeka S API went past its page or time limit",
        {"scope": "omeka_s", "max_pages": max_pages},
        status_code=502,
    )


def _public(resource: dict[str, Any]) -> bool:
    # Absent means the API did not say: an anonymous answer holds public
    # resources only. ``False`` (a key that sees everything) is dropped.
    return resource.get("o:is_public") is not False


def public_item_sets(client: httpx.Client, url: str, **kwargs: Any) -> dict[str, str]:
    """The public item sets: ``{id: title}`` (the title from public values only)."""
    found: dict[str, str] = {}
    for _position, sets in _paged(client, api_base(url) + "/item_sets", **kwargs):
        for item_set in sets:
            if not _public(item_set) or not isinstance(item_set.get("o:id"), int):
                continue
            titles = values(item_set, "dcterms:title")
            found[str(item_set["o:id"])] = titles[0] if titles else str(item_set["o:id"])
    return found


def resource_classes(client: httpx.Client, url: str, **kwargs: Any) -> dict[int, str]:
    """``{o:id: term}`` of the resource classes (public vocabulary metadata)."""
    found: dict[int, str] = {}
    for _position, classes in _paged(client, api_base(url) + "/resource_classes", **kwargs):
        for cls in classes:
            if isinstance(cls.get("o:id"), int) and isinstance(cls.get("o:term"), str):
                found[cls["o:id"]] = cls["o:term"]
    return found


def _text(value: dict[str, Any]) -> str | None:
    kind = value.get("type")
    if not isinstance(kind, str) or not kind.startswith(_TEXT_TYPES):
        return None
    if value.get("is_public") is False:
        return None
    if kind == "uri" or kind.startswith("valuesuggest:"):
        label = value.get("o:label")
        target = value.get("@id")
        text = label if isinstance(label, str) and label.strip() else target
    else:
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


def flatten_item(item: dict[str, Any], vocabulary: Vocabulary) -> tuple[str, dict[str, Any]] | None:
    """One public item → ``(source_record_id, flat document)``; ``None`` to skip.

    The flat document holds named fields for the mapping profile
    ``omeka-s-dcterms-v1`` and, under ``properties``, every public property
    for the mapping proposal (MAP-01).
    """
    oid = item.get("o:id")
    if not isinstance(oid, int) or isinstance(oid, bool) or not _public(item):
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
    class_term = (
        vocabulary.classes.get(cls["o:id"])
        if isinstance(cls, dict) and isinstance(cls.get("o:id"), int)
        else None
    )
    if class_term is not None:
        doc["resource_class"] = class_term
    doc["type"] = first("dcterms:type") or class_term or "item"
    sets = item.get("o:item_set")
    if isinstance(sets, list):
        public = [
            str(s["o:id"])
            for s in sets
            if isinstance(s, dict)
            and isinstance(s.get("o:id"), int)
            and str(s["o:id"]) in vocabulary.item_sets
        ]
        if public:
            doc["item_sets"] = public
            doc["item_set_titles"] = [vocabulary.item_sets[s] for s in public]
            doc["collection"] = doc["item_set_titles"][0]
    for name, key in (("created", "o:created"), ("modified", "o:modified")):
        stamp = _date(item, key)
        if stamp is not None:
            doc[name] = stamp
    return str(oid), doc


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
