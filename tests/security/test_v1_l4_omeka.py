"""Lot L4-b: the Omeka S connector (decision D-5, SEC-04, I-7).

* the public REST API is read anonymously and still filtered on Silene's
  side: a private item, value or item set, a link to another resource,
  the stored ``o:title`` and media never reach the store;
* resources are paged by id (``page``/``per_page``, as Omeka S does): a
  read tolerates a catalogue that changes, and a full run asks again, by
  id, for each published record it did not read before withdrawing it,
  so an item a shifted page skipped is never withdrawn;
* values are read by their shape (``@id``: a URI, ``@value``: a
  literal), whatever module made them; a link to a resource never;
* an Omeka S source synchronises in full: a record gone at the source is
  deleted (tombstone if served); an incremental is refused;
* detection confirms Omeka S by its item list and ``Omeka-S-Version``,
  even when the list is too large to read whole;
* an Omeka S source's address is normalised (``…/api`` cut back) and
  refused with credentials, a query string or a fragment;
* the mapping profile ``omeka-s-dcterms-v1`` turns a flat item into a
  public record.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config.models import AppConfig
from app.connectors.detection import Response, detect_omeka_s
from app.connectors.registry import load_mapping_profile, load_registry
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mappers.schema_mapper import SchemaMapper
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.sync import omeka
from app.sync.task import MirrorSyncTask
from tests._publication import published

BASE = "https://omeka.example.org/s"
CANARY = "SILENECANARY0123456789ab"


def _literal(text: str, *, public: bool = True) -> dict[str, Any]:
    return {"type": "literal", "property_id": 1, "@value": text, "is_public": public}


def _item(oid: int, title: str = "", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "@context": f"{BASE}/api-context",
        "@id": f"{BASE}/api/items/{oid}",
        "@type": "o:Item",
        "o:id": oid,
        "o:is_public": True,
        "o:title": title,
        "o:item_set": [],
        "o:media": [],
        "o:created": {"@value": "2026-01-01T00:00:00+00:00", "@type": "xsd:dateTime"},
        "o:modified": {"@value": "2026-01-02T00:00:00+00:00", "@type": "xsd:dateTime"},
    }
    if title:
        item["dcterms:title"] = [_literal(title)]
    item.update(extra)
    return item


VOCABULARY = omeka.Vocabulary(item_sets={"7": "Cartes postales"}, classes={23: "dctype:Image"})


# ---------------------------------------------------------------------------
# What an item becomes
# ---------------------------------------------------------------------------


def test_only_public_text_values_are_read() -> None:
    item = _item(
        1,
        "Vue du port",
        **{
            "dcterms:creator": [_literal("Anonyme"), _literal(CANARY, public=False)],
            "dcterms:subject": [
                {"type": "uri", "@id": "http://id.loc.gov/x", "o:label": "Ports"},
                # A link to another resource: its title may be private.
                {
                    "type": "resource:item",
                    "value_resource_id": 9,
                    "display_title": CANARY,
                    "@id": f"{BASE}/api/items/9",
                },
            ],
            "dcterms:extent": [{"type": "numeric:integer", "@value": 12}],
        },
    )
    found = omeka.flatten_item(item, VOCABULARY)
    assert found is not None
    rid, doc = found
    assert rid == "1"
    assert doc["creators"] == ["Anonyme"]
    assert doc["subjects"] == ["Ports"]
    assert doc["properties"]["dcterms:extent"] == ["12"]
    assert CANARY not in json.dumps(doc)


@pytest.mark.parametrize(
    ("value", "text"),
    [
        # A custom vocabulary of URIs (Custom Vocab), and of terms.
        ({"type": "customvocab:3", "@id": "http://ex.org/t/1", "o:label": "Port"}, "Port"),
        ({"type": "customvocab:3", "@id": "http://ex.org/t/2"}, "http://ex.org/t/2"),
        ({"type": "customvocab:4", "@value": "Gravure"}, "Gravure"),
        # Value Suggest: a suggested URI, or the free text typed instead.
        (
            {"type": "valuesuggest:lcsh:all", "@id": "http://id.loc.gov/1", "o:label": "Ports"},
            "Ports",
        ),
        ({"type": "valuesuggest:idref:person", "@value": "Nadar"}, "Nadar"),
        (
            {
                "type": "valuesuggestall:geonames:geonames",
                "@id": "http://sws.geonames.org/1",
                "o:label": "Brest",
            },
            "Brest",
        ),
        # Any other module: read by its shape.
        ({"type": "numeric:timestamp", "@value": "1850-04"}, "1850-04"),
        ({"type": "geometry:geography:coordinates", "@value": "48.39,-4.49"}, "48.39,-4.49"),
    ],
)
def test_values_are_read_by_their_shape(value: dict[str, Any], text: str) -> None:
    item = _item(1, "Vue", **{"dcterms:subject": [{**value, "property_id": 3, "is_public": True}]})
    found = omeka.flatten_item(item, VOCABULARY)
    assert found is not None
    assert found[1]["subjects"] == [text]


@pytest.mark.parametrize(
    "value",
    [
        {"type": "resource", "value_resource_id": 9, "display_title": CANARY},
        {"type": "resource:itemset", "value_resource_id": 9, "display_title": CANARY},
        {"type": "resource:media", "@id": f"{BASE}/api/media/9", "display_title": CANARY},
        # A custom vocabulary of items links resources too.
        {
            "type": "customvocab:5",
            "value_resource_id": 9,
            "@id": f"{BASE}/api/items/9",
            "display_title": CANARY,
            "o:label": CANARY,
        },
        {
            "type": "customvocab:3",
            "@id": "http://ex.org/t/1",
            "o:label": CANARY,
            "is_public": False,
        },
        {"type": "valuesuggest:lcsh:all", "@value": CANARY, "is_public": False},
        {"@value": CANARY},  # no type: not a value Omeka S serves
    ],
)
def test_links_and_private_values_are_never_read(value: dict[str, Any]) -> None:
    item = _item(1, "Vue", **{"dcterms:subject": [value]})
    found = omeka.flatten_item(item, VOCABULARY)
    assert found is not None
    assert "subjects" not in found[1] and CANARY not in json.dumps(found[1])


def test_the_stored_title_is_never_read() -> None:
    """Omeka keeps the first title value in ``o:title``, private or not."""
    item = _item(
        2,
        **{
            "o:title": CANARY,
            "dcterms:title": [_literal(CANARY, public=False), _literal("Titre public")],
        },
    )
    found = omeka.flatten_item(item, VOCABULARY)
    assert found is not None
    assert found[1]["title"] == "Titre public"
    assert CANARY not in json.dumps(found[1])


def test_media_thumbnails_and_private_items_are_left_out() -> None:
    item = _item(
        3,
        "Affiche",
        **{
            "o:media": [{"@id": f"{BASE}/api/media/4", "o:id": 4}],
            "o:primary_media": {"@id": f"{BASE}/api/media/4", "o:id": 4},
            "thumbnail_display_urls": {"large": f"{BASE}/files/large/{CANARY}.jpg"},
        },
    )
    found = omeka.flatten_item(item, VOCABULARY)
    assert found is not None and CANARY not in json.dumps(found[1])
    assert omeka.flatten_item(_item(5, "Brouillon", **{"o:is_public": False}), VOCABULARY) is None
    assert omeka.flatten_item({"o:id": "6"}, VOCABULARY) is None


def test_an_item_belongs_to_its_public_item_sets_only() -> None:
    item = _item(
        8,
        "Carte",
        **{
            "o:item_set": [{"o:id": 7}, {"o:id": 99}],
            "o:resource_class": {"o:id": 23},
        },
    )
    found = omeka.flatten_item(item, VOCABULARY)
    assert found is not None
    doc = found[1]
    assert doc["item_sets"] == ["7"]
    assert doc["collection"] == "Cartes postales"
    assert doc["type"] == "dctype:Image"
    assert doc["modified"] == "2026-01-02T00:00:00+00:00"


# ---------------------------------------------------------------------------
# Paging
# ---------------------------------------------------------------------------


class Omeka:
    """An Omeka S API answering ``page``/``per_page`` over ``items``, in id order.

    Like Omeka S 4.1 and 4.2, it ignores ``offset``/``limit`` and announces
    its count in ``Omeka-S-Total-Results``.
    """

    def __init__(self, items: list[dict[str, Any]], item_sets: list[dict[str, Any]] | None = None):
        self.items = items
        self.item_sets = item_sets or []
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.on_request: Callable[[str, dict[str, str]], None] | None = None
        # Ids asked for by ``id[]`` (Omeka S 4.1 and 4.2 filter on them).
        self.asked: list[list[str]] = []
        self.ignore_id_filter = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        path = request.url.path.removeprefix("/s/api/")
        self.requests.append((path, params))
        if self.on_request is not None:
            self.on_request(path, params)
        assert "key_identity" not in params and "authorization" not in request.headers
        pool = {"items": self.items, "item_sets": self.item_sets, "resource_classes": []}[path]
        ids = request.url.params.get_list("id[]")
        if ids:
            self.asked.append(ids)
            if not self.ignore_id_filter:
                pool = [r for r in pool if str(r["o:id"]) in ids]
        ordered = sorted(pool, key=lambda r: r["o:id"])
        per_page = int(params.get("per_page", "25"))
        page = int(params.get("page", "1"))
        start = (page - 1) * per_page
        return httpx.Response(
            200,
            json=ordered[start : start + per_page],
            headers={"Omeka-S-Version": "4.2.1", "Omeka-S-Total-Results": str(len(pool))},
        )

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _ids(source: Omeka, **kwargs: Any) -> list[str]:
    with source.client() as client:
        pages = list(omeka.item_pages(client, BASE, VOCABULARY, sleep=lambda _s: None, **kwargs))
    return [rid for _position, page in pages for rid, _doc in page]


def test_paging_reads_every_item_once() -> None:
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 31)])
    assert _ids(source, per_page=10) == [str(i) for i in range(1, 31)]
    assert all(p["per_page"] == "10" for _path, p in source.requests)


def _churn(source: Omeka) -> None:
    """After the first page of items: item 3 (read) is deleted, item 41 added.

    The count is unchanged; the next pages shift back by one and item 16
    falls between pages 1 and 2: it is never read by page.
    """

    def churn(path: str, params: dict[str, str]) -> None:
        if path == "items" and params.get("page") == "2" and not getattr(churn, "done", False):
            churn.done = True  # type: ignore[attr-defined]
            source.items[:] = [i for i in source.items if i["o:id"] != 3]
            source.items.append(_item(41, "Item 41"))

    source.on_request = churn


def test_a_read_tolerates_a_catalogue_that_changes() -> None:
    """A shifted page skips an item: the read goes on (the run checks, below)."""
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 41)])
    _churn(source)
    got = _ids(source, per_page=15)
    assert "16" not in got and "41" in got and len(got) == 40


def test_a_count_that_does_not_add_up_fails_the_read() -> None:
    """A consistent API's last page adds up to its count; one that does not is refused."""
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 26)])
    real = source.handler

    def lying(request: httpx.Request) -> httpx.Response:
        resp = real(request)
        resp.headers["Omeka-S-Total-Results"] = "26"
        return resp

    with (
        httpx.Client(transport=httpx.MockTransport(lying)) as client,
        pytest.raises(AppError) as exc,
    ):
        list(omeka.item_pages(client, BASE, VOCABULARY, per_page=10))
    assert (exc.value.code, exc.value.status_code) == ("source_changed", 409)
    assert "run the synchronisation again" in exc.value.message


def test_item_sets_moving_while_read_fail_the_read() -> None:
    """A set missed would change how the items are published: no tolerance there."""
    source = Omeka([], item_sets=[_item(i, f"Set {i}") for i in range(1, 31)])

    def delete_one(path: str, params: dict[str, str]) -> None:
        if path == "item_sets" and params["page"] == "2":
            source.item_sets.pop(0)

    source.on_request = delete_one
    with source.client() as client, pytest.raises(AppError) as exc:
        omeka.public_item_sets(client, BASE, per_page=10, sleep=lambda _s: None)
    assert exc.value.code == "source_changed"


def test_a_resumed_read_goes_on_from_its_page() -> None:
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 26)])
    with source.client() as client:
        pages = omeka.item_pages(client, BASE, VOCABULARY, per_page=10)
        position, _first = next(pages)
    assert position.as_dict() == {"page": 2, "read": 10, "total": 25}
    resumed = _ids(source, per_page=10, start=omeka.Position.from_dict(position.as_dict()))
    assert resumed == [str(i) for i in range(11, 26)]
    # The count moved since the interruption: the read still adds up.
    source.items.pop()
    assert _ids(source, per_page=10, start=position) == [str(i) for i in range(11, 25)]
    # A read that reached its last page reads nothing again.
    done = omeka.Position(page=4, read=25, total=25, done=True)
    assert omeka.Position.from_dict(done.as_dict()) == done
    source.requests.clear()
    assert _ids(source, per_page=10, start=done) == []
    assert source.requests == []


def test_an_answer_without_its_count_is_refused() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(AppError):
        list(omeka.item_pages(client, BASE, VOCABULARY))


def test_paging_stops_at_its_limit() -> None:
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 100)])
    with source.client() as client, pytest.raises(AppError) as exc:
        list(omeka.item_pages(client, BASE, VOCABULARY, per_page=10, max_pages=3))
    assert exc.value.code == "backend_unavailable"


def test_a_non_list_answer_is_an_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": {"error": "no"}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client, pytest.raises(AppError):
        list(omeka.item_pages(client, BASE, VOCABULARY))


# ---------------------------------------------------------------------------
# Synchronisation
# ---------------------------------------------------------------------------


def _config() -> AppConfig:
    cfg = published(
        {"backend": {"type": "mirror"}},
        scope={
            "visibility": {
                "strategy": "verified_public_surface",
                "evidence": "Omeka S REST API read anonymously (public resources only)",
            }
        },
    )
    cfg.mapping = load_mapping_profile("omeka-s-dcterms-v1")
    return cfg


@pytest.fixture
def state(tmp_path: Path) -> Iterator[SQLiteStore]:
    s = SQLiteStore(tmp_path / "state.sqlite3")
    s.initialize()
    yield s
    s.close()


@pytest.fixture
def mirror(tmp_path: Path) -> Iterator[MirrorStore]:
    s = MirrorStore(tmp_path / "mirror.sqlite3")
    yield s
    s.close()


class Harness:
    def __init__(self, state: SQLiteStore, mirror: MirrorStore, source: Omeka) -> None:
        self.mirror = mirror
        self.source = source
        self.executor = JobExecutor(JobRepository(state), start_thread=False)
        self.executor.register(
            "mirror_sync",
            lambda job: MirrorSyncTask(
                job,
                store=mirror,
                config=_config,
                client_factory=source.client,
                sleep=lambda _s: None,
            ),
        )

    def run(self, mode: str = "full") -> Job:
        job = self.executor.submit(
            "mirror_sync", "source-1", {"mode": mode, "url": BASE, "connector": "omeka_s"}
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def stored(self) -> dict[str, dict[str, Any]]:
        rows = self.mirror.reader().execute(
            "SELECT d.source_record_id, d.record_json FROM documents d "
            "JOIN active_generation a USING (gen_id)"
        )
        return {str(r[0]): json.loads(r[1]) for r in rows}


def test_a_full_synchronisation_stores_the_public_projection(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    source = Omeka(
        [
            _item(1, "Vue du port", **{"o:item_set": [{"o:id": 7}]}),
            _item(2, **{"o:title": CANARY, "dcterms:title": [_literal(CANARY, public=False)]}),
        ],
        item_sets=[_item(7, "Cartes postales", **{"@type": "o:ItemSet"})],
    )
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, source).stored()
    assert stored["1"]["title"] == "Vue du port"
    assert CANARY not in json.dumps(stored)


def test_a_full_run_deletes_what_the_source_no_longer_shows(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    mirror.sync_serving(True)
    source = Omeka([_item(1, "Un"), _item(2, "Deux")])
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    source.items.pop()  # made private, or deleted: the API no longer shows it
    assert h.run().state == "activated"
    assert sorted(h.stored()) == ["1"]
    gone = mirror.reader().execute("SELECT public_id FROM tombstones").fetchall()
    assert [r[0] for r in gone] == ["2"]


def _tombstones(mirror: MirrorStore) -> list[str]:
    return sorted(str(r[0]) for r in mirror.reader().execute("SELECT public_id FROM tombstones"))


def test_a_full_run_never_withdraws_an_item_a_shifted_page_skipped(
    state: SQLiteStore, mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(omeka, "PAGE_SIZE", 15)
    mirror.sync_serving(True)
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 41)])
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    _churn(source)
    job = h.run()
    assert job.state == "activated", job.errors
    # Item 16, skipped by the shifted pages, was asked for again and kept.
    # Item 3 was read before it was deleted: like any snapshot, the next
    # run withdraws it, once the API confirms it is gone.
    assert source.asked == [["16"]]
    assert sorted(h.stored(), key=int) == [str(i) for i in range(1, 42)]
    assert _tombstones(mirror) == []
    source.on_request = None
    assert h.run().state == "activated"
    assert source.asked[1:] == [["3"]]
    assert "3" not in h.stored() and "16" in h.stored()
    assert _tombstones(mirror) == ["3"]


def test_withdrawals_are_checked_by_batches(
    state: SQLiteStore, mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(omeka, "ID_BATCH", 2)
    mirror.sync_serving(True)
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 7)])
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    del source.items[:5]  # withdrawn at the source: only item 6 is left
    assert h.run().state == "activated"
    assert source.asked == [["1", "2"], ["3", "4"], ["5"]]
    assert sorted(h.stored()) == ["6"]
    assert _tombstones(mirror) == ["1", "2", "3", "4", "5"]


def test_an_api_ignoring_the_id_filter_withdraws_nothing(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    mirror.sync_serving(True)
    source = Omeka([_item(1, "Un"), _item(2, "Deux")])
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    source.items.pop()
    source.ignore_id_filter = True
    job = h.run()
    assert (job.state, job.error_code) == ("failed", "backend_unavailable")
    assert sorted(h.stored()) == ["1", "2"]
    assert _tombstones(mirror) == []


def test_too_many_withdrawals_to_check_fail_the_run(
    state: SQLiteStore, mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(omeka, "MAX_CHECKED", 1)
    mirror.sync_serving(True)
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 4)])
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    del source.items[:2]
    job = h.run()
    assert (job.state, job.error_code) == ("failed", "source_changed")
    assert sorted(h.stored()) == ["1", "2", "3"]
    assert source.asked == []


def test_the_check_of_withdrawals_has_a_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(omeka, "ID_BATCH", 1)
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 5)])
    ticks = iter(range(0, 10_000, 100))
    with source.client() as client, pytest.raises(AppError) as exc:
        for _found in omeka.still_public(
            client,
            BASE,
            VOCABULARY,
            ["1", "2", "3", "4"],
            max_seconds=150,
            sleep=lambda _s: None,
            clock=lambda: float(next(ticks)),
        ):
            pass
    assert exc.value.code == "backend_unavailable"


def test_a_run_resumed_while_checking_reads_no_page_again(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    mirror.sync_serving(True)
    source = Omeka([_item(1, "Un"), _item(2, "Deux")])
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    source.items.pop()
    job = h.executor.submit(
        "mirror_sync", "source-1", {"mode": "full", "url": BASE, "connector": "omeka_s"}
    )
    paused: list[bool] = []

    def pause_on_check(path: str, params: dict[str, str]) -> None:
        # Every page was read and written; the run pauses while it checks.
        if path == "items" and "id[]" in params and not paused:
            paused.append(True)
            h.executor.pause(job.id)

    source.on_request = pause_on_check
    assert h.executor.run_next()
    assert h.executor.repository.get(job.id).state == "paused"
    source.on_request = None
    source.requests.clear()
    h.executor.resume(job.id)
    assert h.executor.run_next()
    done = h.executor.repository.get(job.id)
    assert done.state == "activated", done.errors
    assert [p.get("page") for path, p in source.requests if path == "items"] == ["1"]
    assert sorted(h.stored()) == ["1"]
    assert _tombstones(mirror) == ["2"]


def test_an_omeka_source_takes_no_incremental(state: SQLiteStore, mirror: MirrorStore) -> None:
    job = Harness(state, mirror, Omeka([_item(1, "Un")])).run("incremental")
    assert (job.state, job.error_code) == ("failed", "full_only")


def test_the_profile_maps_a_flat_item_to_a_record() -> None:
    cfg = _config()
    found = omeka.flatten_item(
        _item(
            1,
            "Vue du port",
            **{"dcterms:creator": [_literal("Anonyme")], "dcterms:date": [_literal("1850?")]},
        ),
        VOCABULARY,
    )
    assert found is not None
    record = SchemaMapper(cfg).map_record(found[1]).model_dump(mode="json", exclude_none=True)
    assert record["id"] == "1"
    assert record["title"] == "Vue du port"
    assert record["type"] == "item"


# ---------------------------------------------------------------------------
# Detection and the registry
# ---------------------------------------------------------------------------


def _response(body: Any, headers: dict[str, str] | None = None) -> Response:
    return Response(200, headers or {}, json.dumps(body).encode())


def test_detection_confirms_omeka_s_with_its_version() -> None:
    items = [_item(1, "Un")]
    found = detect_omeka_s(_response(items, {"omeka-s-version": "4.2.1"}))
    assert found is not None and (found.detection_class, found.version) == ("confirmed", "4.2.1")
    # An empty catalogue still sends the header.
    assert detect_omeka_s(_response([], {"omeka-s-version": "4.1.1"})) is not None
    probable = detect_omeka_s(_response(items))
    assert probable is not None and probable.detection_class == "probable"
    # Neither a bare JSON list nor a search engine is Omeka S.
    assert detect_omeka_s(_response([{"id": 1}])) is None
    assert detect_omeka_s(_response({"version": {"number": "8.15.0"}})) is None
    assert detect_omeka_s(_response([])) is None


def test_detection_reads_a_list_too_large_for_the_probe() -> None:
    """The probe keeps 256 KiB of a body: a long first page is cut, not refused."""
    from app.connectors.detection import _MAX_BODY_BYTES

    long = [_literal("x" * 12_000)]
    items = [_item(i, f"Item {i}", **{"dcterms:description": long}) for i in range(1, 26)]
    body = json.dumps(items).encode()
    assert len(body) > _MAX_BODY_BYTES
    cut = Response(200, {"omeka-s-version": "4.2.1"}, body[:_MAX_BODY_BYTES])
    found = detect_omeka_s(cut)
    assert found is not None and (found.detection_class, found.version) == ("confirmed", "4.2.1")
    # Cut, without the header: the first item alone makes it probable.
    probable = detect_omeka_s(Response(200, {}, body[:_MAX_BODY_BYTES]))
    assert probable is not None and probable.detection_class == "probable"
    # A first item that is not an Omeka item, or a body that is no list: nothing.
    other = json.dumps([{"id": 1}, {"text": "x" * 300_000}]).encode()[:_MAX_BODY_BYTES]
    assert detect_omeka_s(Response(200, {"omeka-s-version": "4.2.1"}, other)) is None
    html = b"<html>" + b"x" * _MAX_BODY_BYTES
    assert detect_omeka_s(Response(200, {"omeka-s-version": "4.2.1"}, html)) is None
    # One item larger than the cap: the list and the header still confirm.
    huge = json.dumps([_item(1, "x" * 300_000)]).encode()[:_MAX_BODY_BYTES]
    found = detect_omeka_s(Response(200, {"omeka-s-version": "4.1.1"}, huge))
    assert found is not None and (found.detection_class, found.version) == ("confirmed", "4.1.1")
    assert detect_omeka_s(Response(200, {}, huge)) is None


def test_the_probe_asks_for_one_item() -> None:
    """Omeka S ignores ``limit``: ``per_page=1`` keeps the probe small."""
    [signature] = load_registry()["omeka-s"].signatures
    assert signature.probe_path == "/api/items?per_page=1"


def test_the_registry_offers_the_omeka_profile() -> None:
    entry = load_registry()["omeka-s"]
    assert entry.mapping_profile == "omeka-s-dcterms-v1"
    assert [s.detector for s in entry.signatures] == ["omeka_s_items"]
    assert set(load_mapping_profile("omeka-s-dcterms-v1")) >= {"id", "type", "title"}
    with pytest.raises(KeyError):
        load_mapping_profile("../profiles/omeka-s")


# ---------------------------------------------------------------------------
# Admin API
# ---------------------------------------------------------------------------


@pytest.fixture
def enabled_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[JobExecutor]:
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    container.config.backend.type = "mirror"
    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    executor.register("mirror_sync", container._sync_task)
    previous = container._jobs
    container._jobs = executor
    yield executor
    container._jobs = previous
    if container._mirror is not None:
        container._mirror.close()


def test_an_omeka_source_needs_its_address_and_runs_in_full(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    missing = client.post(
        "/admin/v1/imports", headers=admin_headers, json={"label": "o", "kind": "omeka_s"}
    )
    assert missing.status_code == 422
    created = client.post(
        "/admin/v1/imports",
        headers=admin_headers,
        json={"label": "Omeka", "kind": "omeka_s", "url": BASE},
    )
    assert created.status_code in {200, 201}, created.text
    sid = created.json()["id"]
    refused = client.post(
        f"/admin/v1/imports/{sid}/run", headers=admin_headers, json={"mode": "incremental"}
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "full_only"
    run = client.post(f"/admin/v1/imports/{sid}/run", headers=admin_headers)
    assert run.status_code == 202
    job = enabled_store.repository.get(run.json()["job_id"])
    # Decision I-60 (lot L8-p): the job carries the source's declared perimeter.
    assert job.params == {
        "mode": "full",
        "url": BASE,
        "connector": "omeka_s",
        "address_scope": "auto",
    }


@pytest.mark.parametrize(
    ("typed", "stored"),
    [
        ("https://omeka.example.org/s", "https://omeka.example.org/s"),
        ("https://omeka.example.org/s/", "https://omeka.example.org/s"),
        ("https://omeka.example.org/s/api", "https://omeka.example.org/s"),
        ("https://omeka.example.org/s/api/items", "https://omeka.example.org/s"),
        ("omeka.example.org/api/", "https://omeka.example.org"),
    ],
)
def test_an_omeka_address_is_normalised(typed: str, stored: str) -> None:
    assert omeka.installation_url(typed) == stored


@pytest.mark.parametrize(
    "typed",
    [
        "https://user:secret@omeka.example.org/s",
        "https://omeka.example.org/s/api/items?key_identity=abc&key_credential=def",
        "https://omeka.example.org/s#top",
        "ftp://omeka.example.org/s",
    ],
)
def test_an_omeka_address_with_a_secret_or_a_query_is_refused(
    typed: str,
    client: TestClient,
    admin_headers: dict[str, str],
    admin_ui_session: str,
    enabled_store: JobExecutor,
) -> None:
    with pytest.raises(AppError) as exc:
        omeka.installation_url(typed)
    assert (exc.value.code, exc.value.status_code) == ("invalid_parameter", 400)
    before = container.store.list_import_sources()
    api = client.post(
        "/admin/v1/imports",
        headers=admin_headers,
        json={"label": "Omeka", "kind": "omeka_s", "url": typed},
    )
    assert api.status_code == 422
    assert "secret" not in api.text and "def" not in json.dumps(api.json()["error"]["details"])
    ui = client.post(
        "/admin/ui/imports/add",
        data={"csrf_token": admin_ui_session, "label": "Omeka", "kind": "omeka_s", "url": typed},
    )
    assert ui.status_code == 400
    assert "secret" not in ui.text
    assert container.store.list_import_sources() == before


def test_an_omeka_address_is_stored_normalised(
    client: TestClient,
    admin_headers: dict[str, str],
    admin_ui_session: str,
    enabled_store: JobExecutor,
) -> None:
    api = client.post(
        "/admin/v1/imports",
        headers=admin_headers,
        json={"label": "Omeka", "kind": "omeka_s", "url": f"{BASE}/api/items"},
    )
    assert api.status_code in {200, 201}, api.text
    assert api.json()["url"] == BASE
    ui = client.post(
        "/admin/ui/imports/add",
        data={
            "csrf_token": admin_ui_session,
            "label": "Omeka UI",
            "kind": "omeka_s",
            "url": f"{BASE}/api/",
        },
    )
    assert ui.status_code == 200, ui.text
    [stored] = [s for s in container.store.list_import_sources() if s.label == "Omeka UI"]
    assert stored.url == BASE


# ---------------------------------------------------------------------------
# Recorded from Omeka S 4.2.1 and 4.1.1 (tests/fixtures/omeka_s; qualify nothing)
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "omeka_s"


def _recorded(version: str, name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / version / f"{name}.json").read_text("utf-8"))
    return data


def _read(body: dict[str, Any]) -> dict[str, Any]:
    found = omeka.flatten_item(body, omeka.Vocabulary(item_sets={"1": "Fonds"}, classes={}))
    assert found is not None
    return found[1]


def _url_id(recorded: dict[str, Any]) -> int:
    return int(str(recorded["url_path"]).rsplit("/", 1)[-1])


# Where Omeka S already hides a private resource from an anonymous reader,
# the recorded answer holds no canary: what is checked is that it is
# absent from the answer itself, and that Silene reads nothing in its place.


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_a_recorded_private_value_is_absent_from_the_anonymous_answer(version: str) -> None:
    body = _recorded(version, "item_private_value")["body"]
    values = [v for k, vs in body.items() if k.startswith("dcterms:") for v in vs]
    assert values and all(v["is_public"] is True for v in values)
    # The private description value is not served: only the public one is.
    assert [v["@value"] for v in body["dcterms:description"]] == [
        "Notice synthétique 1 : document botanique conservé à Valbrume."
    ]
    assert _read(body)["description"] == body["dcterms:description"][0]["@value"]


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_a_recorded_private_media_is_absent_and_no_media_is_read(version: str) -> None:
    body = _recorded(version, "item_private_media")["body"]
    private = _url_id(_recorded(version, "media_private"))
    public = _url_id(_recorded(version, "media_public"))
    assert _recorded(version, "media_private")["status"] == 404
    assert [m["o:id"] for m in body["o:media"]] == [public]
    assert private not in [m["o:id"] for m in body["o:media"]]
    doc = json.dumps(_read(body))
    assert "/api/media" not in doc and "thumbnails" not in doc


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
@pytest.mark.parametrize(
    "case", ["item_private_primary_media", "item_private_primary_media_explicit"]
)
def test_a_recorded_private_primary_media_is_replaced_by_the_public_one(
    version: str, case: str
) -> None:
    """Two media, the first (or the explicit primary) private: one is served, public."""
    body = _recorded(version, case)["body"]
    [media] = body["o:media"]
    assert body["o:primary_media"] == media
    doc = json.dumps(_read(body))
    assert "/api/media" not in doc and "thumbnails" not in doc


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_a_recorded_link_to_a_private_item_is_absent(version: str) -> None:
    body = _recorded(version, "item_link_to_private")["body"]
    assert "dcterms:relation" not in body
    assert "value_resource_id" not in json.dumps(body)
    assert "relation" not in json.dumps(_read(body)["properties"])


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_a_recorded_private_item_set_is_absent(version: str) -> None:
    body = _recorded(version, "item_in_public_and_private_set")["body"]
    private = _url_id(_recorded(version, "item_set_private"))
    assert _recorded(version, "item_set_private")["status"] == 404
    assert private not in [s["o:id"] for s in body["o:item_set"]]
    assert _recorded(version, "items_in_private_set")["body"] == []
    assert _read(body)["item_sets"] == ["1"]


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_the_stored_title_of_a_recorded_item_holds_a_private_value(version: str) -> None:
    """Why ``o:title`` is never read: Omeka shows the private first title there."""
    body = _recorded(version, "item_private_first_title")["body"]
    assert "SILENECANARY" in body["o:title"]
    doc = _read(body)
    assert "SILENECANARY" not in json.dumps(doc)
    assert doc["title"] == body["dcterms:title"][0]["@value"]


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_detection_confirms_a_recorded_item_list(version: str) -> None:
    page = _recorded(version, "items_page_1")
    headers = {k.lower(): v for k, v in page["headers"].items()}
    found = detect_omeka_s(Response(200, headers, json.dumps(page["body"]).encode()))
    assert found is not None
    assert (found.detection_class, found.version) == ("confirmed", version)
