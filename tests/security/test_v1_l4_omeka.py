"""Lot L4-b: the Omeka S connector (decision D-5, SEC-04, I-7).

* the public REST API is read anonymously and still filtered on Silene's
  side: a private item, value or item set, a link to another resource,
  the stored ``o:title`` and media never reach the store;
* resources are paged by id (``page``/``per_page``, as Omeka S does): a
  run during which the source's count moves fails (``source_changed``)
  rather than delete an item a shifted page skipped;
* an Omeka S source synchronises in full: a record gone at the source is
  deleted (tombstone if served); an incremental is refused;
* detection confirms Omeka S by its item list and ``Omeka-S-Version``;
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

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        path = request.url.path.removeprefix("/s/api/")
        self.requests.append((path, params))
        if self.on_request is not None:
            self.on_request(path, params)
        assert "key_identity" not in params and "authorization" not in request.headers
        pool = {"items": self.items, "item_sets": self.item_sets, "resource_classes": []}[path]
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


def test_a_source_changing_under_a_run_fails_it() -> None:
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 41)])

    def delete_one(path: str, params: dict[str, str]) -> None:
        # After the first page, an item of that page is deleted at the source:
        # item 16 moves to page 1 and would never be read.
        if path == "items" and params["page"] == "2":
            source.items[:] = [i for i in source.items if i["o:id"] != 3]

    source.on_request = delete_one
    with pytest.raises(AppError) as exc:
        _ids(source, per_page=15)
    assert exc.value.code == "source_changed"


def test_a_resumed_read_keeps_its_count() -> None:
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 26)])
    with source.client() as client:
        pages = omeka.item_pages(client, BASE, VOCABULARY, per_page=10)
        position, _first = next(pages)
    assert position.as_dict() == {"page": 2, "read": 10, "total": 25}
    resumed = _ids(source, per_page=10, start=omeka.Position.from_dict(position.as_dict()))
    assert resumed == [str(i) for i in range(11, 26)]
    # The count moved since the interruption: nothing is trusted.
    source.items.pop()
    with pytest.raises(AppError) as exc:
        _ids(source, per_page=10, start=position)
    assert exc.value.code == "source_changed"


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
    assert job.params == {"mode": "full", "url": BASE, "connector": "omeka_s"}


# ---------------------------------------------------------------------------
# Recorded from Omeka S 4.2.1 and 4.1.1 (tests/fixtures/omeka_s; qualify nothing)
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "omeka_s"


def _recorded(version: str, name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / version / f"{name}.json").read_text("utf-8"))
    return data


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
@pytest.mark.parametrize(
    "case",
    [
        "item_private_first_title",
        "item_private_value",
        "item_private_media",
        "item_private_primary_media",
        "item_private_primary_media_explicit",
        "item_link_to_private",
        "item_in_public_and_private_set",
    ],
)
def test_recorded_items_carry_no_canary_once_read(version: str, case: str) -> None:
    recorded = _recorded(version, case)
    found = omeka.flatten_item(recorded["body"], omeka.Vocabulary(item_sets={}, classes={}))
    assert found is not None
    assert "SILENECANARY" not in json.dumps(found[1])


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_the_stored_title_of_a_recorded_item_holds_a_private_value(version: str) -> None:
    """Why ``o:title`` is never read: Omeka shows the private first title there."""
    body = _recorded(version, "item_private_first_title")["body"]
    assert "SILENECANARY" in body["o:title"]
    found = omeka.flatten_item(body, omeka.Vocabulary(item_sets={}, classes={}))
    assert found is not None and "SILENECANARY" not in found[1]["title"]


@pytest.mark.parametrize("version", ["4.2.1", "4.1.1"])
def test_detection_confirms_a_recorded_item_list(version: str) -> None:
    page = _recorded(version, "items_page_1")
    headers = {k.lower(): v for k, v in page["headers"].items()}
    found = detect_omeka_s(Response(200, headers, json.dumps(page["body"]).encode()))
    assert found is not None
    assert (found.detection_class, found.version) == ("confirmed", version)
