"""Lot L3-e: the public surfaces serve Silene's own store (D-1, I-6, I-7).

* a stored record is read back with only the fields the live publication
  still displays (withdrawing a field takes effect at once, D-1);
* OAI lists records and deletions in commit-datestamp order, with a stable
  cursor; a deletion is listed in every list, sets included (I-15); an
  identifier never served leaves no trace (I-7);
* the OAI-PMH endpoint serves the store: persistent deletions, sets are
  the published collections, a list never passes an open write
  transaction, and the whole endpoint answers 503 while the store must
  not serve (I-15);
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
from app.publication.models import SERVING_STATUSES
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
    s.sync_serving(True)  # the publication is open
    yield s
    s.close()


def _publish(store: MirrorStore, *docs: dict[str, Any], source: str = "s") -> Generation:
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    gen = Generation(source, store.begin_generation(source, policy_revision=1, fingerprint="m"))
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
    # A deletion carries no collection: it is listed in every set (I-15).
    assert [(e.public_id, e.record is None) for e in in_set] == [
        ("pub-1", False),
        ("pub-2", True),
    ]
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
    hidden = Generation("t", store.begin_generation("t", policy_revision=1, fingerprint="m"))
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
    """A generation built with the live publication, as a job would."""
    from app.dependencies import container
    from app.sync.projection import canonical, fingerprint, projection_spec
    from app.sync.task import index_spec

    cfg = container.config
    declared = [s for s in container.store.list_import_sources() if s.label == "file"]
    src = (
        declared[0]
        if declared
        else container.store.add_import_source(label="file", kind="csv_file")
    )
    source = f"source-{src.id}"
    writer = MirrorWriter(store, index_spec(cfg))
    number = store.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(cfg),
        projection=canonical(projection_spec(cfg)),
    )
    gen = Generation(source, number)
    store.sync_serving(cfg.publication.status in SERVING_STATUSES)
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
    served = "SELECT public_id FROM served_ids"
    # Unpublished: nothing is served yet, nothing may leave a tombstone (I-7).
    assert mirror_mode.reader().execute(served).fetchall() == []
    # No engine is asked: the store answers for itself.
    service.apply_config(publish())
    assert container.config_manager.config.publication.status == "public"
    assert [r[0] for r in mirror_mode.reader().execute(served)] == ["pub-1"]
    service.suspend("test")
    assert mirror_mode.serving is False


# ---------------------------------------------------------------------------
# Projection fingerprint, read guard and catch-up (I-15)
# ---------------------------------------------------------------------------


def test_the_fingerprint_follows_what_is_stored_only() -> None:
    from app.sync.projection import fingerprint

    base = published()
    same = published(status="private")
    same.publication.scope.collections[0].label = "Autre libellé"
    assert fingerprint(base) == fingerprint(same)
    narrower = published(fields={"id": {"display": True}, "type": {"display": True}})
    assert fingerprint(narrower) != fingerprint(base)
    other_visibility = published(
        scope={"visibility": {"strategy": "field_predicate", "field": "rights", "values": ["x"]}}
    )
    assert fingerprint(other_visibility) != fingerprint(base)


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ({"fields": {"id": {"display": True}, "type": {"display": True}}}, "local"),
        (
            {
                "fields": {
                    "id": {"display": True},
                    "type": {"display": True},
                    "title": {"display": True, "search": True, "sort": True, "suggest": True},
                    "description": {"display": True, "search": True},
                    "creators": {"display": True, "search": True, "facet": True},
                }
            },
            "local",
        ),
        (
            {
                "scope": {
                    "visibility": {
                        "strategy": "field_predicate",
                        "field": "rights",
                        "values": ["x"],
                    }
                }
            },
            "resync",
        ),
        (
            {
                "scope": {
                    "visibility": {
                        "strategy": "verified_public_surface",
                        "evidence": "verified on the staging alias",
                    },
                    "collections": [
                        {"id": "main", "label": "Main"},
                        {"id": "maps", "label": "Maps"},
                    ],
                }
            },
            "resync",
        ),
    ],
)
def test_what_a_change_needs_to_catch_up(change: dict[str, Any], kind: str) -> None:
    from app.sync.projection import canonical, projection_spec, rebuild_kind

    built = canonical(projection_spec(published()))
    assert rebuild_kind(built, projection_spec(published(**change))) == kind


def test_a_new_displayed_field_needs_the_source() -> None:
    from app.sync.projection import canonical, projection_spec, rebuild_kind

    narrow = published(fields={"id": {"display": True}, "type": {"display": True}})
    assert rebuild_kind(canonical(projection_spec(narrow)), projection_spec(published())) == (
        "resync"
    )
    assert rebuild_kind("{}", projection_spec(published())) == "resync"


@pytest.fixture
def local_jobs(mirror_mode: MirrorStore, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Jobs run when the test says so: no worker thread, even after a reload."""
    import functools

    import app.dependencies as deps
    from app.dependencies import container
    from app.jobs.executor import JobExecutor

    monkeypatch.setattr(deps, "JobExecutor", functools.partial(JobExecutor, start_thread=False))
    previous = container._jobs
    container._jobs = None

    class Live:
        @property
        def repository(self) -> Any:
            return container.jobs.repository

        def run_next(self) -> bool:
            return container.jobs.run_next()

    yield Live()
    container._jobs = previous


def test_a_withdrawal_stops_service_until_the_store_is_rebuilt(
    mirror_mode: MirrorStore, local_jobs: Any
) -> None:
    from fastapi.testclient import TestClient

    from app.config.models import AppConfig
    from app.dependencies import container
    from app.main import app
    from app.publication import service

    _sync(mirror_mode, _stored("1", "Les Misérables", description="Roman de Hugo"))
    client = TestClient(app)
    assert client.get("/v1/search", params={"q": "roman"}).json()["total"] == 1

    data = container.config_manager.config.model_dump(mode="python")
    del data["publication"]["fields"]["description"]
    service.apply_config(AppConfig.model_validate(data))
    # Never the old projection, never a partial one: 503 until rebuilt.
    blocked = client.get("/v1/search", params={"q": "roman"})
    assert blocked.status_code == 503
    assert blocked.json()["error"]["code"] == "publication_rebuilding"
    assert blocked.headers["Retry-After"]
    assert client.get("/v1/readyz").status_code == 503
    # The apply queued a local rebuild.
    assert [j.params["mode"] for j in local_jobs.repository.recent()] == ["rebuild"]
    assert local_jobs.run_next()
    assert client.get("/v1/search", params={"q": "roman"}).json()["total"] == 0
    record = client.get("/v1/records/pub-1").json()
    assert record.get("description") is None
    from app.public_api import routes

    routes._readiness["at"] = 0.0  # readiness answers are cached a few seconds
    assert client.get("/v1/readyz").status_code == 200


def test_a_file_source_built_with_another_publication_waits_for_an_upload(
    mirror_mode: MirrorStore, local_jobs: Any
) -> None:
    from app.dependencies import container
    from app.sync.maintenance import maintain_live, source_states

    _sync(mirror_mode, _stored("1", "Un"))
    container.config.publication.scope.visibility.evidence = "changed, not stored"
    # Labels and evidence change nothing stored.
    assert maintain_live() == []
    container.config.mapping["title"].source = "titre"
    assert maintain_live() == []  # a file: nothing can be fetched
    states = source_states(container.config, mirror_mode.active_generations(), kinds={})
    assert [s.state for s in states] == ["reupload_required"]


# ---------------------------------------------------------------------------
# Visibility freshness (I-6, I-15)
# ---------------------------------------------------------------------------


def _harvested(store: MirrorStore, checked_at: str) -> None:
    from app.dependencies import container
    from app.sync.projection import canonical, fingerprint, projection_spec

    cfg = container.config
    src = container.store.add_import_source(
        label="oai", kind="oaipmh", url="https://oai.example.org/oai"
    )
    source = f"source-{src.id}"
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    number = store.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(cfg),
        projection=canonical(projection_spec(cfg)),
        visibility_checked_at=checked_at,
    )
    writer.apply(Generation(source, number), ChangeBatch(upserts=(_stored("1", "Un"),)))
    writer.activate(Generation(source, number))


def test_a_stale_visibility_check_suspends_the_publication(
    mirror_mode: MirrorStore, local_jobs: Any
) -> None:
    from fastapi.testclient import TestClient

    from app.dependencies import container
    from app.errors import AppError
    from app.main import app
    from app.publication import service
    from app.sync.maintenance import maintain_live

    _harvested(mirror_mode, "2000-01-01T00:00:00.000Z")
    client = TestClient(app)
    refused = client.get("/v1/search", params={"q": "un"})
    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "publication_suspended"
    queued = maintain_live()
    # A full is queued, and the publication is suspended with its reason.
    assert [j.params["mode"] for j in local_jobs.repository.recent()] == ["full"]
    assert len(queued) == 1
    pub = container.config_manager.config.publication
    assert pub.status == "suspended"
    assert pub.suspension_reason is not None and "visibility_stale" in pub.suspension_reason
    with pytest.raises(AppError) as exc:
        service.resume()
    assert exc.value.code == "visibility_stale"


def test_a_full_is_queued_before_the_deadline(mirror_mode: MirrorStore, local_jobs: Any) -> None:
    from datetime import datetime, timedelta, timezone

    from app.dependencies import container
    from app.sync.maintenance import maintain_live

    checked = datetime.now(timezone.utc) - timedelta(minutes=50)
    _harvested(mirror_mode, checked.isoformat(timespec="milliseconds").replace("+00:00", "Z"))
    # 50 minutes of 24 hours: nothing to do yet.
    assert maintain_live() == []
    # 50 minutes of 1 hour: past 75 %, before the deadline.
    container.config.mirror.visibility_max_age_hours = 1
    assert len(maintain_live()) == 1
    assert [j.params["mode"] for j in local_jobs.repository.recent()] == ["full"]
    assert container.config_manager.config.publication.status == "public"
    # Already queued: not twice.
    assert maintain_live() == []


def test_a_file_snapshot_never_expires(mirror_mode: MirrorStore, local_jobs: Any) -> None:
    from app.dependencies import container
    from app.sync.maintenance import maintain_live
    from app.sync.projection import serving_problem

    _sync(mirror_mode, _stored("1", "Un"))
    assert serving_problem(container.config, mirror_mode.active_generations()) is None
    assert maintain_live() == []
    assert container.config_manager.config.publication.status == "public"


def test_the_admin_status_tells_each_source_state(
    mirror_mode: MirrorStore, local_jobs: Any
) -> None:
    from fastapi.testclient import TestClient

    from app.dependencies import container
    from app.main import app

    _sync(mirror_mode, _stored("1", "Un"))
    headers = {"x-api-key": container.api_keys.default_admin_key}
    body = TestClient(app).get("/admin/v1/status", headers=headers).json()
    assert body["mirror"]["sources"] == [
        {
            "source_id": "source-1",
            "state": "serving",
            "records": 1,
            "visibility_checked_at": None,
            "visibility_deadline": None,
        }
    ]


# ---------------------------------------------------------------------------
# L3-e4: the OAI-PMH endpoint on the store (I-15)
# ---------------------------------------------------------------------------

_OAI = "{http://www.openarchives.org/OAI/2.0/}"


@pytest.fixture
def oai_mirror(mirror_mode: MirrorStore, monkeypatch: pytest.MonkeyPatch) -> MirrorStore:
    from datetime import datetime, timedelta, timezone

    from app import oai_provider
    from app.dependencies import container

    # A list stops at the start of the current second: records written by
    # the test are two seconds old for the provider.
    monkeypatch.setattr(
        oai_provider, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(seconds=2)
    )
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.oai.repository_identifier = "repo.example.org"
    cfg.oai.admin_email = "oai@example.org"
    cfg.publication.anonymous_capabilities = ["search", "oai"]
    return mirror_mode


def _oai(query: str) -> Any:
    import xml.etree.ElementTree as ET

    from fastapi.testclient import TestClient

    from app.main import app

    resp = TestClient(app).get(f"/v1/oai?{query}")
    assert resp.status_code == 200, resp.text
    return ET.fromstring(resp.text)


def _oai_error(root: Any) -> str | None:
    err = root.find(f"{_OAI}error")
    return None if err is None else err.get("code")


def _headers(root: Any, verb: str) -> list[tuple[str, str | None]]:
    listing = root.find(f"{_OAI}{verb}")
    assert listing is not None, _oai_error(root)
    found = []
    for header in listing.iter(f"{_OAI}header"):
        identifier = header.findtext(f"{_OAI}identifier") or ""
        found.append((identifier.rsplit(":", 1)[-1], header.get("status")))
    return found


def _delete(store: MirrorStore, *rids: str) -> None:
    from app.dependencies import container
    from app.sync.task import index_spec

    active = store.active_generations()[0]
    writer = MirrorWriter(store, index_spec(container.config))
    time.sleep(0.002)  # a later transaction
    writer.apply(Generation(active.source_id, active.gen_id), ChangeBatch(deletions=rids))


def test_oai_identify_and_sets_on_the_store(oai_mirror: MirrorStore) -> None:
    _sync(oai_mirror, _stored("1", "Un"))
    root = _oai("verb=Identify")
    identify = root.find(f"{_OAI}Identify")
    assert identify.findtext(f"{_OAI}deletedRecord") == "persistent"
    earliest = identify.findtext(f"{_OAI}earliestDatestamp")
    assert earliest is not None and len(earliest) == 20 and earliest.endswith("Z")
    sets = _oai("verb=ListSets").find(f"{_OAI}ListSets")
    assert [(s.findtext(f"{_OAI}setSpec"), s.findtext(f"{_OAI}setName")) for s in sets] == [
        ("main", "Main collection")
    ]
    assert _oai_error(_oai("verb=ListSets&resumptionToken=x")) == "badResumptionToken"


def test_oai_lists_deletions_everywhere_with_second_datestamps(oai_mirror: MirrorStore) -> None:
    _sync(oai_mirror, _stored("1", "Un"), _stored("2", "Deux"))
    _delete(oai_mirror, "2")
    expected = [("pub-1", None), ("pub-2", "deleted")]
    root = _oai("verb=ListRecords&metadataPrefix=oai_dc")
    assert _headers(root, "ListRecords") == expected
    records = root.find(f"{_OAI}ListRecords").findall(f"{_OAI}record")
    # A deletion has a header and no metadata (OAI-PMH 2.0 §2.5.1).
    assert records[0].find(f"{_OAI}metadata") is not None
    assert records[1].find(f"{_OAI}metadata") is None
    for stamp in root.iter(f"{_OAI}datestamp"):
        assert stamp.text is not None and len(stamp.text) == 20
    in_set = _oai("verb=ListIdentifiers&metadataPrefix=oai_dc&set=main")
    assert _headers(in_set, "ListIdentifiers") == expected
    unknown = _oai("verb=ListIdentifiers&metadataPrefix=oai_dc&set=other")
    assert _oai_error(unknown) == "badArgument"
    future = _oai("verb=ListIdentifiers&metadataPrefix=oai_dc&from=9999-01-01")
    assert _oai_error(future) == "noRecordsMatch"


def test_oai_get_record_answers_a_deletion(oai_mirror: MirrorStore) -> None:
    _sync(oai_mirror, _stored("1", "Un"), _stored("2", "Deux"))
    _delete(oai_mirror, "2")
    root = _oai("verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-2")
    assert _headers(root, "GetRecord") == [("pub-2", "deleted")]
    live = _oai("verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-1")
    assert _headers(live, "GetRecord") == [("pub-1", None)]
    formats = _oai("verb=ListMetadataFormats&identifier=oai:repo.example.org:pub-2")
    assert _oai_error(formats) is None
    missing = _oai("verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-9")
    assert _oai_error(missing) == "idDoesNotExist"


def test_oai_tokens_resume_the_same_set(
    oai_mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import oai_provider

    monkeypatch.setattr(oai_provider, "DEFAULT_PAGE_SIZE", 1)
    _sync(oai_mirror, _stored("1", "Un"), _stored("2", "Deux"), _stored("3", "Trois"))
    seen: list[tuple[str, str | None]] = []
    root = _oai("verb=ListIdentifiers&metadataPrefix=oai_dc&set=main")
    while True:
        seen += _headers(root, "ListIdentifiers")
        token = root.find(f"{_OAI}ListIdentifiers").find(f"{_OAI}resumptionToken")
        if token is None or not token.text:
            break
        assert token.get("completeListSize") == "3"
        root = _oai(f"verb=ListIdentifiers&resumptionToken={token.text}")
    assert seen == [("pub-1", None), ("pub-2", None), ("pub-3", None)]


def test_an_unservable_store_closes_the_whole_oai_endpoint(
    oai_mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastapi.testclient import TestClient

    from app.dependencies import container
    from app.errors import AppError
    from app.main import app

    _sync(oai_mirror, _stored("1", "Un"))

    def rebuilding() -> None:
        raise AppError("publication_rebuilding", "rebuilding", status_code=503)

    monkeypatch.setattr(container.adapter, "_guard", rebuilding)
    for query in ("verb=Identify", "verb=ListSets", "verb=bogus"):
        resp = TestClient(app).get(f"/v1/oai?{query}")
        assert resp.status_code == 503
        assert "Retry-After" in resp.headers


def test_an_oai_list_waits_for_the_open_write_transaction(oai_mirror: MirrorStore) -> None:
    from app import oai_provider
    from app.errors import AppError

    bound = "2026-12-15T10:00:01Z"
    oai_mirror.transaction_time = "2026-12-15T10:00:00.500Z"
    try:
        with pytest.raises(AppError) as exc:
            oai_provider._wait_for_commits(oai_mirror, bound, timeout=0.05)
        assert exc.value.status_code == 503
        # A transaction that started at or after the bound cannot date a
        # record inside the list: no wait.
        oai_mirror.transaction_time = "2026-12-15T10:00:01.000Z"
        oai_provider._wait_for_commits(oai_mirror, bound, timeout=0.05)
    finally:
        oai_mirror.transaction_time = None
    oai_provider._wait_for_commits(oai_mirror, bound, timeout=0.05)


def test_oai_on_the_store_is_valid_against_the_xsd(oai_mirror: MirrorStore) -> None:
    from fastapi.testclient import TestClient

    from app.main import app
    from tests._xsd import xsd_errors

    _sync(oai_mirror, _stored("1", "Un"), _stored("2", "Deux"))
    _delete(oai_mirror, "2")
    client = TestClient(app)
    for query in (
        "verb=Identify",
        "verb=ListSets",
        "verb=ListRecords&metadataPrefix=oai_dc&set=main",
        "verb=ListIdentifiers&metadataPrefix=oai_dc",
        "verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-2",
        "verb=ListRecords&metadataPrefix=oai_dc&set=other",
    ):
        response = client.get(f"/v1/oai?{query}")
        assert response.status_code == 200
        assert xsd_errors(response.text) == [], query


def test_maintenance_retires_what_an_undeclared_source_published(
    mirror_mode: MirrorStore, local_jobs: Any
) -> None:
    from app.dependencies import container
    from app.sync.maintenance import maintain_live

    _sync(mirror_mode, _stored("1", "Un"))
    (src,) = container.store.list_import_sources()
    # Deleted while Silene read an engine: nothing retired it then.
    container.store.delete_import_source(src.id)
    maintain_live()
    assert mirror_mode.active_generations() == []
    gone = mirror_mode.reader().execute("SELECT public_id FROM tombstones").fetchall()
    assert [r[0] for r in gone] == ["pub-1"]
