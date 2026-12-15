"""Lot L3-d: synchronising sources into Silene's own store (D-2, I-4 to I-8).

* OAI-PMH harvesting: deleted records, ``Retry-After``, a repeated
  resumption token, ``badResumptionToken``, an overlapping incremental
  window;
* files: Dublin Core XML without entity expansion, explicit
  ``replace`` / ``upsert`` modes, no raw copy kept once the job ends;
* the projection: an undeclared visibility refuses the job, a record
  outside the visibility predicate or every collection is not stored,
  an unmappable record is counted invalid;
* a full synchronisation activates a generation; an incremental one
  writes in place, and a deletion leaves a tombstone for a served id;
* an empty result never unpublishes; the store's capacity is bounded;
* the admin API queues jobs (``202``) and refuses while the store is off.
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
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.runtime_paths import staging_dir
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.sync import harvest
from app.sync.files import iter_file, parse_dc_xml
from app.sync.harvest import fetch, harvest_pages, incremental_from
from app.sync.task import MirrorSyncTask, Projector, index_spec
from tests._publication import published

OAI_URL = "https://oai.example.org/oai"


# ---------------------------------------------------------------------------
# A small OAI-PMH repository
# ---------------------------------------------------------------------------


def _record(rid: str, title: str, *, rights: str = "public", deleted: bool = False) -> str:
    if deleted:
        return (
            f'<record><header status="deleted"><identifier>{rid}</identifier>'
            "<datestamp>2026-01-01</datestamp></header></record>"
        )
    return (
        f"<record><header><identifier>{rid}</identifier>"
        "<datestamp>2026-01-01</datestamp></header><metadata>"
        '<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:identifier>{rid}</dc:identifier><dc:title>{title}</dc:title>"
        f"<dc:type>book</dc:type><dc:rights>{rights}</dc:rights>"
        "</oai_dc:dc></metadata></record>"
    )


def _list_records(records: list[str], token: str | None = None, date: str = "") -> bytes:
    token_xml = f"<resumptionToken>{token}</resumptionToken>" if token is not None else ""
    return (
        '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
        f"<responseDate>{date or '2026-03-01T10:00:00Z'}</responseDate>"
        f"<ListRecords>{''.join(records)}{token_xml}</ListRecords></OAI-PMH>"
    ).encode()


def _oai_error(code: str) -> bytes:
    return (
        '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
        "<responseDate>2026-03-01T10:00:00Z</responseDate>"
        f'<error code="{code}">no</error></OAI-PMH>'
    ).encode()


IDENTIFY = (
    b'<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
    b"<responseDate>2026-03-01T10:00:00Z</responseDate><Identify>"
    b"<repositoryName>Test</repositoryName><baseURL>https://oai.example.org/oai</baseURL>"
    b"<protocolVersion>2.0</protocolVersion><earliestDatestamp>2000-01-01T00:00:00Z"
    b"</earliestDatestamp><deletedRecord>persistent</deletedRecord>"
    b"<granularity>YYYY-MM-DDThh:mm:ssZ</granularity></Identify></OAI-PMH>"
)


class Repository:
    """Answers ``ListRecords`` from ``pages`` (by token) and logs each request."""

    def __init__(self, pages: dict[str | None, bytes]) -> None:
        self.pages = pages
        self.requests: list[dict[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.requests.append(params)
        if params.get("verb") == "Identify":
            return httpx.Response(200, content=IDENTIFY)
        return httpx.Response(200, content=self.pages[params.get("resumptionToken")])

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


# ---------------------------------------------------------------------------
# Harvesting
# ---------------------------------------------------------------------------


def test_a_page_separates_deleted_records_and_keeps_the_next_token() -> None:
    repo = Repository(
        {
            None: _list_records(
                [_record("oai:1", "Un"), _record("oai:2", "", deleted=True)], token="t1"
            ),
            "t1": _list_records([_record("oai:3", "Trois")], token=""),
        }
    )
    with repo.client() as client:
        pages = list(harvest_pages(client, OAI_URL, sleep=lambda _s: None))
    assert [rid for rid, _ in pages[0].upserts] == ["oai:1"]
    assert pages[0].deletions == ["oai:2"]
    assert pages[0].token == "t1"
    assert pages[0].response_date == "2026-03-01T10:00:00Z"
    assert [rid for rid, _ in pages[1].upserts] == ["oai:3"]
    assert pages[1].token is None
    assert repo.requests[1] == {"verb": "ListRecords", "resumptionToken": "t1"}


def test_retry_after_is_honoured_then_bounded() -> None:
    answers = [
        httpx.Response(503, headers={"Retry-After": "7"}),
        httpx.Response(429, headers={"Retry-After": "100000"}),
        httpx.Response(200, content=b"ok"),
    ]
    waits: list[float] = []
    client = httpx.Client(transport=httpx.MockTransport(lambda _r: answers.pop(0)))
    assert fetch(client, OAI_URL, {}, sleep=waits.append) == b"ok"
    assert waits == [7.0, harvest.MAX_WAIT_SECONDS]


def test_a_repository_that_never_stops_asking_to_wait_is_an_error() -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(503, headers={"Retry-After": "1"}))
    )
    waits: list[float] = []
    with pytest.raises(AppError) as exc:
        fetch(client, OAI_URL, {}, sleep=waits.append)
    assert exc.value.code == "backend_unavailable"
    assert len(waits) == harvest.MAX_RETRIES


def test_a_repeated_resumption_token_stops_the_harvest() -> None:
    repo = Repository(
        {
            None: _list_records([_record("oai:1", "Un")], token="loop"),
            "loop": _list_records([_record("oai:2", "Deux")], token="loop"),
        }
    )
    with repo.client() as client, pytest.raises(AppError) as exc:
        list(harvest_pages(client, OAI_URL, sleep=lambda _s: None))
    assert exc.value.code == "backend_unavailable"
    assert "resumption token" in exc.value.message


class _EndlessRepository(Repository):
    """Every page carries a fresh token: a harvest that would never end."""

    def __init__(self) -> None:
        super().__init__({})

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(dict(request.url.params))
        n = len(self.requests)
        return httpx.Response(200, content=_list_records([_record(f"oai:{n}", "x")], token=f"t{n}"))


def test_an_endless_harvest_stops_at_its_page_limit() -> None:
    repo = _EndlessRepository()
    with repo.client() as client, pytest.raises(AppError) as exc:
        list(harvest_pages(client, OAI_URL, sleep=lambda _s: None, max_pages=5))
    assert exc.value.code == "backend_unavailable"
    assert len(repo.requests) == 5


def test_an_endless_harvest_stops_at_its_deadline() -> None:
    repo = _EndlessRepository()
    now = [0.0]

    def clock() -> float:
        now[0] += 100.0  # every page takes 100 s
        return now[0]

    with repo.client() as client, pytest.raises(AppError) as exc:
        list(harvest_pages(client, OAI_URL, sleep=lambda _s: None, max_seconds=450, clock=clock))
    assert "time limit" in exc.value.message
    assert len(repo.requests) == 4


def test_a_bad_resumption_token_asks_for_a_new_window() -> None:
    repo = Repository({"stale": _oai_error("badResumptionToken")})
    with repo.client() as client, pytest.raises(AppError) as exc:
        list(harvest_pages(client, OAI_URL, token="stale", sleep=lambda _s: None))
    assert exc.value.code == "bad_resumption_token"


def test_no_records_match_is_an_empty_page() -> None:
    repo = Repository({None: _oai_error("noRecordsMatch")})
    with repo.client() as client:
        pages = list(harvest_pages(client, OAI_URL, sleep=lambda _s: None))
    assert len(pages) == 1
    assert pages[0].upserts == []


def test_an_incremental_window_overlaps_the_previous_one() -> None:
    assert (
        incremental_from("2026-03-01T10:00:00Z", "YYYY-MM-DDThh:mm:ssZ", 300)
        == "2026-03-01T09:55:00Z"
    )
    # At day granularity the overlap is a whole day.
    assert incremental_from("2026-03-01T10:00:00Z", "YYYY-MM-DD", 300) == "2026-02-28"


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

DC_FILE = (
    b'<?xml version="1.0"?><records xmlns:dc="http://purl.org/dc/elements/1.1/">'
    b"<record><dc:identifier>a1</dc:identifier><dc:title>Les Mis\xc3\xa9rables</dc:title>"
    b"<dc:type>book</dc:type><dc:rights>public</dc:rights></record>"
    b"<record><dc:identifier>a2</dc:identifier><dc:title>Notre-Dame</dc:title>"
    b"<dc:rights>private</dc:rights></record>"
    b"<record><dc:title>Sans identifiant</dc:title></record>"
    b"</records>"
)


def test_dublin_core_xml_keys_records_by_their_first_identifier() -> None:
    records = list(iter_file("dc_xml", DC_FILE))
    assert [rid for rid, _ in records] == ["a1", "a2"]
    assert records[0][1]["title"] == "Les Misérables"
    assert records[1][1]["type"] == "record"


def test_dublin_core_xml_expands_no_entity() -> None:
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaaaaaaaa">'
        b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        b'<r xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier>&b;</dc:identifier></r>'
    )
    with pytest.raises(Exception) as exc:
        list(parse_dc_xml(bomb))
    assert "aaaaaaaaaa" not in str(exc.value)


def test_malformed_xml_is_an_invalid_file() -> None:
    with pytest.raises(AppError) as exc:
        list(parse_dc_xml(b"<records><record>"))
    assert exc.value.code == "invalid_file"


def test_csv_files_are_read_with_their_identifier_column() -> None:
    data = b"id,title,type\nc1,Un,book\nc2,Deux,map\n"
    assert [rid for rid, _ in iter_file("csv", data)] == ["c1", "c2"]


# ---------------------------------------------------------------------------
# The projection
# ---------------------------------------------------------------------------


def _config(**publication: Any) -> AppConfig:
    return published({"backend": {"type": "mirror"}}, **publication)


def _field_visibility(**publication: Any) -> AppConfig:
    scope = {
        "visibility": {"strategy": "field_predicate", "field": "rights", "values": ["public"]},
        **publication.pop("scope", {}),
    }
    return _config(scope=scope, **publication)


def test_an_undeclared_visibility_refuses_the_synchronisation() -> None:
    cfg = AppConfig()
    with pytest.raises(AppError) as exc:
        Projector(cfg)
    assert exc.value.code == "visibility_undeclared"
    assert exc.value.status_code == 409


def test_a_record_outside_the_visibility_predicate_is_never_stored() -> None:
    projector = Projector(_field_visibility())
    assert projector.project({"id": "1", "title": "x", "rights": "public"})[0] == "ok"
    assert projector.project({"id": "2", "title": "x", "rights": "private"}) == ("excluded", None)
    # Unknown: deny.
    assert projector.project({"id": "3", "title": "x"}) == ("excluded", None)


def test_records_carry_the_collections_whose_predicate_they_match() -> None:
    projector = Projector(
        _field_visibility(
            scope={
                "collections": [
                    {
                        "id": "books",
                        "label": "Books",
                        "predicate": {"field": "type", "values": ["book"]},
                    },
                    {
                        "id": "maps",
                        "label": "Maps",
                        "predicate": {"field": "type", "values": ["map"]},
                    },
                ]
            }
        )
    )
    outcome, value = projector.project(
        {"id": "1", "title": "x", "type": "book", "rights": "public"}
    )
    assert outcome == "ok"
    assert value["collections"] == ["books"]
    # In no published collection: not stored.
    assert projector.project({"id": "2", "title": "x", "type": "photo", "rights": "public"})[0] == (
        "excluded"
    )


def test_the_projection_keeps_only_fields_approved_for_display() -> None:
    shown = {"id": {"display": True}, "type": {"display": True}, "title": {"display": True}}
    outcome, value = Projector(_config(fields=shown)).project(
        {"id": "1", "title": "Un", "type": "book", "description": "secret note"}
    )
    assert outcome == "ok"
    assert value["record"]["title"] == "Un"
    assert "secret note" not in json.dumps(value)


def test_an_unmappable_record_is_counted_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    projector = Projector(_config())

    def broken(_raw: dict[str, Any]) -> Any:
        raise ValueError("bad record")

    monkeypatch.setattr(projector.mapper, "map_record", broken)
    assert projector.project({"id": "1", "title": "x"}) == ("invalid", "record")


def test_the_store_indexes_what_the_publication_matrix_allows() -> None:
    spec = index_spec(published(fields={"title": {"display": True, "search": True, "sort": True}}))
    assert spec.search == ("title",)
    assert spec.values == ("title",)


# ---------------------------------------------------------------------------
# The synchronisation task
# ---------------------------------------------------------------------------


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
    def __init__(
        self,
        state: SQLiteStore,
        mirror: MirrorStore,
        config: AppConfig,
        repo: Repository | None = None,
    ) -> None:
        self.mirror = mirror
        self.config = config
        self.repo = repo
        self.executor = JobExecutor(JobRepository(state), start_thread=False)
        self.executor.register("mirror_sync", self.task)

    def task(self, job: Job) -> MirrorSyncTask:
        factory: Callable[[], httpx.Client] | None = self.repo.client if self.repo else None
        return MirrorSyncTask(
            job,
            store=self.mirror,
            config=lambda: self.config,
            client_factory=factory,
            sleep=lambda _s: None,
        )

    def run(self, source: str, **params: Any) -> Job:
        job = self.executor.submit("mirror_sync", source, params)
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def oai(self, mode: str) -> Job:
        return self.run("source-1", mode=mode, url=OAI_URL, parser="dc", metadata_prefix="oai_dc")

    def ids(self, source: str) -> list[str]:
        active = self.mirror.active_generation(source)
        assert active is not None
        rows = self.mirror.reader().execute(
            "SELECT source_record_id FROM documents WHERE gen_id = ? ORDER BY 1",
            (active.gen_id,),
        )
        return [str(r[0]) for r in rows]

    def tombstones(self) -> list[str]:
        rows = self.mirror.reader().execute("SELECT public_id FROM tombstones ORDER BY 1")
        return [str(r[0]) for r in rows]


def test_a_full_synchronisation_publishes_what_is_visible(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository(
        {
            None: _list_records(
                [_record("oai:1", "Un"), _record("oai:2", "Deux", rights="private")], token="p2"
            ),
            "p2": _list_records([_record("oai:3", "Trois")], token=""),
        }
    )
    h = Harness(state, mirror, _field_visibility(), repo)
    job = h.oai("full")
    assert job.state == "activated", job.errors
    assert job.counters == {"read": 3, "accepted": 2, "excluded": 1, "invalid": 0, "deleted": 0}
    assert job.partial is False
    assert h.ids("source-1") == ["oai:1", "oai:3"]
    checkpoint = (
        mirror.reader()
        .execute("SELECT checkpoint FROM checkpoints WHERE source_id = 'source-1'")
        .fetchone()[0]
    )
    assert json.loads(checkpoint) == {"complete": True, "harvested_until": "2026-03-01T10:00:00Z"}


def test_an_incremental_synchronisation_overlaps_and_tombstones_deletions(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un"), _record("oai:2", "Deux")])})
    h = Harness(state, mirror, _field_visibility(), repo)
    assert h.oai("full").state == "activated"
    first = mirror.active_generation("source-1")

    repo.pages = {
        None: _list_records(
            [
                _record("oai:2", "", deleted=True),
                _record("oai:3", "Trois"),
                _record("oai:1", "Un", rights="private"),
            ],
            date="2026-03-02T10:00:00Z",
        )
    }
    job = h.oai("incremental")
    assert job.state == "activated", job.errors
    # In place: the same generation.
    assert mirror.active_generation("source-1") == first
    harvest_request = repo.requests[-1]
    assert harvest_request["from"] == "2026-03-01T09:55:00Z"
    assert h.ids("source-1") == ["oai:3"]
    # oai:2 deleted at the source, oai:1 no longer public: both were served.
    assert h.tombstones() == ["oai:1", "oai:2"]
    assert job.counters["deleted"] == 2


def test_an_incremental_needs_something_published_first(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    h = Harness(state, mirror, _config(), Repository({None: _list_records([])}))
    job = h.oai("incremental")
    assert job.state == "failed"
    assert job.error_code == "no_active_generation"


def test_an_empty_result_never_unpublishes(state: SQLiteStore, mirror: MirrorStore) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un")])})
    h = Harness(state, mirror, _config(), repo)
    assert h.oai("full").state == "activated"
    repo.pages = {None: _oai_error("noRecordsMatch")}
    job = h.oai("full")
    assert job.state == "failed"
    assert job.error_code == "empty_generation"
    assert h.ids("source-1") == ["oai:1"]


def test_the_store_refuses_more_than_its_capacity(state: SQLiteStore, mirror: MirrorStore) -> None:
    cfg = _config()
    cfg.mirror.max_records = 1
    repo = Repository({None: _list_records([_record("oai:1", "Un"), _record("oai:2", "Deux")])})
    job = Harness(state, mirror, cfg, repo).oai("full")
    assert job.state == "failed"
    assert job.error_code == "mirror_full"
    assert mirror.active_generation("source-1") is None


def test_an_undeclared_visibility_fails_the_job_before_any_request(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un")])})
    cfg = AppConfig()
    job = Harness(state, mirror, cfg, repo).oai("full")
    assert job.state == "failed"
    assert job.error_code == "visibility_undeclared"
    assert repo.requests == []


def _upload(tmp_path: Path, name: str, data: bytes) -> str:
    # Staged where the upload route puts it (L6 review, finding 8).
    staging = staging_dir()
    staging.mkdir(parents=True, exist_ok=True)
    path = staging / name
    path.write_bytes(data)
    return str(path)


def test_a_file_replace_deletes_what_the_new_file_no_longer_holds(
    tmp_path: Path, state: SQLiteStore, mirror: MirrorStore
) -> None:
    h = Harness(state, mirror, _config())
    first = _upload(tmp_path, "one.csv", b"id,title\nc1,Un\nc2,Deux\n")
    job = h.run("file-csv", mode="replace", file_path=first, file_format="csv", uploaded=True)
    assert job.state == "activated", job.errors
    # No raw copy is kept once the job ends.
    assert not Path(first).exists()
    second = _upload(tmp_path, "two.csv", b"id,title\nc2,Deux\nc3,Trois\n")
    assert (
        h.run("file-csv", mode="replace", file_path=second, file_format="csv", uploaded=True).state
        == "activated"
    )
    assert h.ids("file-csv") == ["c2", "c3"]
    assert h.tombstones() == ["c1"]


def test_a_file_upsert_deletes_only_what_left_the_scope(
    tmp_path: Path, state: SQLiteStore, mirror: MirrorStore
) -> None:
    h = Harness(state, mirror, _field_visibility())
    first = _upload(tmp_path, "one.xml", DC_FILE)
    assert (
        h.run("file-dc", mode="replace", file_path=first, file_format="dc_xml").state == "activated"
    )
    assert h.ids("file-dc") == ["a1"]
    second = _upload(
        tmp_path,
        "two.xml",
        b'<r xmlns:dc="http://purl.org/dc/elements/1.1/"><record><dc:identifier>a3'
        b"</dc:identifier><dc:title>Trois</dc:title><dc:rights>public</dc:rights></record>"
        b"<record><dc:identifier>a1</dc:identifier><dc:title>Un</dc:title>"
        b"<dc:rights>private</dc:rights></record></r>",
    )
    job = h.run("file-dc", mode="upsert", file_path=second, file_format="dc_xml")
    assert job.state == "activated", job.errors
    # a1 left the public scope: never served again, whatever the mode (I-7).
    assert h.ids("file-dc") == ["a3"]
    assert job.counters["excluded"] == 1
    assert job.counters["deleted"] == 1
    assert h.tombstones() == ["a1"]
    third = _upload(
        tmp_path,
        "three.xml",
        b'<r xmlns:dc="http://purl.org/dc/elements/1.1/"><record><dc:identifier>a4'
        b"</dc:identifier><dc:title>Quatre</dc:title><dc:rights>public</dc:rights></record></r>",
    )
    job = h.run("file-dc", mode="upsert", file_path=third, file_format="dc_xml")
    # What the file does not hold is kept: an upsert is not a snapshot (I-8).
    assert h.ids("file-dc") == ["a3", "a4"]
    # Not uploaded through the API: the operator's own file stays.
    assert Path(second).exists()


def test_a_cancelled_upload_job_discards_the_file(
    tmp_path: Path, state: SQLiteStore, mirror: MirrorStore
) -> None:
    h = Harness(state, mirror, _config())
    path = _upload(tmp_path, "f.csv", b"id,title\nc1,Un\n")
    job = h.executor.submit(
        "mirror_sync",
        "file-csv",
        {"mode": "replace", "file_path": path, "file_format": "csv", "uploaded": True},
    )
    h.executor.cancel(job.id)
    assert h.executor.repository.get(job.id).state == "cancelled"
    assert not Path(path).exists()


# ---------------------------------------------------------------------------
# The admin API
# ---------------------------------------------------------------------------


@pytest.fixture
def enabled_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[JobExecutor]:
    """The store on, with an executor driven by the test (no worker thread)."""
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


def test_imports_are_refused_outside_mirror_mode(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    src = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    resp = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "imports_unavailable"
    csv = container.store.add_import_source(label="f", kind="csv_file")
    resp = client.post(
        f"/admin/v1/imports/upload?source_id={csv.id}&mode=replace",
        headers=admin_headers,
        content=b"id,title\n1,x\n",
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "imports_unavailable"


def test_running_an_oai_source_queues_a_job(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(
        label="o", kind="oaipmh", url=OAI_URL, metadata_prefix="oai_dc", set_spec="books"
    )
    resp = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert resp.status_code == 202
    job = container.jobs.repository.get(resp.json()["job_id"])
    assert job.state == "queued"
    assert job.source_id == f"source-{src.id}"
    # Nothing published from it yet: a full synchronisation.
    assert job.params["mode"] == "full"
    assert job.params["set_spec"] == "books"
    resp = client.get(f"/admin/v1/jobs/{job.id}", headers=admin_headers)
    assert resp.json()["state"] == "queued"
    # The source's history is its jobs.
    runs = client.get(f"/admin/v1/imports/{src.id}/runs", headers=admin_headers).json()
    assert [r["id"] for r in runs] == [job.id]
    touched = container.store.get_import_source(src.id)
    assert touched is not None and touched.last_run_at is not None


def test_a_file_source_is_synchronised_by_upload(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="f", kind="csv_file")
    resp = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "upload_required"


def test_an_upload_becomes_a_job_then_the_file_is_gone(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="Catalogue", kind="csv_file")
    resp = client.post(
        f"/admin/v1/imports/upload?source_id={src.id}&mode=replace",
        headers=admin_headers,
        content=b"id,title\nc1,Un\nc2,Deux\n",
    )
    assert resp.status_code == 202, resp.text
    job = container.jobs.repository.get(resp.json()["job_id"])
    # The file belongs to the declared source; its format is the source's.
    assert job.source_id == f"source-{src.id}"
    assert job.params["file_format"] == "csv"
    path = Path(job.params["file_path"])
    assert path.exists()
    assert path.stat().st_mode & 0o777 == 0o600
    assert enabled_store.run_next()
    done = container.jobs.repository.get(job.id)
    assert done.state == "activated", done.errors
    assert done.counters["accepted"] == 2
    assert not path.exists()


@pytest.mark.parametrize(
    ("query", "body", "status", "code"),
    [
        ("source_id={csv}&mode=replace", b"", 400, "invalid_file"),
        ("source_id=999&mode=replace", b"x", 404, "not_found"),
        ("source_id={oai}&mode=replace", b"x", 409, "run_required"),
        ("source_id=../etc&mode=replace", b"x", 422, None),
        ("source_id={csv}&mode=merge", b"x", 422, None),
    ],
)
def test_an_upload_is_checked_before_anything_runs(
    client: TestClient,
    admin_headers: dict[str, str],
    enabled_store: JobExecutor,
    query: str,
    body: bytes,
    status: int,
    code: str | None,
) -> None:
    csv = container.store.add_import_source(label="f", kind="csv_file")
    oai = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    query = query.format(csv=csv.id, oai=oai.id)
    resp = client.post(f"/admin/v1/imports/upload?{query}", headers=admin_headers, content=body)
    assert resp.status_code == status
    if code:
        assert resp.json()["error"]["code"] == code
    assert container.jobs.repository.recent() == []


def test_an_oversized_upload_is_refused_and_removed(
    client: TestClient,
    admin_headers: dict[str, str],
    enabled_store: JobExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.runtime_paths import get_home_dir
    from app.sync import files

    monkeypatch.setattr(files, "MAX_UPLOAD_BYTES", 10)
    src = container.store.add_import_source(label="f", kind="csv_file")
    # Only this upload's file counts: earlier tests may leave queued jobs.
    before = set((get_home_dir() / "tmp").glob("upload-*"))
    resp = client.post(
        f"/admin/v1/imports/upload?source_id={src.id}&mode=replace",
        headers=admin_headers,
        content=b"id,title\n" + b"x" * 100,
    )
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "payload_too_large"
    assert set((get_home_dir() / "tmp").glob("upload-*")) == before


def test_uploads_need_the_admin_key(client: TestClient, enabled_store: JobExecutor) -> None:
    resp = client.post("/admin/v1/imports/upload?source_id=1&mode=replace", content=b"id\n1\n")
    assert resp.status_code == 401


def test_the_admin_ui_run_button_queues_a_job(
    client: TestClient, admin_ui_session: str, enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    resp = client.post(f"/admin/ui/imports/{src.id}/run", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 202
    assert "queued as task" in resp.text
    assert [j.source_id for j in container.jobs.repository.recent()] == [f"source-{src.id}"]


def test_the_scheduler_queues_due_sources_as_jobs(enabled_store: JobExecutor) -> None:
    from app.main import build_scheduler

    due = container.store.add_import_source(
        label="due",
        kind="oaipmh",
        url=OAI_URL,
        schedule="daily",
        next_run_at="2000-01-01T00:00:00+00:00",
    )
    upload_only = container.store.add_import_source(
        label="file",
        kind="csv",
        url="/srv/data.csv",
        schedule="daily",
        next_run_at="2000-01-01T00:00:00+00:00",
    )
    assert sorted(build_scheduler().run_pending()) == sorted([due.id, upload_only.id])
    # A file source cannot be harvested: it is rescheduled, nothing queued.
    assert [j.source_id for j in container.jobs.repository.recent()] == [f"source-{due.id}"]
    for src in (due, upload_only):
        again = container.store.get_import_source(src.id)
        assert again is not None and again.next_run_at is not None
        assert again.next_run_at > "2001"


# ---------------------------------------------------------------------------
# A publication change after a synchronisation (I-15)
# ---------------------------------------------------------------------------


def test_an_incremental_refuses_a_generation_built_with_another_publication(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un")])})
    h = Harness(state, mirror, _config(), repo)
    assert h.oai("full").state == "activated"
    h.config = _config(fields={"id": {"display": True}, "type": {"display": True}})
    job = h.oai("incremental")
    assert job.state == "failed"
    assert job.error_code == "resync_required"


def test_a_publication_change_during_a_job_fails_it(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository(
        {
            None: _list_records([_record("oai:1", "Un")], token="p2"),
            "p2": _list_records([_record("oai:2", "Deux")], token=""),
        }
    )
    h = Harness(state, mirror, _config(), repo)
    original = repo.handler

    def change_on_second_page(request: httpx.Request) -> httpx.Response:
        if dict(request.url.params).get("resumptionToken") == "p2":
            h.config = _config(fields={"id": {"display": True}, "type": {"display": True}})
        return original(request)

    repo.handler = change_on_second_page  # type: ignore[method-assign]
    job = h.oai("full")
    assert job.state == "failed"
    assert job.error_code == "projection_changed"
    assert mirror.active_generation("source-1") is None


def test_a_local_rebuild_applies_a_withdrawal_without_the_source(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un"), _record("oai:2", "Deux")])})
    h = Harness(state, mirror, _config(), repo)
    assert h.oai("full").state == "activated"
    first = mirror.active_generation("source-1")
    assert first is not None
    before = len(repo.requests)
    h.config = _config(fields={"id": {"display": True}, "type": {"display": True}})
    job = h.run("source-1", mode="rebuild")
    assert job.state == "activated", job.errors
    assert len(repo.requests) == before  # nothing asked of the source
    rebuilt = mirror.active_generation("source-1")
    assert rebuilt is not None and rebuilt.gen_id != first.gen_id
    from app.sync.projection import fingerprint

    assert rebuilt.fingerprint == fingerprint(h.config)
    # Visibility was checked by the full: the rebuild inherits the date.
    assert rebuilt.visibility_checked_at == first.visibility_checked_at
    stored = [
        json.loads(r[0])
        for r in mirror.reader().execute(
            "SELECT record_json FROM documents WHERE gen_id = ?", (rebuilt.gen_id,)
        )
    ]
    assert stored and all("title" not in r for r in stored)
    # The withdrawn field is no longer searchable either.
    hits = mirror.reader().execute("SELECT COUNT(*) FROM fts WHERE fts MATCH '\"Un\"'").fetchone()
    assert hits[0] == 0


# ---------------------------------------------------------------------------
# L3-e5: declared sources (I-15)
# ---------------------------------------------------------------------------


def test_a_file_source_needs_no_path(client: TestClient, admin_headers: dict[str, str]) -> None:
    resp = client.post(
        "/admin/v1/imports", headers=admin_headers, json={"label": "DC", "kind": "dc_xml_file"}
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["url"] is None
    # A harvested source needs its endpoint.
    resp = client.post(
        "/admin/v1/imports", headers=admin_headers, json={"label": "o", "set_spec": "s3cr3t"}
    )
    assert resp.status_code == 422
    (error,) = resp.json()["error"]["details"]["errors"]
    assert "base URL" in error["msg"]
    # The submitted values are never echoed back.
    assert "s3cr3t" not in resp.text


def test_an_upload_takes_the_settings_of_its_source(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="m", kind="marc_file", metadata_prefix="unimarc")
    resp = client.post(
        f"/admin/v1/imports/upload?source_id={src.id}&mode=upsert",
        headers=admin_headers,
        content=b"00000",
    )
    assert resp.status_code == 202, resp.text
    params = container.jobs.repository.get(resp.json()["job_id"]).params
    assert (params["file_format"], params["marc_flavor"], params["mode"]) == (
        "marc",
        "unimarc",
        "upsert",
    )


def test_deleting_a_source_retires_what_it_published(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="Catalogue", kind="csv_file")
    upload = f"/admin/v1/imports/upload?source_id={src.id}&mode=replace"
    resp = client.post(upload, headers=admin_headers, content=b"id,title\nc1,Un\n")
    assert resp.status_code == 202
    # A job of the source is unfinished: the source stays.
    refused = client.delete(f"/admin/v1/imports/{src.id}", headers=admin_headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "source_busy"
    assert enabled_store.run_next()
    store = container.mirror_store
    assert store.active_generation(f"source-{src.id}") is not None
    assert client.delete(f"/admin/v1/imports/{src.id}", headers=admin_headers).status_code == 204
    assert container.store.get_import_source(src.id) is None
    assert store.active_generations() == []
    assert store.reader().execute("SELECT COUNT(*) FROM tombstones").fetchone()[0] == 1


# ---------------------------------------------------------------------------
# TST-16: interrupted synchronisation, resumption, duplicates, tombstones
# ---------------------------------------------------------------------------


class _Crash(BaseException):
    """The process dies in the middle of a request (power cut, kill -9)."""


def _crashing(repo: Repository, tokens: set[str]) -> None:
    answer = repo.handler

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("resumptionToken") in tokens:
            raise _Crash
        return answer(request)

    repo.handler = handler  # type: ignore[method-assign]


def _datestamps(mirror: MirrorStore) -> dict[str, str]:
    rows = mirror.reader().execute(
        "SELECT d.source_record_id, d.datestamp FROM documents d "
        "JOIN active_generation a USING (gen_id)"
    )
    return {str(r[0]): str(r[1]) for r in rows}


def test_tst16_an_interrupted_full_resumes_at_its_checkpoint(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository(
        {
            None: _list_records([_record("oai:1", "Un"), _record("oai:2", "Deux")], token="p2"),
            "p2": _list_records([_record("oai:3", "Trois")], token="p3"),
            # The repository lists oai:1 again: one record, not two.
            "p3": _list_records([_record("oai:1", "Un"), _record("oai:4", "Quatre")], token=""),
        }
    )
    crash_on = {"p2"}
    _crashing(repo, crash_on)
    h = Harness(state, mirror, _field_visibility(), repo)
    params = {"mode": "full", "url": OAI_URL, "parser": "dc", "metadata_prefix": "oai_dc"}
    job = h.executor.submit("mirror_sync", "source-1", params)
    with pytest.raises(_Crash):
        h.executor.run_next()
    # Half written: never visible.
    assert mirror.active_generation("source-1") is None
    # A new process starts on the same state database and store.
    crash_on.clear()
    restarted = Harness(state, mirror, _field_visibility(), repo)
    assert restarted.executor.recovered == [job.id]
    cut = restarted.executor.repository.get(job.id)
    assert (cut.state, cut.error_code) == ("failed", "interrupted")
    restarted.executor.resume(job.id)
    assert restarted.executor.run_next()
    done = restarted.executor.repository.get(job.id)
    assert done.state == "activated", done.errors
    # Resumed at the checkpoint: the first page is not asked again.
    asked = [r.get("resumptionToken") for r in repo.requests if r.get("verb") == "ListRecords"]
    assert asked == [None, "p2", "p3"]
    assert restarted.ids("source-1") == ["oai:1", "oai:2", "oai:3", "oai:4"]
    # Every record read is counted once, across the interruption.
    assert done.counters["read"] == 5
    assert done.counters["accepted"] == 5


def test_tst16_a_repeated_incremental_changes_nothing(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un"), _record("oai:2", "Deux")])})
    h = Harness(state, mirror, _field_visibility(), repo)
    assert h.oai("full").state == "activated"
    before = _datestamps(mirror)
    for _ in range(2):
        assert h.oai("incremental").state == "activated"
    # Same content, same datestamps: harvesters downstream see no change.
    assert _datestamps(mirror) == before
    assert h.ids("source-1") == ["oai:1", "oai:2"]
    assert h.tombstones() == []


def test_tst16_tombstones_follow_what_was_served(state: SQLiteStore, mirror: MirrorStore) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un")])})
    h = Harness(state, mirror, _field_visibility(), repo)
    assert h.oai("full").state == "activated"
    repo.pages = {
        None: _list_records(
            # oai:9 was never published here: its deletion leaves no trace.
            [_record("oai:1", "", deleted=True), _record("oai:9", "", deleted=True)],
            date="2026-03-02T10:00:00Z",
        )
    }
    job = h.oai("incremental")
    assert job.state == "activated"
    assert h.tombstones() == ["oai:1"]
    assert job.counters["deleted"] == 1
    # Back at the source: published again, its tombstone withdrawn.
    repo.pages = {None: _list_records([_record("oai:1", "Un")], date="2026-03-03T10:00:00Z")}
    assert h.oai("incremental").state == "activated"
    assert h.ids("source-1") == ["oai:1"]
    assert h.tombstones() == []


# ---------------------------------------------------------------------------
# L3 review: resumption, publication state, capacity, projection
# ---------------------------------------------------------------------------


def test_a_resumed_full_starts_from_the_store_checkpoint(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    """The store's checkpoint commits with the data: it is the one to trust."""
    repo = Repository(
        {
            None: _list_records([_record("oai:1", "Un")], token="p2"),
            "p2": _list_records([_record("oai:2", "Deux")], token="p3"),
            "p3": _list_records([_record("oai:3", "Trois")], token=""),
        }
    )
    crash_on = {"p3"}
    _crashing(repo, crash_on)
    h = Harness(state, mirror, _field_visibility(), repo)
    params = {"mode": "full", "url": OAI_URL, "parser": "dc", "metadata_prefix": "oai_dc"}
    job = h.executor.submit("mirror_sync", "source-1", params)
    with pytest.raises(_Crash):
        h.executor.run_next()
    # The process died between the store's commit and the job's own record.
    h.executor.repository.update(job.id, checkpoint=None)
    crash_on.clear()
    restarted = Harness(state, mirror, _field_visibility(), repo)
    restarted.executor.resume(job.id)
    assert restarted.executor.run_next()
    assert restarted.executor.repository.get(job.id).state == "activated"
    asked = [r.get("resumptionToken") for r in repo.requests if r.get("verb") == "ListRecords"]
    assert asked == [None, "p2", "p3"]
    assert restarted.ids("source-1") == ["oai:1", "oai:2", "oai:3"]


def test_an_unpublished_synchronisation_serves_nothing(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record("oai:1", "Un")])})
    h = Harness(state, mirror, _field_visibility(status="unpublished"), repo)
    assert h.oai("full").state == "activated"
    repo.pages = {
        None: _list_records([_record("oai:1", "", deleted=True)], date="2026-03-02T10:00:00Z")
    }
    assert h.oai("incremental").state == "activated"
    # Never published: its deletion leaves no trace (I-7).
    assert h.tombstones() == []
    assert mirror.reader().execute("SELECT COUNT(*) FROM served_ids").fetchone()[0] == 0


def test_the_capacity_counts_every_source(state: SQLiteStore, mirror: MirrorStore) -> None:
    cfg = _config()
    cfg.mirror.max_records = 3
    h = Harness(state, mirror, cfg, Repository({}))
    h.repo = Repository({None: _list_records([_record("oai:1", "Un"), _record("oai:2", "Deux")])})
    assert h.oai("full").state == "activated"
    h.repo = Repository({None: _list_records([_record("oai:3", "Trois"), _record("oai:4", "Q")])})
    job = h.run("source-2", mode="full", url=OAI_URL, parser="dc", metadata_prefix="oai_dc")
    assert (job.state, job.error_code) == ("failed", "mirror_full")
    # A new generation of a source replaces its own: it is not counted twice.
    h.repo = Repository({None: _list_records([_record("oai:1", "Un"), _record("oai:5", "C")])})
    assert h.oai("full").state == "activated"


def test_a_deleted_oai_record_takes_its_children_and_only_them(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    from app.connectors.contracts import Generation
    from app.store.writer import IndexSpec, MirrorWriter
    from app.sync.task import _expand_deletions

    gen = Generation("s", mirror.begin_generation("s", policy_revision=1, fingerprint="f"))
    docs = [
        {"source_record_id": rid, "record": {"id": rid, "type": "x"}, "collections": ["main"]}
        for rid in ("a", "a#1", "a#2", "ab#1", "a%#1", "a_", "a_#1")
    ]
    from app.connectors.contracts import ChangeBatch

    MirrorWriter(mirror, IndexSpec()).apply(gen, ChangeBatch(upserts=tuple(docs)))
    assert sorted(_expand_deletions(mirror, gen, ["a"])) == ["a", "a#1", "a#2"]
    assert sorted(_expand_deletions(mirror, gen, ["a_"])) == ["a_", "a_#1"]


def test_the_fingerprint_tells_a_boolean_from_its_text() -> None:
    from app.sync.projection import fingerprint

    def visible(value: Any) -> AppConfig:
        return _config(
            scope={
                "visibility": {
                    "strategy": "field_predicate",
                    "field": "public",
                    "values": [value],
                }
            }
        )

    assert fingerprint(visible(True)) != fingerprint(visible("True"))


def test_a_local_rebuild_pages_by_row_not_by_offset(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    repo = Repository({None: _list_records([_record(f"oai:{i}", f"T{i}") for i in range(5)])})
    cfg = _config()
    cfg.mirror.page_size = 2
    h = Harness(state, mirror, cfg, repo)
    assert h.oai("full").state == "activated"
    h.config = _config(fields={"id": {"display": True}, "type": {"display": True}})
    h.config.mirror.page_size = 2
    job = h.run("source-1", mode="rebuild")
    assert job.state == "activated", job.errors
    assert job.checkpoint is not None and "after" in json.loads(job.checkpoint)
    assert len(h.ids("source-1")) == 5
