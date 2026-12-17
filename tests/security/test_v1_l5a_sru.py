"""Lot L5-a: the generic SRU 1.1 / 1.2 client, mirror only (decision I-40).

* the explain gives the version (1.1 ≤ v < 1.3), the record schemas and
  the indexes; SRU 2.0 is outside the range, an empty explain describes
  nothing;
* a database is listed with ``cql.allRecords`` by ``startRecord`` pages
  within the explain's ``maximumRecords``; the count read must equal
  ``numberOfRecords``, which must not move: otherwise the job fails and
  nothing is withdrawn. A server refusing ``cql.allRecords`` is level D;
* the record schema is the one the explain announces for the format,
  never guessed, and each record's schema and namespace are checked;
* diagnostics, surrogate ones included, are typed connector errors;
* a full run withdraws by difference (tombstone only if served); with an
  exact identifier index chosen, an absent record is first asked for
  again, the index being checked on a record the run read;
* CQL is built and escaped by Silene; no redirect is followed;
* an SRU source is created only with an acknowledgement, in mirror mode,
  through the expert imports page; the registry entry is level B at most.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_ui.assistant import detect
from app.config.models import AppConfig
from app.connectors.contracts import Capabilities
from app.connectors.detection import Response, classify
from app.connectors.errors import ConnectorError
from app.connectors.levels import LiveChecks, SourceIdentity, support_level
from app.connectors.registry import load_registry
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mapping.sample import sample_source
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.sync import sru
from app.sync.harvest import SETS_FIELD
from app.sync.task import MirrorSyncTask
from tests._publication import published

BASE = "https://catalogue.example.org:8210/biblios"
CANARY = "SILENECANARY5a5a5a5a5a5a5a5a"
RECORDED = Path(__file__).resolve().parents[1] / "fixtures" / "sru" / "zebra-2.2.7"
DETECTION = Path(__file__).resolve().parents[1] / "fixtures" / "detection"

SRW = "http://www.loc.gov/zing/srw/"
DIAG = "http://www.loc.gov/zing/srw/diagnostic/"


# ---------------------------------------------------------------------------
# A small SRU server
# ---------------------------------------------------------------------------


def _explain(version: str, maximum: int, *, schemas: tuple[str, ...] = ("marcxml", "dc")) -> str:
    identifiers = {
        "marcxml": "info:srw/schema/1/marcxml-v1.1",
        "dc": "info:srw/schema/1/dc-v1.1",
    }
    schema_xml = "".join(
        f'<schema name="{s}" identifier="{identifiers[s]}"><title>{s}</title></schema>'
        for s in schemas
    )
    return (
        f'<zs:explainResponse xmlns:zs="{SRW}"><zs:version>{version}</zs:version><zs:record>'
        "<zs:recordSchema>http://explain.z3950.org/dtd/2.0/</zs:recordSchema>"
        "<zs:recordPacking>xml</zs:recordPacking><zs:recordData>"
        '<explain xmlns="http://explain.z3950.org/dtd/2.0/">'
        f'<serverInfo protocol="SRU" version="{version}"><host>catalogue.example.org</host>'
        "<port>8210</port><database>biblios</database></serverInfo>"
        '<indexInfo><index><map><name set="cql">allRecords</name></map></index>'
        '<index><map><name set="rec">id</name></map></index></indexInfo>'
        f"<schemaInfo>{schema_xml}</schemaInfo>"
        f'<configInfo><setting type="maximumRecords">{maximum}</setting></configInfo>'
        "</explain></zs:recordData></zs:record></zs:explainResponse>"
    )


def _diagnostic(number: int, message: str = "") -> str:
    return (
        f'<diag:diagnostic xmlns:diag="{DIAG}"><diag:uri>info:srw/diagnostic/1/{number}'
        f"</diag:uri><diag:message>{escape(message)}</diag:message></diag:diagnostic>"
    )


def _marc(rid: str, title: str) -> str:
    return (
        '<record xmlns="http://www.loc.gov/MARC21/slim"><leader>00000nam a2200000 a 4500</leader>'
        f'<controlfield tag="001">{escape(rid)}</controlfield>'
        f'<datafield tag="245" ind1="0" ind2="0"><subfield code="a">{escape(title)}</subfield>'
        "</datafield>"
        f'<datafield tag="590" ind1=" " ind2=" "><subfield code="a">{CANARY}</subfield>'
        "</datafield></record>"
    )


def _dc(rid: str, title: str) -> str:
    return (
        '<srw_dc:dc xmlns:srw_dc="info:srw/schema/1/dc-schema" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:identifier>{escape(rid)}</dc:identifier><dc:title>{escape(title)}</dc:title>"
        f"<dc:source>{CANARY}</dc:source></srw_dc:dc>"
    )


_ID_RE = re.compile(r'rec\.id (==|exact) "((?:[^"\\]|\\.)*)"')


class Sru:
    """An SRU 1.x database answering explain and searchRetrieve."""

    def __init__(self, records: list[tuple[str, str]], *, version: str = "1.2") -> None:
        self.records = list(records)
        self.version = version
        self.maximum = 50
        self.refuse_all_records = False
        self.ignore_ids = False
        self.wrong_schema = False
        self.claims: int | None = None  # a numberOfRecords that lies
        self.requests: list[dict[str, str]] = []
        self.asked: list[list[str]] = []
        self.on_request: Callable[[dict[str, str]], None] | None = None

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle), follow_redirects=False)

    def handle(self, request: httpx.Request) -> httpx.Response:
        params = {k: v[0] for k, v in parse_qs(urlsplit(str(request.url)).query).items()}
        self.requests.append(params)
        if self.on_request is not None:
            self.on_request(params)
        if params.get("operation") == "explain":
            return self._xml(_explain(self.version, self.maximum))
        query = params["query"]
        if query == "cql.allRecords = 1":
            if self.refuse_all_records:
                return self._search(0, [], diagnostic=_diagnostic(16, "cql.allRecords"))
            matched = self.records
        else:
            wanted = [re.sub(r"\\(.)", r"\1", m.group(2)) for m in _ID_RE.finditer(query)]
            self.asked.append(wanted)
            if self.ignore_ids:
                matched = []
            else:
                matched = [r for r in self.records if r[0] in wanted]
        start = int(params["startRecord"])
        maximum = int(params["maximumRecords"])
        page = matched[start - 1 : start - 1 + maximum]
        return self._search(
            len(matched) if self.claims is None else self.claims,
            [(start + i, r) for i, r in enumerate(page)],
            schema=params.get("recordSchema", ""),
        )

    def _search(
        self,
        total: int,
        records: list[tuple[int, tuple[str, str]]],
        *,
        schema: str = "",
        diagnostic: str = "",
    ) -> httpx.Response:
        parts = []
        for position, (rid, title) in records:
            if schema == "dc" and not self.wrong_schema:
                data = _dc(rid, title)
            elif schema in {"marcxml", "dc"}:
                data = _marc(rid, title)
            else:
                schema, data = "info:srw/schema/1/diagnostics-v1.1", _diagnostic(66, schema)
            parts.append(
                f"<zs:record><zs:recordSchema>{schema}</zs:recordSchema>"
                "<zs:recordPacking>xml</zs:recordPacking>"
                f"<zs:recordData>{data}</zs:recordData>"
                f"<zs:recordPosition>{position}</zs:recordPosition></zs:record>"
            )
        diagnostics = f"<zs:diagnostics>{diagnostic}</zs:diagnostics>" if diagnostic else ""
        return self._xml(
            f'<zs:searchRetrieveResponse xmlns:zs="{SRW}"><zs:version>{self.version}</zs:version>'
            f"<zs:numberOfRecords>{total}</zs:numberOfRecords>"
            f"<zs:records>{''.join(parts)}</zs:records>{diagnostics}"
            "</zs:searchRetrieveResponse>"
        )

    @staticmethod
    def _xml(body: str) -> httpx.Response:
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/xml"})


def _records(n: int) -> list[tuple[str, str]]:
    return [(f"rec-{i:03d}", f"Notice {i}") for i in range(1, n + 1)]


def _info(source: Sru) -> sru.Explain:
    with source.client() as client:
        return sru.explain(client, BASE)


def _read(source: Sru, fmt: sru.RecordFormat = "dc", **kwargs: Any) -> list[str]:
    with source.client() as client:
        info = sru.explain(client, BASE)
        return [
            rid
            for page in sru.record_pages(client, BASE, info, fmt, sleep=lambda _s: None, **kwargs)
            for rid, _doc in page.documents
        ]


# ---------------------------------------------------------------------------
# Explain
# ---------------------------------------------------------------------------


def _recorded(name: str) -> Callable[[], httpx.Client]:
    body = (RECORDED / name).read_bytes()
    return lambda: httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=body))
    )


@pytest.mark.parametrize(
    ("name", "version"), [("explain-1.2.xml", "1.2"), ("explain-1.1.xml", "1.1")]
)
def test_a_recorded_explain_gives_version_schemas_and_indexes(name: str, version: str) -> None:
    with _recorded(name)() as client:
        info = sru.explain(client, BASE)
    assert info.version == version
    assert info.database == "public"
    assert info.maximum_records == 50
    assert info.schema_for("dc").name == "dc"
    assert info.schema_for("marc21").name == "marcxml"
    assert info.announces("rec.id") and info.announces("cql.allRecords")
    assert not info.announces("dc.identifier")


def test_sru_2_0_is_outside_the_supported_range() -> None:
    # Recorded: the server answers SRU 2.0 to an explain without a version.
    with _recorded("explain-without-version.xml")() as client, pytest.raises(ConnectorError) as exc:
        sru.explain(client, BASE)
    assert (exc.value.kind, exc.value.code) == ("unsupported", "unsupported_backend_version")


@pytest.mark.parametrize(
    "body",
    [
        (DETECTION / "negative" / "sru-zebra-empty-explain.xml").read_bytes(),
        b"<html><body>Catalogue</body></html>",
        b'{"version": "1.2"}',
    ],
)
def test_an_explain_that_describes_nothing_is_refused(body: bytes) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=body))
    )
    with client, pytest.raises(ConnectorError) as exc:
        sru.explain(client, BASE)
    assert exc.value.kind == "invalid_data"


def test_a_server_refusing_1_2_is_asked_again_in_1_1() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        version = request.url.params["version"]
        asked.append(version)
        if version == "1.2":
            body = (
                f'<zs:explainResponse xmlns:zs="{SRW}"><zs:version>1.1</zs:version>'
                f"<zs:diagnostics>{_diagnostic(5, '1.2')}</zs:diagnostics></zs:explainResponse>"
            )
            return httpx.Response(200, content=body.encode())
        return httpx.Response(200, content=_explain("1.1", 20).encode())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert sru.explain(client, BASE).version == "1.1"
    assert asked == ["1.2", "1.1"]


def test_a_schema_is_never_guessed() -> None:
    source = Sru(_records(1))
    source_explain = _explain("1.2", 50, schemas=("marcxml",))
    with httpx.Client(
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=source_explain))
    ) as client:
        info = sru.explain(client, BASE)
    with pytest.raises(ConnectorError) as exc:
        info.schema_for("dc")
    assert exc.value.code == "invalid_configuration"
    assert source.requests == []


# ---------------------------------------------------------------------------
# Records, schemas and diagnostics
# ---------------------------------------------------------------------------


def test_recorded_marcxml_and_dc_records_are_read() -> None:
    with _recorded("explain-1.2.xml")() as client:
        info = sru.explain(client, BASE)
    with _recorded("search-marcxml-1.2.xml")() as client:
        page = sru.search(client, BASE, info, sru.ALL_RECORDS, start=1, maximum=3, schema=None)
    schema = info.schema_for("marc21")
    docs = [sru.record_document(r, schema, "marc21") for r in page.records]
    assert page.total == 220
    assert [d["id"] for d in docs if d] == ["silene-v1-0001", "silene-v1-0002", "silene-v1-0003"]
    assert all(d and d.get("title") for d in docs)
    with _recorded("explain-1.1.xml")() as client:
        info11 = sru.explain(client, BASE)
    with _recorded("search-dc-1.1.xml")() as client:
        page = sru.search(client, BASE, info11, sru.ALL_RECORDS, start=4, maximum=3, schema=None)
    dc = [sru.record_document(r, info11.schema_for("dc"), "dc") for r in page.records]
    assert [d["id"] for d in dc if d] == ["silene-v1-0004", "silene-v1-0005", "silene-v1-0006"]
    assert [r.position for r in page.records] == [4, 5, 6]


def test_a_record_in_another_schema_than_asked_is_refused() -> None:
    with _recorded("explain-1.2.xml")() as client:
        info = sru.explain(client, BASE)
    with _recorded("search-marcxml-1.2.xml")() as client:
        page = sru.search(client, BASE, info, sru.ALL_RECORDS, start=1, maximum=3, schema=None)
    record = page.records[0]
    with pytest.raises(AppError) as exc:
        sru.record_document(record, info.schema_for("dc"), "dc")
    assert (exc.value.code, exc.value.status_code) == ("record_schema_mismatch", 502)
    # The schema named right, the namespace wrong: refused too.
    renamed = sru.SruRecord("dc", record.position, record.element)
    with pytest.raises(AppError) as exc:
        sru.record_document(renamed, info.schema_for("dc"), "dc")
    assert exc.value.code == "record_schema_mismatch"


@pytest.mark.parametrize(
    ("name", "kind", "code"),
    [
        ("diagnostic-unknown-schema.xml", "invalid_configuration", "backend_rejected_request"),
        ("diagnostic-unsupported-index.xml", "invalid_configuration", "backend_rejected_request"),
        ("diagnostic-syntax.xml", "invalid_configuration", "backend_rejected_request"),
        ("diagnostic-out-of-range.xml", "invalid_data", "bad_gateway"),
    ],
)
def test_recorded_diagnostics_are_typed_errors(name: str, kind: str, code: str) -> None:
    with _recorded("explain-1.2.xml")() as client:
        info = sru.explain(client, BASE)
    with _recorded(name)() as client, pytest.raises(ConnectorError) as exc:
        sru.search(client, BASE, info, sru.ALL_RECORDS, start=1, maximum=3, schema=None)
    assert (exc.value.kind, exc.value.code) == (kind, code)
    assert str(exc.value.details["diagnostic"]).startswith("info:srw/diagnostic/1/")


@pytest.mark.parametrize(
    ("number", "kind", "code"),
    [
        (1, "unavailable", "backend_unavailable"),
        (3, "access_denied", "backend_access_denied"),
        (4, "unsupported", "unsupported_operation"),
        (5, "unsupported", "unsupported_backend_version"),
        (7, "invalid_configuration", "backend_rejected_request"),
        (235, "invalid_configuration", "backend_rejected_request"),
        (61, "invalid_data", "bad_gateway"),
    ],
)
def test_diagnostics_map_to_the_connector_taxonomy(number: int, kind: str, code: str) -> None:
    error = sru.diagnostic_error(
        sru.Diagnostic(f"info:srw/diagnostic/1/{number}", "m", "d"), "a test"
    )
    assert (error.kind, error.code) == (kind, code)


def test_a_count_without_records_is_read_but_a_lookup_found_nothing() -> None:
    with _recorded("explain-1.1.xml")() as client:
        info = sru.explain(client, BASE)
    # Recorded: ``rec.id exact`` silently finds nothing on this server.
    with _recorded("search-exact-1.1-finds-nothing.xml")() as client:
        page = sru.search(client, BASE, info, "x", start=1, maximum=1, schema=None)
    assert (page.total, page.records) == (0, ())


# ---------------------------------------------------------------------------
# CQL and transport
# ---------------------------------------------------------------------------


def test_cql_terms_are_quoted_and_escaped() -> None:
    assert sru.cql_term('a"b') == '"a\\"b"'
    assert sru.cql_term("pub*") == '"pub\\*"'
    assert sru.cql_term("a?b^c\\d") == '"a\\?b\\^c\\\\d"'
    with pytest.raises(ConnectorError):
        sru.cql_term("a\nb")
    assert sru.id_query("rec.id", ["1", "2"], "1.2") == 'rec.id == "1" or rec.id == "2"'
    assert sru.id_query("rec.id", ["1"], "1.1") == 'rec.id exact "1"'
    with pytest.raises(ConnectorError):
        sru.id_query("rec.id or x", ["1"], "1.2")


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "backend_access_denied"),
        (403, "backend_access_denied"),
        (404, "backend_rejected_request"),
        (429, "backend_quota_exceeded"),
        (500, "backend_unavailable"),
    ],
)
def test_http_refusals_are_typed(status: int, code: str) -> None:
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(status, headers={"retry-after": "0"})
        )
    )
    with client, pytest.raises(AppError) as exc:
        sru.explain(client, BASE, sleep=lambda _s: None)
    assert exc.value.code == code


def test_no_redirect_is_followed() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(AppError):
            sru.explain(client, BASE)
    assert len(seen) == 1 and "169.254" not in seen[0]


@pytest.mark.parametrize(
    "typed",
    [
        "https://user:secret@catalogue.example.org/biblios",
        "https://catalogue.example.org/biblios?operation=explain",
        "https://catalogue.example.org/biblios#top",
    ],
)
def test_an_address_with_a_secret_or_a_query_is_refused(typed: str) -> None:
    with pytest.raises(AppError) as exc:
        sru.database_url(typed)
    assert (exc.value.code, exc.value.status_code) == ("invalid_parameter", 400)
    assert "secret" not in exc.value.message


def test_the_database_is_the_last_segment_of_the_path() -> None:
    assert sru.database_name("http://h:8210/biblios") == "biblios"
    assert sru.database_name("http://h:8210/sru/auth%20orities/") == "auth orities"
    assert sru.database_name("http://h:8210") is None


# ---------------------------------------------------------------------------
# Listing a database
# ---------------------------------------------------------------------------


def test_every_record_is_read_by_pages_within_the_explain_maximum() -> None:
    source = Sru(_records(23))
    source.maximum = 10
    assert _read(source) == [f"rec-{i:03d}" for i in range(1, 24)]
    searches = [r for r in source.requests if r.get("operation") == "searchRetrieve"]
    assert [r["startRecord"] for r in searches] == ["1", "11", "21"]
    assert {r["maximumRecords"] for r in searches} == {"10"}
    assert {r["recordSchema"] for r in searches} == {"dc"}
    assert {r["query"] for r in searches} == {"cql.allRecords = 1"}
    assert {r["version"] for r in searches} == {"1.2"}


def test_an_empty_database_is_read_in_one_request() -> None:
    source = Sru([])
    assert _read(source) == []
    assert len([r for r in source.requests if r.get("operation") == "searchRetrieve"]) == 1


def test_a_count_that_moves_while_read_fails_the_read() -> None:
    source = Sru(_records(30))
    source.maximum = 10

    def grow(params: dict[str, str]) -> None:
        if params.get("startRecord") == "11":
            source.records.append(("rec-999", "New"))

    source.on_request = grow
    with pytest.raises(AppError) as exc:
        _read(source)
    assert (exc.value.code, exc.value.status_code) == ("source_changed", 409)


def test_a_count_that_does_not_match_what_was_read_fails_the_read() -> None:
    source = Sru(_records(5))
    source.claims = 7  # numberOfRecords says 7, only 5 come
    with pytest.raises(AppError) as exc:
        _read(source)
    assert exc.value.code == "source_changed"


def test_a_server_refusing_all_records_is_level_d() -> None:
    source = Sru(_records(3))
    source.refuse_all_records = True
    with pytest.raises(AppError) as exc:
        _read(source)
    assert (exc.value.code, exc.value.status_code) == ("enumeration_refused", 409)
    assert exc.value.details["level"] == "D"


def test_a_listing_stops_at_its_page_limit() -> None:
    source = Sru(_records(30))
    source.maximum = 10
    with pytest.raises(ConnectorError) as exc:
        _read(source, max_pages=2)
    assert exc.value.code == "backend_unavailable"


def test_an_unknown_schema_answer_fails_the_read() -> None:
    source = Sru(_records(2))
    with source.client() as client:
        info = sru.explain(client, BASE)
        bogus = sru.Schema("bogus", "info:srw/schema/1/dc-v1.1")
        object.__setattr__(info, "schemas", (bogus,))
        with pytest.raises(ConnectorError) as exc:
            list(sru.record_pages(client, BASE, info, "dc"))
    assert exc.value.details["diagnostic_number"] == 66


# ---------------------------------------------------------------------------
# Synchronisation
# ---------------------------------------------------------------------------


def _config(status: str = "public") -> AppConfig:
    return published({"backend": {"type": "mirror"}}, status=status)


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
        self, state: SQLiteStore, mirror: MirrorStore, source: Sru, status: str = "public"
    ) -> None:
        self.mirror = mirror
        self.source = source
        self.executor = JobExecutor(JobRepository(state), start_thread=False)
        self.executor.register(
            "mirror_sync",
            lambda job: MirrorSyncTask(
                job,
                store=mirror,
                config=lambda: _config(status),
                client_factory=source.client,
                sleep=lambda _s: None,
            ),
        )

    def params(self, mode: str = "full", **extra: Any) -> dict[str, Any]:
        return {
            "mode": mode,
            "url": BASE,
            "connector": "sru",
            "record_format": "dc",
            "id_index": None,
            **extra,
        }

    def run(self, mode: str = "full", **extra: Any) -> Job:
        job = self.executor.submit("mirror_sync", "source-1", self.params(mode, **extra))
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def stored(self) -> dict[str, dict[str, Any]]:
        rows = self.mirror.reader().execute(
            "SELECT d.source_record_id, d.record_json FROM documents d "
            "JOIN active_generation a USING (gen_id)"
        )
        return {str(r[0]): json.loads(r[1]) for r in rows}


def _tombstones(mirror: MirrorStore) -> list[str]:
    return sorted(str(r[0]) for r in mirror.reader().execute("SELECT public_id FROM tombstones"))


@pytest.mark.parametrize("fmt", ["dc", "marc21"])
def test_a_full_synchronisation_stores_the_public_projection(
    state: SQLiteStore, mirror: MirrorStore, fmt: str
) -> None:
    source = Sru(_records(12))
    source.maximum = 5
    h = Harness(state, mirror, source)
    job = h.run(record_format=fmt)
    assert job.state == "activated", job.errors
    stored = h.stored()
    assert sorted(stored) == [f"rec-{i:03d}" for i in range(1, 13)]
    assert stored["rec-001"]["title"] == "Notice 1"
    # Field 590 / dc:source holds a canary no approved field displays.
    assert CANARY not in json.dumps(stored)
    assert job.counters["read"] == 12


def test_records_belong_to_their_database(
    state: SQLiteStore, mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = Sru(_records(1))
    with source.client() as client:
        info = sru.explain(client, BASE)
        [page] = list(sru.record_pages(client, BASE, info, "dc"))
    assert page.documents[0][1].get(SETS_FIELD) is None  # set by the task
    seen: list[dict[str, Any]] = []
    original = MirrorSyncTask._sru_pages

    def spy(self: MirrorSyncTask, gen: Any, resume: dict[str, Any]) -> Any:
        for p in original(self, gen, resume):
            seen.extend(doc for _rid, doc in p.upserts)
            yield p

    monkeypatch.setattr(MirrorSyncTask, "_sru_pages", spy)
    assert Harness(state, mirror, source).run().state == "activated"
    assert [d[SETS_FIELD] for d in seen] == [["biblios"]]


def test_a_full_run_withdraws_by_difference_with_a_tombstone_if_served(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    mirror.sync_serving(True)
    source = Sru(_records(3))
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    source.records.pop()
    job = h.run()
    assert job.state == "activated", job.errors
    assert sorted(h.stored()) == ["rec-001", "rec-002"]
    assert _tombstones(mirror) == ["rec-003"]
    assert source.asked == []  # no identifier index: the count is the proof


def test_a_record_never_served_leaves_no_tombstone(state: SQLiteStore, mirror: MirrorStore) -> None:
    source = Sru(_records(2))
    h = Harness(state, mirror, source, status="unpublished")
    assert h.run().state == "activated"
    source.records.pop()
    assert h.run().state == "activated"
    assert sorted(h.stored()) == ["rec-001"]
    assert _tombstones(mirror) == []


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("duplicate", "source_changed"),
        ("count", "source_changed"),
        ("schema", "record_schema_mismatch"),
        ("refuse", "enumeration_refused"),
    ],
)
def test_a_failed_run_withdraws_nothing(
    state: SQLiteStore, mirror: MirrorStore, change: str, code: str
) -> None:
    mirror.sync_serving(True)
    source = Sru(_records(6))
    source.maximum = 3
    h = Harness(state, mirror, source)
    assert h.run().state == "activated"
    source.records.pop()  # gone at the source...
    if change == "duplicate":
        # ...and a record listed twice (the database moved while read).
        source.records[3] = source.records[0]
    elif change == "count":
        source.claims = 6
    elif change == "schema":
        source.wrong_schema = True
    else:
        source.refuse_all_records = True
    job = h.run()
    assert (job.state, job.error_code) == ("failed", code)
    assert sorted(h.stored()) == [f"rec-{i:03d}" for i in range(1, 7)]
    assert _tombstones(mirror) == []


@pytest.mark.parametrize("fmt", ["dc", "marc21"])
@pytest.mark.parametrize("where", ["same page", "next page"])
def test_an_identifier_two_records_share_is_named_not_unique(
    state: SQLiteStore, mirror: MirrorStore, fmt: str, where: str
) -> None:
    # Review of L5 (finding 8): two different records under one identifier
    # (the first dc:identifier, or 001) failed every run with "the database
    # moved... run again", which no run again can fix.
    mirror.sync_serving(True)
    source = Sru(_records(6))
    source.maximum = 3
    h = Harness(state, mirror, source)
    assert h.run(record_format=fmt).state == "activated"
    shared = source.records[0][0]
    source.records[1 if where == "same page" else 3] = (shared, "Another record")
    job = h.run(record_format=fmt)
    assert (job.state, job.error_code) == ("failed", "duplicate_identifier")
    text = json.dumps(job.errors)
    assert "not unique" in text and shared in text and "run again" not in text
    assert sorted(h.stored()) == [f"rec-{i:03d}" for i in range(1, 7)]
    assert _tombstones(mirror) == []


def test_one_record_listed_on_one_page_twice_is_an_identifier_not_unique(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    # One answer is one view of the database: the same record twice in it
    # is not a shift between two pages.
    source = Sru(_records(6))
    source.maximum = 3
    source.records[1] = source.records[0]
    job = Harness(state, mirror, source).run()
    assert (job.state, job.error_code) == ("failed", "duplicate_identifier")


def test_an_absent_record_is_asked_for_again_before_it_is_withdrawn(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    mirror.sync_serving(True)
    source = Sru(_records(30))
    source.maximum = 10
    h = Harness(state, mirror, source)
    assert h.run(id_index="rec.id").state == "activated"
    del source.records[25:]  # five withdrawn at the source
    job = h.run(id_index="rec.id")
    assert job.state == "activated", job.errors
    # The index is checked on a record the run read, then the absent are
    # asked for by batches of the explain's maximum at most.
    assert source.asked == [["rec-001"], [f"rec-{i:03d}" for i in range(26, 31)]]
    assert len(h.stored()) == 25
    assert _tombstones(mirror) == [f"rec-{i:03d}" for i in range(26, 31)]


def test_a_record_a_shifted_listing_missed_is_kept(state: SQLiteStore, mirror: MirrorStore) -> None:
    mirror.sync_serving(True)
    source = Sru(_records(20))
    source.maximum = 10
    h = Harness(state, mirror, source)
    assert h.run(id_index="rec.id").state == "activated"
    hidden: list[tuple[str, str]] = []

    def shift(params: dict[str, str]) -> None:
        # Between pages rec-015 leaves the listing and a new record fills
        # the count; asked for by identifier, rec-015 is still there.
        if params.get("startRecord") == "11" and not hidden:
            hidden.append(source.records.pop(14))
            source.records.append(("rec-021", "Nouvelle"))
        if params.get("query", "").startswith("rec.id") and hidden:
            source.records.append(hidden.pop())

    source.on_request = shift
    job = h.run(id_index="rec.id")
    assert job.state == "activated", job.errors
    assert source.asked == [["rec-001"], ["rec-015"]]
    assert "rec-015" in h.stored() and "rec-021" in h.stored()
    assert _tombstones(mirror) == []


def test_an_index_that_finds_nothing_withdraws_nothing(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    mirror.sync_serving(True)
    source = Sru(_records(3))
    h = Harness(state, mirror, source)
    assert h.run(id_index="rec.id").state == "activated"
    source.records.pop()
    source.ignore_ids = True  # the server maps the relation to nothing
    job = h.run(id_index="rec.id")
    assert (job.state, job.error_code) == ("failed", "id_index_unusable")
    assert sorted(h.stored()) == ["rec-001", "rec-002", "rec-003"]
    assert _tombstones(mirror) == []


def test_an_index_the_explain_does_not_announce_is_refused(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    job = Harness(state, mirror, Sru(_records(1))).run(id_index="dc.identifier")
    assert (job.state, job.error_code) == ("failed", "invalid_configuration")


def test_an_sru_source_takes_no_incremental(state: SQLiteStore, mirror: MirrorStore) -> None:
    job = Harness(state, mirror, Sru(_records(1))).run("incremental")
    assert (job.state, job.error_code) == ("failed", "full_only")


def test_a_resumed_run_reads_no_page_again(state: SQLiteStore, mirror: MirrorStore) -> None:
    source = Sru(_records(30))
    source.maximum = 10
    h = Harness(state, mirror, source)
    job = h.executor.submit("mirror_sync", "source-1", h.params())

    def pause(params: dict[str, str]) -> None:
        if params.get("startRecord") == "21":
            h.executor.pause(job.id)

    source.on_request = pause
    assert h.executor.run_next()
    assert h.executor.repository.get(job.id).state == "paused"
    source.on_request = None
    source.requests.clear()
    h.executor.resume(job.id)
    assert h.executor.run_next()
    done = h.executor.repository.get(job.id)
    assert done.state == "activated", done.errors
    starts = [r["startRecord"] for r in source.requests if "startRecord" in r]
    assert starts == ["21"]
    assert len(h.stored()) == 30


# ---------------------------------------------------------------------------
# Admin API and UI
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


def _create(client: TestClient, headers: dict[str, str], **body: Any) -> httpx.Response:
    payload = {"label": "Catalogue SRU", "kind": "sru", "url": BASE, "metadata_prefix": "dc"}
    payload.update(body)
    return client.post("/admin/v1/imports", headers=headers, json=payload)


def test_an_sru_source_needs_the_acknowledgement(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    before = container.store.list_import_sources()
    refused = _create(client, admin_headers)
    assert refused.status_code == 400, refused.text
    error = refused.json()["error"]
    assert error["code"] == "acknowledgement_required"
    assert "42952" in error["message"] and "OAI-PMH" in error["message"]
    assert container.store.list_import_sources() == before


def test_an_sru_source_names_its_format_and_runs_in_full(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    missing = _create(client, admin_headers, metadata_prefix=None, acknowledge=True)
    assert missing.status_code == 400
    assert missing.json()["error"]["code"] == "invalid_parameter"
    bad_index = _create(client, admin_headers, set_spec="rec.id or x", acknowledge=True)
    assert bad_index.status_code == 422
    secret = _create(
        client, admin_headers, url="https://u:secret@h.example.org/db", acknowledge=True
    )
    assert secret.status_code == 422 and "secret" not in secret.text
    created = _create(
        client, admin_headers, metadata_prefix="MARC21", set_spec="rec.id", acknowledge=True
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["metadata_prefix"], body["set_spec"]) == ("marc21", "rec.id")
    sid = body["id"]
    refused = client.post(
        f"/admin/v1/imports/{sid}/run", headers=admin_headers, json={"mode": "incremental"}
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "full_only"
    run = client.post(f"/admin/v1/imports/{sid}/run", headers=admin_headers)
    assert run.status_code == 202, run.text
    job = enabled_store.repository.get(run.json()["job_id"])
    assert job.params == {
        "mode": "full",
        "url": BASE,
        "connector": "sru",
        "record_format": "marc21",
        "id_index": "rec.id",
        # Decision I-60 (lot L8-p): the job reads the source within its
        # declared perimeter, which its parameters now carry.
        "address_scope": "auto",
    }


def test_the_imports_page_creates_an_sru_source_only_when_acknowledged(
    client: TestClient, admin_ui_session: str, enabled_store: JobExecutor
) -> None:
    form = {
        "csrf_token": admin_ui_session,
        "label": "SRU UI",
        "kind": "sru",
        "url": BASE + "/",
        "sru_format": "dc",
        "sru_id_index": "rec.id",
    }
    page = client.get("/admin/ui/imports")
    assert 'name="sru_acknowledge"' in page.text and "42952" in page.text
    refused = client.post("/admin/ui/imports/add", data=form)
    assert refused.status_code == 400
    assert not [s for s in container.store.list_import_sources() if s.label == "SRU UI"]
    bad = client.post(
        "/admin/ui/imports/add", data={**form, "sru_acknowledge": "1", "sru_format": "x"}
    )
    assert bad.status_code == 400
    done = client.post("/admin/ui/imports/add", data={**form, "sru_acknowledge": "1"})
    assert done.status_code == 200, done.text
    [stored] = [s for s in container.store.list_import_sources() if s.label == "SRU UI"]
    assert (stored.url, stored.metadata_prefix, stored.set_spec) == (BASE, "dc", "rec.id")


# ---------------------------------------------------------------------------
# Registry, level, detection and the assistant
# ---------------------------------------------------------------------------


def test_the_registry_offers_sru_in_mirror_mode_at_level_b_at_most() -> None:
    entry = load_registry()["sru"]
    [interface] = entry.interfaces
    assert interface.modes == ("mirror",) and interface.adapter == "sru_v1"
    assert interface.credentials == "anonymous_only"
    assert entry.visibility.strategy == "verified_public_surface"
    assert "42952" in entry.visibility.notes and "OAI-PMH" in entry.visibility.notes
    assert entry.qualification.status == "certified"
    assert {t.line for t in entry.qualification.tested_versions} == {"1.1", "1.2"}
    # What a full SRU read offers the mirror: a listing, exact counts.
    caps = LiveChecks(
        Capabilities(
            text_search=False,
            lookup=False,
            filters=False,
            facets=False,
            sorts=False,
            suggest=False,
            date_range=False,
            enumeration=True,
            exact_totals=True,
            deletions=False,
            max_depth=None,
            visibility="public_surface",
        )
    )

    def level(version: str | None, visibility: Any = "passed") -> str:
        identity = SourceIdentity("sru", "protocol_recognized", version)
        return support_level(identity, entry, caps, visibility).level

    assert level("1.2") == "B" and level("1.1") == "B"
    assert level("2.0") == "C" and level(None) == "C"
    assert level("1.2", "absent") == "D"


def test_detection_needs_an_explain_that_describes_a_server() -> None:
    recorded = (DETECTION / "sru-zebra-2.2.7-explain.xml").read_bytes()
    finding = classify("sru_explain", Response(200, {}, recorded))
    assert finding is not None
    assert (finding.product, finding.detection_class, finding.version) == (
        "sru",
        "protocol_recognized",
        "1.2",
    )
    empty = (DETECTION / "negative" / "sru-zebra-empty-explain.xml").read_bytes()
    assert classify("sru_explain", Response(200, {}, empty)) is None
    probes = [s.probe_path for s in load_registry()["sru"].signatures]
    assert probes == ["?operation=explain&version=1.2"]


def _answering(body: bytes) -> Callable[..., httpx.Client]:
    # Decision I-60 (lot L8-p): the assistant's probe client takes the
    # declared perimeter of the host; a recorded answer ignores it.
    return lambda *_perimeter: httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(200, content=body, headers={"content-type": "text/xml"})
        )
    )


def test_the_assistant_sends_sru_to_the_expert_imports_page() -> None:
    body = (RECORDED / "explain-1.2.xml").read_bytes()
    found = detect.find_source(BASE, _answering(body))
    assert (found.route, found.product, found.version) == ("expert", "sru", "1.2")
    newer = (RECORDED / "explain-without-version.xml").read_bytes()
    found = detect.find_source(BASE, _answering(newer))
    assert (found.route, found.reason) == ("sheet", "unsupported_version")


def test_the_assistant_page_links_sru_to_the_imports_page(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = (RECORDED / "explain-1.2.xml").read_bytes()
    monkeypatch.setattr(detect, "probe_client", _answering(body))
    page = client.post(
        "/admin/ui/setup/connect/detect",
        data={"csrf_token": admin_ui_session, "address": BASE},
    )
    assert page.status_code == 200, page.text
    assert 'href="/admin/ui/imports"' in page.text
    assert "/connect/source" not in page.text  # never the simple path


# ---------------------------------------------------------------------------
# Mapping sample
# ---------------------------------------------------------------------------


def test_a_mapping_sample_reads_the_first_records_only() -> None:
    source = Sru(_records(40))
    source.maximum = 50
    sample = sample_source(
        "sru",
        {"url": BASE, "connector": "sru", "record_format": "dc"},
        limit=5,
        client_factory=source.client,
        sleep=lambda _s: None,
    )
    assert [rid for rid, _doc in sample.records] == [f"rec-{i:03d}" for i in range(1, 6)]
    assert sample.records[0][1][SETS_FIELD] == ["biblios"]
    searches = [r for r in source.requests if r.get("operation") == "searchRetrieve"]
    assert [r["maximumRecords"] for r in searches] == ["5"]
