"""Screen 2: the collections, and the publication scope (spec V1 §5.2; decision I-37).

Silene copies the whole source; the collections ticked here are the
publication scope. Every collection of the source is declared in
``publication.scope.collections`` with its predicate on the record's
``@sets`` (the OAI sets or public Omeka S item sets it belongs to,
``@none`` for none), and ``published`` says which ones are served. The
copy keeps them all: ticking or unticking a collection changes what is
served, as a new revision, without a new copy (the projection does not
change).

What the list shows, bounded:

* Omeka S: its public item sets; each measured by the API itself
  (``Omeka-S-Total-Results`` of its items), with a few titles;
* OAI-PMH: its sets (``ListSets``), each with the first page of its
  records: a count when the repository says it (``completeListSize``, or
  a single page), a few titles;
* a file: one collection, the file, counted when it was read.

"Records without collection" is an entry like the others. Its count, as
every count, is shown measured only (by the source, or by the copy):
never a subtraction of the per-collection counts (§13.1, I-37). Nothing
is preselected (INS-05); passing needs one collection at least, a
collection known to be empty being accepted explicitly (§5.2).
"""

from __future__ import annotations

import hashlib
import re
import time
from collections.abc import Callable
from typing import Any

import httpx

from app.admin_ui.assistant.source import KOHA_KIND, OAI_KIND, OMEKA_KIND
from app.admin_ui.assistant.state import AssistantState, Listed
from app.config.models import AppConfig
from app.dependencies import container
from app.errors import AppError
from app.network.egress import Perimeter, source_client
from app.sync.harvest import NO_SET, SETS_FIELD

# Collections listed at most (the scope holds 100, "without collection" included).
MAX_LISTED = 99
# Collections measured one by one (a request each), and the time for all.
MAX_MEASURED = 20
LIST_SECONDS = 30.0
EXAMPLES = 3
NONE_ID = "none"
ALL_ID = "all"
FILE_ID = "file"
_ID_CHARS = re.compile(r"[^A-Za-z0-9_.-]")


def default_client(src: Any) -> httpx.Client:
    """An anonymous client, as a synchronisation reads ``src`` (no redirects, I-60)."""
    return source_client(
        perimeter=Perimeter.of(src.url, src.address_scope),
        timeout=15.0,
        headers={"User-Agent": "Silene"},
    )


def collection_id(spec: str) -> str:
    """A collection id (``publication.scope``) for a set's spec, stable and valid."""
    clean = _ID_CHARS.sub("-", spec).strip("-.")[:40] or "set"
    if clean != spec or len(spec) > 40:
        clean = f"{clean}-{hashlib.sha256(spec.encode('utf-8')).hexdigest()[:8]}"
    return f"set-{clean}"


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def _omeka_title(item: dict[str, Any]) -> str | None:
    from app.sync import omeka

    titles = omeka.values(item, "dcterms:title")
    return titles[0][:200] if titles else None


def _list_omeka(client: httpx.Client, url: str, deadline: float) -> list[Listed]:
    from app.sync import omeka

    sets = omeka.public_item_sets(client, url, deadline=deadline)
    listed: list[Listed] = []
    for position, (set_id, title) in enumerate(list(sets.items())[:MAX_LISTED]):
        count: int | None = None
        examples: list[str] = []
        if position < MAX_MEASURED and time.monotonic() < deadline:
            items, total = omeka.items_in_set(client, url, set_id, EXAMPLES, deadline=deadline)
            count = total
            examples = [t for t in (_omeka_title(i) for i in items if omeka.is_public(i)) if t]
        listed.append(Listed(collection_id(set_id), title[:200], set_id, count, examples))
    return listed


def _oai_root(client: httpx.Client, url: str, params: dict[str, str], deadline: float) -> Any:
    from app.importers.oaipmh import _parse_response
    from app.sync.harvest import fetch

    return _parse_response(fetch(client, url, params, deadline=deadline))


_OAI = "{http://www.openarchives.org/OAI/2.0/}"


def _oai_error(root: Any) -> str | None:
    error = root.find(f"{_OAI}error")
    return (error.get("code") or "error").strip() if error is not None else None


def _oai_sets(client: httpx.Client, url: str, deadline: float) -> list[tuple[str, str]]:
    sets: list[tuple[str, str]] = []
    params = {"verb": "ListSets"}
    for _page in range(5):
        root = _oai_root(client, url, params, deadline)
        code = _oai_error(root)
        if code == "noSetHierarchy":
            return []
        if code is not None:
            raise AppError(
                "backend_unavailable",
                f"OAI-PMH server returned an error: {code}",
                {"scope": "oaipmh", "oai_error": code},
                status_code=502,
            )
        container_el = root.find(f"{_OAI}ListSets")
        if container_el is None:
            return sets
        for element in container_el.findall(f"{_OAI}set"):
            spec = (element.findtext(f"{_OAI}setSpec") or "").strip()
            name = (element.findtext(f"{_OAI}setName") or "").strip()
            if spec:
                sets.append((spec, name or spec))
        token = container_el.findtext(f"{_OAI}resumptionToken")
        if not token or len(sets) >= MAX_LISTED:
            return sets
        params = {"verb": "ListSets", "resumptionToken": token.strip()}
    return sets


def _oai_set_page(
    client: httpx.Client, url: str, spec: str, deadline: float
) -> tuple[int | None, list[str]]:
    """The first page of a set: its count if the repository says it, a few titles."""
    from app.importers.oaipmh import dc_record_to_doc
    from app.sync.harvest import parse_page

    root = _oai_root(
        client,
        url,
        {"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": spec},
        deadline,
    )
    if _oai_error(root) == "noRecordsMatch":
        return 0, []
    page = parse_page(root, dc_record_to_doc)
    titles = [
        str(doc["title"])[:200] for _rid, doc in page.upserts if isinstance(doc.get("title"), str)
    ][:EXAMPLES]
    token = root.find(f"{_OAI}ListRecords/{_OAI}resumptionToken")
    if page.token is None:
        return len(page.upserts), titles  # a single page: counted whole
    size = token.get("completeListSize") if token is not None else None
    return (int(size) if size and size.isdigit() else None), titles


def _list_oai(client: httpx.Client, url: str, deadline: float) -> list[Listed]:
    sets = _oai_sets(client, url, deadline)
    listed: list[Listed] = []
    for position, (spec, name) in enumerate(sets[:MAX_LISTED]):
        count: int | None = None
        examples: list[str] = []
        if position < MAX_MEASURED and time.monotonic() < deadline:
            count, examples = _oai_set_page(client, url, spec, deadline)
        listed.append(Listed(collection_id(spec), name[:200], spec, count, examples))
    return listed


def list_collections(
    src: Any,
    state: AssistantState,
    client_factory: Callable[[], httpx.Client] | None = None,
) -> list[Listed]:
    """The collections of ``src``, measured where the source says so."""
    if src.kind not in {OMEKA_KIND, OAI_KIND, KOHA_KIND}:
        staged = state.file
        return [
            Listed(
                FILE_ID,
                src.label,
                None,
                staged.records if staged is not None else None,
                list(staged.examples) if staged is not None else [],
            )
        ]
    deadline = time.monotonic() + LIST_SECONDS
    with (client_factory or (lambda: default_client(src)))() as client:
        if src.kind == OMEKA_KIND:
            listed = _list_omeka(client, str(src.url), deadline)
        else:
            listed = _list_oai(client, str(src.url), deadline)
    if not listed:
        # A source without collections: one entry, every record.
        return [Listed(ALL_ID, "", None, None, [])]
    if listed[0].id != ALL_ID:
        # Never a subtraction: unknown until the copy measures it (I-37).
        listed.append(Listed(NONE_ID, "", NO_SET, None, []))
    return listed


def stored_counts(src: Any) -> dict[str, int] | None:
    """Records the copy holds per collection, measured; ``None`` without a copy."""
    from app.store.mirror import COLLECTION_FIELD

    generation = container.mirror_store.active_generation(f"source-{src.id}")
    if generation is None:
        return None
    rows = (
        container.mirror_store.reader()
        .execute(
            "SELECT v.value, COUNT(DISTINCT v.rowid) FROM doc_values v JOIN documents d "
            "ON d.rowid = v.rowid WHERE d.gen_id = ? AND v.field = ? GROUP BY v.value",
            (generation.gen_id, COLLECTION_FIELD),
        )
        .fetchall()
    )
    return {str(r[0]): int(r[1]) for r in rows}


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def selected(live: AppConfig) -> list[str]:
    return [c.id for c in live.publication.published_collections()]


def scope_collections(
    listed: list[Listed], chosen: set[str], labels: dict[str, str]
) -> list[dict[str, Any]]:
    """Every listed collection, its predicate on ``@sets``, published if chosen."""
    out: list[dict[str, Any]] = []
    for item in listed:
        label = item.label or labels.get(item.id, item.id)
        predicate = {"field": SETS_FIELD, "values": [item.spec]} if item.spec is not None else None
        out.append(
            {
                "id": item.id,
                "label": label[:200],
                "predicate": predicate,
                "published": item.id in chosen,
            }
        )
    return out


def apply_selection(
    state: AssistantState,
    chosen: list[str],
    accepted_empty: list[str],
    labels: dict[str, str],
    counts: dict[str, int] | None = None,
    *,
    key_id: str | None = None,
) -> AppConfig:
    """Publish the ``chosen`` collections of the listing, through ``apply_config``.

    ``400 collection_selection_required`` without any; ``400
    empty_collection_not_accepted`` for a chosen collection measured
    empty and not accepted as such. The declared collections (ids and
    predicates) change the copy only when the listing itself changed.
    """
    from app.config.revisions import RevisionNote
    from app.publication.service import apply_config

    listed = {c.id: c for c in state.collections}
    wanted = list(dict.fromkeys(chosen))
    unknown = [c for c in wanted if c not in listed]
    if unknown:
        raise AppError(
            "invalid_parameter",
            "Choose among the collections listed",
            {"field": "collections", "values": unknown},
            status_code=400,
        )
    if not wanted:
        raise AppError(
            "collection_selection_required",
            "Choose at least one collection to publish",
            {"field": "collections"},
            status_code=400,
        )
    measured = dict(counts or {})
    empty = [
        c
        for c in wanted
        if (listed[c].count == 0 or (measured.get(c) == 0 and listed[c].count is None))
        and c not in accepted_empty
    ]
    if empty:
        raise AppError(
            "empty_collection_not_accepted",
            "A chosen collection holds no record: accept it as empty, or untick it",
            {"collections": empty},
            status_code=400,
        )
    live = container.config_manager.config
    payload = live.model_dump(mode="python")
    payload["publication"]["scope"]["collections"] = scope_collections(
        state.collections, set(wanted), labels
    )
    candidate = AppConfig.model_validate(payload)
    if candidate.publication.scope != live.publication.scope:
        apply_config(
            candidate,
            base=live,
            note=RevisionNote(
                reason=f"assistant: collections published ({', '.join(wanted)})"[:500],
                key_id=key_id,
            ),
        )
    return container.config_manager.config
