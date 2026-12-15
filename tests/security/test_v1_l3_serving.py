"""Lot L3-e: the public surfaces serve Silene's own store (D-1, I-6, I-7).

* a stored record is read back with only the fields the live publication
  still displays (withdrawing a field takes effect at once, D-1);
* OAI lists records and deletions in commit-datestamp order, with a stable
  cursor; a deletion is listed without a set; an identifier never served
  leaves no trace (I-7);
* ``backend.type: mirror`` (I-15): the public API reads the store, with no
  engine call; a mirror backend takes no URL, index or credentials;
  publishing needs something synchronised (``409 mirror_empty``).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.adapters.mirror.adapter import (
    MirrorAdapter,
    OaiWindow,
    oai_earliest,
    oai_entries,
    oai_entry,
)
from app.adapters.mirror.records import MirrorRecordView
from app.connectors.contracts import ChangeBatch, Generation
from app.store.mirror import MirrorStore
from app.store.writer import IndexSpec, MirrorWriter
from tests._publication import open_scope, published

STORED = {
    "id": "rec-1",
    "type": "book",
    "title": "Les Misérables",
    "description": "Roman",
    "creators": ["Hugo"],
    "links": {"iiif_manifest": "https://iiif.example.org/m.json", "source": "https://x.org/1"},
}


def test_a_withdrawn_field_is_never_read_back() -> None:
    cfg = published()
    view = MirrorRecordView(cfg.publication)
    assert view.map_record(STORED).description == "Roman"
    del cfg.publication.fields["description"]
    record = view.map_record(STORED).model_dump(exclude_none=True)
    assert "description" not in record
    assert record["title"] == "Les Misérables"


def test_a_dotted_approval_keeps_only_its_part_of_a_block() -> None:
    cfg = published(
        {
            "mapping": {
                "id": {"source": "id"},
                "type": {"source": "type"},
                "links.iiif_manifest": {"source": "manifest"},
            }
        },
        fields={
            "id": {"display": True},
            "type": {"display": True},
            "links.iiif_manifest": {"display": True},
        },
    )
    record = MirrorRecordView(cfg.publication).map_record(STORED).model_dump(exclude_none=True)
    assert record["links"] == {"iiif_manifest": "https://iiif.example.org/m.json"}
    assert "title" not in record


def test_suggestion_values_come_from_displayed_fields_only() -> None:
    cfg = published()
    view = MirrorRecordView(cfg.publication)
    assert view.field_values("title", {"title": " Les Misérables "}) == ["Les Misérables"]
    assert view.field_values("rights", {"rights": "secret"}) == []


# ---------------------------------------------------------------------------
# OAI on the store
# ---------------------------------------------------------------------------

FAR = "9999-12-31T23:59:59.999Z"


def _doc(rid: str, collections: tuple[str, ...] = ("main",)) -> dict[str, Any]:
    return {
        "source_record_id": rid,
        "record": {"id": f"pub-{rid}", "type": "book", "title": f"Titre {rid}"},
        "collections": list(collections),
    }


@pytest.fixture
def store(tmp_path: Path) -> Iterator[MirrorStore]:
    s = MirrorStore(tmp_path / "mirror.sqlite3")
    yield s
    s.close()


def _publish(store: MirrorStore, *docs: dict[str, Any], source: str = "s") -> Generation:
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    gen = Generation(
        source, store.begin_generation(source, policy_revision=1, mapping_fingerprint="m")
    )
    writer.apply(gen, ChangeBatch(upserts=docs))
    writer.activate(gen)
    return gen


def test_oai_pages_records_then_deletions_with_a_stable_cursor(store: MirrorStore) -> None:
    gen = _publish(store, _doc("1"), _doc("2"), _doc("3"))
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    time.sleep(0.002)  # a later transaction
    writer.apply(gen, ChangeBatch(deletions=("2",)))
    adapter = MirrorAdapter(store)
    window = OaiWindow(until_exclusive=FAR)
    first, total = oai_entries(adapter, open_scope(), window, after=None, limit=2)
    assert total == 3
    rest, _ = oai_entries(adapter, open_scope(), window, after=first[-1].cursor, limit=2)
    listed = first + rest
    assert [(e.public_id, e.record is None) for e in listed] == [
        ("pub-1", False),
        ("pub-3", False),
        ("pub-2", True),
    ]
    assert listed[0].collections == ("main",)
    # The deletion is dated after the records it follows.
    assert listed[2].datestamp > listed[0].datestamp


def test_oai_windows_and_sets(store: MirrorStore) -> None:
    gen = _publish(store, _doc("1", ("main", "maps")), _doc("2"))
    MirrorWriter(store, IndexSpec(search=("title",), values=())).apply(
        gen, ChangeBatch(deletions=("2",))
    )
    adapter = MirrorAdapter(store)
    stamp = oai_entry(adapter, open_scope(), "pub-1")
    assert stamp is not None
    in_set, _ = oai_entries(
        adapter,
        open_scope(),
        OaiWindow(until_exclusive=FAR, collection="maps"),
        after=None,
        limit=9,
    )
    # A deletion carries no collection: listed without a set only.
    assert [e.public_id for e in in_set] == ["pub-1"]
    before, total = oai_entries(
        adapter, open_scope(), OaiWindow(until_exclusive=stamp.datestamp), after=None, limit=9
    )
    assert (before, total) == ([], 0)
    assert oai_earliest(adapter) == stamp.datestamp


def test_oai_get_record_answers_a_deletion_and_never_a_private_id(store: MirrorStore) -> None:
    gen = _publish(store, _doc("1"))
    MirrorWriter(store, IndexSpec(search=("title",), values=())).apply(
        gen, ChangeBatch(deletions=("1",))
    )
    adapter = MirrorAdapter(store)
    gone = oai_entry(adapter, open_scope(), "pub-1")
    assert gone is not None and gone.record is None

    # Built but never activated, then replaced without it: never served,
    # so its identifier leaves no trace anywhere (I-7 canary).
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    hidden = Generation(
        "t", store.begin_generation("t", policy_revision=1, mapping_fingerprint="m")
    )
    writer.apply(hidden, ChangeBatch(upserts=(_doc("9"),)))
    store.fail(hidden.number)
    _publish(store, _doc("8"), source="t")
    assert oai_entry(adapter, open_scope(), "pub-9") is None
    listed, _ = oai_entries(
        adapter, open_scope(), OaiWindow(until_exclusive=FAR), after=None, limit=9
    )
    assert "pub-9" not in {e.public_id for e in listed}


# ---------------------------------------------------------------------------
# Mirror mode (I-15)
# ---------------------------------------------------------------------------


def test_a_mirror_backend_takes_no_engine_settings() -> None:
    from pydantic import ValidationError

    from app.config.models import AppConfig

    cfg = AppConfig.model_validate({"backend": {"type": "mirror"}})
    assert cfg.mirror_mode
    # A saved configuration writes every field back: it still loads.
    assert AppConfig.model_validate(cfg.model_dump(mode="python")).mirror_mode
    for extra in (
        {"url": "http://es:9200"},
        {"index": "other"},
        {"auth": {"mode": "basic", "username": "u", "password": "p"}},
    ):
        with pytest.raises(ValidationError, match="mirror"):
            AppConfig.model_validate({"backend": {"type": "mirror", **extra}})


def test_oai_on_the_mirror_needs_no_direct_mode_acknowledgement() -> None:
    oai = {"enabled": True, "repository_identifier": "example.org", "admin_email": "a@example.org"}
    cfg = published({"backend": {"type": "mirror"}, "oai": oai})
    assert cfg.oai.enabled
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="direct_completeness_acknowledged"):
        published({"oai": {**oai, "datestamp_field": "modified"}})


@pytest.fixture
def mirror_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MirrorStore]:
    from app.adapters.factory import build_adapter
    from app.dependencies import container

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    container.config.backend.type = "mirror"
    container.adapter = build_adapter(container.config)
    yield container.mirror_store
    container.mirror_store.close()


def _sync(store: MirrorStore, *docs: dict[str, Any]) -> None:
    from app.dependencies import container
    from app.sync.task import index_spec

    writer = MirrorWriter(store, index_spec(container.config))
    gen = Generation(
        "source-1", store.begin_generation("source-1", policy_revision=1, mapping_fingerprint="m")
    )
    writer.apply(gen, ChangeBatch(upserts=docs))
    writer.activate(gen)


def _stored(rid: str, title: str, kind: str = "book", **extra: Any) -> dict[str, Any]:
    record = {"id": f"pub-{rid}", "type": kind, "title": title, **extra}
    return {"source_record_id": rid, "record": record, "collections": ["main"]}


def test_the_public_api_reads_the_store(mirror_mode: MirrorStore) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    _sync(
        mirror_mode,
        _stored("1", "Les Misérables", description="Roman de Hugo"),
        _stored("2", "Notre-Dame de Paris", kind="map"),
    )
    client = TestClient(app)
    assert client.get("/v1/readyz").status_code == 200
    found = client.get("/v1/search", params={"q": "miserables", "facet": "type"}).json()
    assert [r["id"] for r in found["results"]] == ["pub-1"]
    assert found["facets"]["type"] == {"book": 1}
    record = client.get("/v1/records/pub-1").json()
    assert record["description"] == "Roman de Hugo"
    assert client.get("/v1/records/pub-9").status_code == 404
    suggestions = client.get("/v1/suggest", params={"q": "notre"}).json()
    assert suggestions["suggestions"] == ["Notre-Dame de Paris"]


def test_an_empty_store_is_not_ready(mirror_mode: MirrorStore) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    assert TestClient(app).get("/v1/readyz").status_code == 503


def test_publishing_the_mirror_needs_something_synchronised(mirror_mode: MirrorStore) -> None:
    from app.config.models import AppConfig
    from app.dependencies import container
    from app.errors import AppError
    from app.publication import service

    live = container.config_manager.config.model_copy(deep=True)
    live.publication.status = "unpublished"
    container.config = live

    def publish() -> AppConfig:
        data = container.config_manager.config.model_dump(mode="python")
        data["publication"]["status"] = "public"
        return AppConfig.model_validate(data)

    with pytest.raises(AppError) as exc:
        service.apply_config(publish())
    assert exc.value.code == "mirror_empty"
    _sync(mirror_mode, _stored("1", "Un"))
    # No engine is asked: the store answers for itself.
    service.apply_config(publish())
    assert container.config_manager.config.publication.status == "public"
