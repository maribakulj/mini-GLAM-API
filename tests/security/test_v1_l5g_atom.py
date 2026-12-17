"""Lots L5-f and L5-g: the AtoM profile over OAI-PMH Dublin Core, offline.

AtoM itself is qualified by ``tests/qualification/atom`` against the live
instance of ``qualification.yml``; here, on the answers recorded from it
(``tests/fixtures/atom-2.10.2``):

* detection: ``confirmed`` needs AtoM's ``Identify`` on ``/;oai`` and the
  version its EAD export names, at the same origin (I-43); the export is
  a located probe, read from the first ``ListRecords`` page, within the
  probe budget; ``Identify`` alone is ``probable``, with no version;
* levels: C while the profile is not certified, A only on a certified,
  tested line; the generic OAI-PMH fallback at B;
* the registry: a located probe proves a version, named in ``LOCATORS``;
* synchronisation: Dublin Core, every set; a full run asks again by
  ``GetRecord`` for each description it did not read before any
  withdrawal, and any answer but ``idDoesNotExist`` stops it with nothing
  withdrawn; an incremental run withdraws nothing (I-44);
* the API, the sample, the mapping profile, the assistant's route, the
  harness's descriptor and the workflow's job.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_ui.assistant import detect as assistant_detect
from app.config.models import AppConfig
from app.connectors import detection
from app.connectors.detection import (
    LOCATORS,
    Response,
    detect_atom_ead_version,
    detect_atom_oai,
    locate_atom_description,
)
from app.connectors.registry import RegistryEntry, load_mapping_profile, load_registry
from app.errors import AppError
from app.importers import normalize_metadata_prefix
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mapping.sample import sample_source
from app.mapping.service import mapping_profile
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.sync import atom, koha
from app.sync.harvest import SETS_FIELD
from app.sync.task import MirrorSyncTask
from tests._publication import published

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "atom-2.10.2"
MANIFEST: dict[str, Any] = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
BASE = "http://atom.example.org"
OAI_URL = f"{BASE}/;oai"
PREFIX = MANIFEST["identifier_prefix"]
SET_A = PREFIX + str(MANIFEST["descriptions"]["silene-v1-col-a"]["oai_local_identifier"])
SET_B = PREFIX + str(MANIFEST["descriptions"]["silene-v1-col-b"]["oai_local_identifier"])
RECORD = re.compile(r"<record>.*?</record>", re.S)
HEADER_ID = re.compile(r"<header>\s*<identifier>([^<]+)</identifier>")
TOKEN = re.compile(r"<resumptionToken[^>]*>[^<]*</resumptionToken>")


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _last_page(body: str) -> str:
    """A page with its resumption token removed: the list ends there."""
    return TOKEN.sub("", body)


class Atom:
    """An AtoM answering with the recorded pages (an ``httpx.MockTransport``)."""

    PAGES = ("oai-list-records-oai_dc-col-a-page1.xml", "oai-list-records-oai_dc-col-a-page2.xml")

    def __init__(
        self,
        *,
        ead: str | None = None,
        pages: int = 2,
        get_error: str | None = None,
    ) -> None:
        self.ead = _fixture("ead-public.xml") if ead is None else ead
        self.pages = pages
        self.get_error = get_error
        self.records: dict[str, str] = {}
        for name in (*self.PAGES, "oai-list-records-oai_dc-col-b-page1.xml"):
            for block in RECORD.findall(_fixture(name)):
                found = HEADER_ID.search(block)
                assert found is not None
                self.records[found.group(1)] = block
        # What GetRecord serves: every description recorded as listed.
        self.served = set(self.records)
        self.requests: list[httpx.Request] = []

    def _xml(self, text: str) -> httpx.Response:
        return httpx.Response(200, text=text, headers={"content-type": "text/xml"})

    def _get_record(self, identifier: str) -> httpx.Response:
        if self.get_error:
            error = _fixture("oai-error-id-does-not-exist.xml").replace(
                'code="idDoesNotExist"', f'code="{self.get_error}"'
            )
            return self._xml(error)
        if identifier not in self.served:
            return self._xml(_fixture("oai-error-id-does-not-exist.xml"))
        envelope = _fixture("oai-get-record-oai_dc-public.xml")
        envelope = envelope.replace(
            RECORD.search(envelope).group(0),  # type: ignore[union-attr]
            self.records[identifier],
        )
        return self._xml(envelope)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, query = request.url.path, dict(request.url.params)
        if path.endswith(";ead") and query.get("sf_format") == "xml":
            return self._xml(self.ead)
        if path != "/;oai":
            return httpx.Response(404, text="Not Found")
        verb = query.get("verb")
        if verb == "Identify":
            return self._xml(_fixture("oai-identify.xml"))
        if verb == "ListMetadataFormats":
            return self._xml(_fixture("oai-list-metadata-formats.xml"))
        if verb == "ListSets":
            return self._xml(_fixture("oai-list-sets.xml"))
        if verb == "GetRecord":
            return self._get_record(query.get("identifier", ""))
        if verb == "ListRecords":
            if query.get("resumptionToken"):
                return self._xml(_last_page(_fixture(self.PAGES[1])))
            if query.get("set") == SET_B:
                return self._xml(_last_page(_fixture("oai-list-records-oai_dc-col-b-page1.xml")))
            first = _fixture(self.PAGES[0])
            return self._xml(first if self.pages > 1 else _last_page(first))
        return httpx.Response(404, text="Not Found")

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))

    def asked(self, verb: str) -> list[dict[str, str]]:
        return [dict(r.url.params) for r in self.requests if r.url.params.get("verb") == verb]


def _detect(source: Atom, url: str = BASE, **budget: Any) -> detection.DetectionResult:
    with source.client() as client:
        probe = detection.ProbeBudget(**budget) if budget else None
        return detection.detect(url, budget=probe, client=client)


def _atom(result: detection.DetectionResult) -> detection.Candidate | None:
    return next((c for c in result.candidates if c.product == "atom"), None)


def _resp(name: str) -> Response:
    return Response(200, {}, (FIXTURES / name).read_bytes())


# ---------------------------------------------------------------------------
# Detection (I-43)
# ---------------------------------------------------------------------------


def test_identify_and_the_ead_export_confirm_atom_with_its_version() -> None:
    for url in (BASE, OAI_URL):
        source = Atom()
        result = _detect(source, url)
        found = _atom(result)
        assert found is not None
        assert (found.detection_class, found.version) == ("confirmed", "2.10.2")
        assert {e.signature for e in found.evidence} == {"atom_oai_identify", "atom_ead_version"}
        assert result.best is not None and result.best.product == "atom"
        # The export is asked once, at the probed installation, for a slug
        # the first page names; never at the address a record names.
        ead = [r for r in source.requests if r.url.path.endswith(";ead")]
        assert len(ead) == 1 and ead[0].url.host == "atom.example.org"


def test_the_export_located_is_a_description_that_is_not_a_root() -> None:
    page = _resp("oai-list-records-oai_dc-col-a-page1.xml")
    path = locate_atom_description(page)
    assert path is not None
    slug = path.removeprefix("/").removesuffix(";ead?sf_format=xml")
    by_slug = {d["slug"]: k for k, d in MANIFEST["descriptions"].items()}
    chosen = by_slug[slug]
    # The last record of the page; neither a fonds nor the series that
    # opens the page (its export would hold their whole subtree).
    assert chosen.startswith("silene-v1-0"), chosen
    last = HEADER_ID.findall(_fixture("oai-list-records-oai_dc-col-a-page1.xml"))[-1]
    assert MANIFEST["descriptions"][chosen]["oai_local_identifier"] == int(last.rsplit("_", 1)[1])


def test_the_locator_reads_a_cut_page_and_refuses_odd_addresses() -> None:
    body = (FIXTURES / "oai-list-records-oai_dc-col-a-page1.xml").read_bytes()
    cut = body[: len(body) // 2]
    assert locate_atom_description(Response(200, {}, cut)) is not None
    roots_only = _fixture("oai-get-record-oai_dc-fonds.xml")
    assert locate_atom_description(Response(200, {}, roots_only.encode())) is None
    odd = body.replace(b"<dc:identifier>http://127.0.0.1:63001/", b"<dc:identifier>http://x/Odd%2F")
    assert locate_atom_description(Response(200, {}, odd)) is None
    assert locate_atom_description(Response(200, {}, b"<html>not oai</html>")) is None


def test_the_version_is_read_strictly_from_an_ead_document() -> None:
    ead = _fixture("ead-public.xml")
    finding = detect_atom_ead_version(Response(200, {}, ead.encode()))
    assert finding is not None and (finding.product, finding.version) == ("atom", "2.10.2")
    second = "<profiledesc><creation>Access to Memory (AtoM) 2.9.0 <date/></creation></profiledesc>"
    twice = ead.replace("</eadheader>", second + "</eadheader>")
    assert detect_atom_ead_version(Response(200, {}, twice.encode())) is None
    html = f"<html><body>{ead}</body></html>"
    assert detect_atom_ead_version(Response(200, {}, html.encode())) is None
    other = ead.replace("Access to Memory (AtoM) 2.10.2", "Something else 2.10.2")
    assert detect_atom_ead_version(Response(200, {}, other.encode())) is None


def test_identify_alone_is_probable_with_no_version() -> None:
    assert detect_atom_oai(_resp("oai-identify.xml")) is not None
    found = _atom(_detect(Atom(ead="<html>no export</html>")))
    assert found is not None
    assert (found.detection_class, found.version) == ("probable", None)


def test_the_ead_export_without_identify_is_not_atom() -> None:
    class NoOai(Atom):
        def handler(self, request: httpx.Request) -> httpx.Response:
            if request.url.params.get("verb") == "Identify":
                self.requests.append(request)
                return httpx.Response(404, text="Not Found")
            return super().handler(request)

    source = NoOai()
    assert _atom(_detect(source)) is None
    # AtoM's ListRecords and the export wait for its Identify: a server
    # that is not AtoM is asked one request on /;oai, no more.
    on_atom = [r for r in source.requests if r.url.path == "/;oai" or ";ead" in r.url.path]
    assert [r.url.params.get("verb") for r in on_atom] == ["Identify"]


def test_the_probes_come_in_three_waves_within_the_budget() -> None:
    source = Atom()
    result = _detect(source)
    asked = [
        r.url.params.get("verb") or r.url.path.rsplit(";", 1)[-1]
        for r in source.requests
        if r.url.path == "/;oai" or r.url.path.endswith(";ead")
    ]
    # Identify (with the other products' probes), then ListRecords, then the export.
    assert asked == ["Identify", "ListRecords", "ead"]
    assert result.requests_made == len(source.requests)


def test_the_located_probe_stays_within_the_budget() -> None:
    source = Atom()
    result = _detect(
        source, max_requests=1, concurrency=1, per_request_seconds=2.0, total_seconds=10.0
    )
    assert result.requests_made <= 1
    assert not any(r.url.path.endswith(";ead") for r in source.requests)
    found = _atom(result)
    assert found is None or found.version is None


def test_a_located_probe_must_prove_a_version() -> None:
    data = load_registry()["atom"].model_dump(mode="python")
    data["signatures"][1]["proves"] = "structure"
    with pytest.raises(ValueError):
        RegistryEntry.model_validate(data)
    assert set(LOCATORS) == {"atom_oai_description"}


# ---------------------------------------------------------------------------
# Levels (I-2, I-43)
# ---------------------------------------------------------------------------


def _certified() -> bool:
    entry = load_registry()["atom"]
    return entry.qualification.status == "certified" and (
        entry.qualification.tested_line("2.10.2", None) is not None
    )


def test_the_profile_is_a_only_once_certified_and_the_generic_is_b() -> None:
    with Atom().client() as client:
        profile = atom.assess(OAI_URL, client=client)
        generic = koha.assess("oaipmh", OAI_URL, client=client)
    assert profile.level == ("A" if _certified() else "C"), profile.reasons
    assert generic.level == "B", generic.reasons


@pytest.mark.parametrize("version", ["2.9.0", "2.11.0"])
def test_an_untested_version_is_c(version: str) -> None:
    ead = _fixture("ead-public.xml").replace("(AtoM) 2.10.2", f"(AtoM) {version}")
    with Atom(ead=ead).client() as client:
        assert atom.assess(OAI_URL, client=client).level == "C"


def test_without_the_version_proof_the_profile_is_c() -> None:
    with Atom(ead="<html>no export</html>").client() as client:
        assessed = atom.assess(OAI_URL, client=client)
    assert assessed.level == "C"


def test_atom_is_recognised_on_its_own_path_only() -> None:
    assert atom.oai_url(BASE) == OAI_URL
    assert atom.oai_url(OAI_URL) == OAI_URL
    assert atom.oai_url(f"{BASE}/") == OAI_URL
    source = Atom()
    with source.client() as client:
        assert atom.recognised(f"{BASE}/index.php", client=client) is None
    assert source.requests == []


# ---------------------------------------------------------------------------
# Synchronisation from the recorded pages (TST-07, TST-08, TST-16, I-44)
# ---------------------------------------------------------------------------


def _config() -> AppConfig:
    mapping = {k: v.model_dump() for k, v in load_mapping_profile("oai-dc-v1").items()}
    return published(
        {"backend": {"type": "mirror"}, "mapping": mapping},
        fields={"title": {"display": True}, "description": {"display": True}},
    )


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
    def __init__(self, state: SQLiteStore, mirror: MirrorStore, source: Atom) -> None:
        self.mirror = mirror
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

    def run(self, mode: str = "full", **params: Any) -> Job:
        job = self.executor.submit(
            "mirror_sync",
            "source-1",
            {"mode": mode, "url": OAI_URL, "connector": "atom", "set_spec": None, **params},
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def stored(self) -> dict[str, dict[str, Any]]:
        rows = self.mirror.reader().execute(
            "SELECT d.source_record_id, d.record_json FROM documents d "
            "JOIN active_generation a USING (gen_id)"
        )
        return {str(r[0]): json.loads(r[1]) for r in rows}


def _page2_ids() -> list[str]:
    return HEADER_ID.findall(_fixture(Atom.PAGES[1]))


def test_a_full_synchronisation_stores_what_atom_serves(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    source = Atom()
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, source).stored()
    assert len(stored) == 100
    public = MANIFEST["files"]["oai-get-record-oai_dc-public.xml"]
    first = stored[public["request"]["identifier"]]
    assert first["title"]
    assert not any("parent" in r for r in stored.values())  # no hierarchy in its DC
    # Dublin Core only, every set; nothing absent, nothing asked again.
    listed = source.asked("ListRecords")
    assert all(p.get("metadataPrefix") in {None, "oai_dc"} for p in listed)
    assert not any("set" in p for p in listed)
    assert source.asked("GetRecord") == []
    assert source.asked("ListIdentifiers") == []


def test_a_description_atom_still_serves_is_kept(state: SQLiteStore, mirror: MirrorStore) -> None:
    assert Harness(state, mirror, Atom()).run().state == "activated"
    # A page shifted while it was read: the second page is not listed,
    # but AtoM still serves each of its descriptions.
    source = Atom(pages=1)
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    assert len(Harness(state, mirror, source).stored()) == 100
    asked = sorted(p["identifier"] for p in source.asked("GetRecord"))
    assert asked == sorted(_page2_ids())


def test_a_description_asked_again_keeps_its_set() -> None:
    identifier = _page2_ids()[0]
    with Atom().client() as client:
        [[(rid, doc)]] = list(
            atom.still_served(client, OAI_URL, [identifier], sleep=lambda _s: None)
        )
    assert rid == identifier and doc[SETS_FIELD] == [SET_A]


def test_a_description_atom_no_longer_serves_is_withdrawn_at_the_full_run(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    assert Harness(state, mirror, Atom()).run().state == "activated"
    gone = _page2_ids()[:3]
    # Put back in draft (or deleted): absent from the lists, and GetRecord
    # answers idDoesNotExist. An incremental run withdraws nothing.
    source = Atom(pages=1)
    source.served -= set(gone)
    job = Harness(state, mirror, source).run("incremental")
    assert job.state == "activated", job.errors
    assert set(gone) <= set(Harness(state, mirror, source).stored())
    assert source.asked("GetRecord") == []
    job = Harness(state, mirror, source).run("full")
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, source).stored()
    assert len(stored) == 97 and not set(gone) & set(stored)
    assert {p["identifier"] for p in source.asked("GetRecord")} == set(_page2_ids())


@pytest.mark.parametrize("code", ["badArgument", "cannotDisseminateFormat", "badVerb"])
def test_any_other_answer_withdraws_nothing(
    state: SQLiteStore, mirror: MirrorStore, code: str
) -> None:
    assert Harness(state, mirror, Atom()).run().state == "activated"
    before = Harness(state, mirror, Atom()).stored()
    job = Harness(state, mirror, Atom(pages=1, get_error=code)).run()
    assert job.state == "failed"
    assert "nothing was withdrawn" in json.dumps(job.errors), job.errors
    assert Harness(state, mirror, Atom()).stored() == before


def test_another_description_or_no_record_withdraws_nothing() -> None:
    class Wrong(Atom):
        def _get_record(self, identifier: str) -> httpx.Response:
            other = next(i for i in self.records if i != identifier)
            return super()._get_record(other)

    with Wrong().client() as client, pytest.raises(AppError) as wrong:
        list(atom.still_served(client, OAI_URL, [_page2_ids()[0]], sleep=lambda _s: None))
    assert wrong.value.code == "backend_unavailable"

    class Empty(Atom):
        def _get_record(self, identifier: str) -> httpx.Response:
            body = _fixture("oai-get-record-oai_dc-public.xml")
            return self._xml(RECORD.sub("", body))

    with Empty().client() as client, pytest.raises(AppError) as empty:
        list(atom.still_served(client, OAI_URL, [_page2_ids()[0]], sleep=lambda _s: None))
    assert empty.value.code == "backend_unavailable"


class _Clock:
    """A monotonic clock that moves ``step`` seconds at each reading."""

    def __init__(self, step: float) -> None:
        self.now = 0.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


def test_the_absence_check_is_bounded_in_count() -> None:
    # Review of L5 (finding 2): one GetRecord per absent description, no cap.
    source = Atom()
    with source.client() as client, pytest.raises(AppError) as many:
        list(
            atom.still_served(
                client, OAI_URL, _page2_ids()[:3], max_checked=2, sleep=lambda _s: None
            )
        )
    assert many.value.code == "source_changed"
    assert many.value.status_code == 409
    assert "nothing was withdrawn" in many.value.message
    assert source.asked("GetRecord") == []  # refused before any request


def test_the_absence_check_is_bounded_in_time() -> None:
    source = Atom()
    with source.client() as client, pytest.raises(AppError) as slow:
        list(
            atom.still_served(
                client,
                OAI_URL,
                _page2_ids(),
                max_seconds=10.0,
                sleep=lambda _s: None,
                clock=_Clock(step=3.0),
            )
        )
    assert slow.value.code == "backend_unavailable"
    assert "time limit" in slow.value.message and "nothing was withdrawn" in slow.value.message
    assert 0 < len(source.asked("GetRecord")) < len(_page2_ids())


def test_the_absence_check_does_not_wait_past_its_deadline() -> None:
    # The deadline reaches each request: a Retry-After that would end past
    # it is not waited.
    class Busy(Atom):
        def _get_record(self, identifier: str) -> httpx.Response:
            return httpx.Response(503, headers={"retry-after": "120"})

    waited: list[float] = []
    with Busy().client() as client, pytest.raises(AppError) as busy:
        list(
            atom.still_served(
                client, OAI_URL, _page2_ids()[:1], max_seconds=60.0, sleep=waited.append
            )
        )
    assert busy.value.code == "backend_unavailable"
    assert waited == []


def test_a_description_moved_to_another_set_is_not_kept() -> None:
    # Review of L5 (finding 3): AtoM's sets are its collection roots; a
    # description GetRecord puts under another root is outside the set read.
    identifier = _page2_ids()[0]
    with Atom().client() as client:
        assert (
            list(
                atom.still_served(
                    client, OAI_URL, [identifier], set_spec=SET_B, sleep=lambda _s: None
                )
            )
            == []
        )
        [[(rid, _doc)]] = list(
            atom.still_served(client, OAI_URL, [identifier], set_spec=SET_A, sleep=lambda _s: None)
        )
    assert rid == identifier


def test_a_full_run_on_a_set_withdraws_a_description_moved_out_of_it(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    assert Harness(state, mirror, Atom()).run(set_spec=SET_B).state == "activated"
    first = Harness(state, mirror, Atom()).stored()
    assert len(first) == 50
    moved = sorted(first)[0]
    listed = Atom().records[moved]

    class Moved(Atom):
        """``moved`` now hangs under the other root: SET_B no longer lists it."""

        def handler(self, request: httpx.Request) -> httpx.Response:
            response = super().handler(request)
            params = request.url.params
            if params.get("verb") == "ListRecords" and params.get("set") == SET_B:
                assert listed in response.text
                return self._xml(response.text.replace(listed, ""))
            return response

    source = Moved()
    source.records[moved] = listed.replace(
        f"<setSpec>{SET_B}</setSpec>", f"<setSpec>{SET_A}</setSpec>"
    )
    assert source.records[moved] != listed
    job = Harness(state, mirror, source).run(set_spec=SET_B)
    assert job.state == "activated", job.errors
    assert [p["identifier"] for p in source.asked("GetRecord")] == [moved]
    stored = Harness(state, mirror, source).stored()
    assert moved not in stored and len(stored) == 49


def test_the_withheld_cases_are_absent_by_direct_get_record() -> None:
    for case in ("draft", "non-communicable", "in-private-fonds", "private-fonds"):
        name = f"oai-get-record-oai_dc-{case}.xml"
        assert MANIFEST["files"][name]["records"] == [], case
        assert 'code="idDoesNotExist"' in _fixture(name), case
    assert "SILENECANARY" not in "".join(
        p.read_text(encoding="utf-8") for p in FIXTURES.iterdir() if p.suffix == ".xml"
    )


def test_a_set_is_read_alone(state: SQLiteStore, mirror: MirrorStore) -> None:
    source = Atom()
    job = Harness(state, mirror, source).run(set_spec=SET_B)
    assert job.state == "activated", job.errors
    # The level check's first page has no set; the harvest, the one chosen.
    listed = source.asked("ListRecords")
    assert [p.get("set") for p in listed if "set" in p] == [SET_B]
    assert len([p for p in listed if "set" not in p]) == 1
    assert len(Harness(state, mirror, source).stored()) == 50


# ---------------------------------------------------------------------------
# Sample, API, mapping, assistant
# ---------------------------------------------------------------------------


def test_the_sample_reads_as_a_synchronisation() -> None:
    sample = sample_source("atom", {"url": OAI_URL}, 5, client_factory=Atom().client)
    assert len(sample.records) == 5


def test_dublin_core_only() -> None:
    assert normalize_metadata_prefix("atom", None) == "oai_dc"
    assert normalize_metadata_prefix("atom", "oai_dc") == "oai_dc"
    with pytest.raises(ValueError):
        normalize_metadata_prefix("atom", "oai_ead")
    assert mapping_profile("atom")[0] == "oai-dc-v1"


def test_the_api_declares_an_atom_source(client: TestClient, admin_headers: dict[str, str]) -> None:
    created = client.post(
        "/admin/v1/imports",
        json={"label": "AtoM", "kind": "atom", "url": "https://atom.example.org/"},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["url"] == "https://atom.example.org/;oai"
    from app.admin_api.imports import pull_params
    from app.dependencies import container

    src = container.store.get_import_source(body["id"])
    assert pull_params(src) == {
        "url": "https://atom.example.org/;oai",
        "connector": "atom",
        "set_spec": None,
        # Decision I-60 (lot L8-p): how a source is read carries its declared
        # perimeter.
        "address_scope": "auto",
    }
    wrong = client.post(
        "/admin/v1/imports",
        json={"label": "AtoM", "kind": "atom", "url": BASE, "metadata_prefix": "oai_ead"},
        headers=admin_headers,
    )
    assert wrong.status_code == 400
    secret = client.post(
        "/admin/v1/imports",
        json={"label": "AtoM", "kind": "atom", "url": "https://u:p@atom.example.org/"},
        headers=admin_headers,
    )
    assert secret.status_code in {400, 422}
    assert "u:p" not in secret.text


def test_the_imports_page_declares_an_atom_source(
    client: TestClient, admin_ui_session: str
) -> None:
    from app.dependencies import container

    page = client.get("/admin/ui/imports")
    assert 'value="atom"' in page.text
    ui = client.post(
        "/admin/ui/imports/add",
        data={
            "csrf_token": admin_ui_session,
            "label": "AtoM UI",
            "kind": "atom",
            "url": "https://atom.example.org/",
            "metadata_prefix": "oai_ead",
        },
    )
    assert ui.status_code == 200, ui.text
    [stored] = [s for s in container.store.list_import_sources() if s.label == "AtoM UI"]
    assert (stored.url, stored.metadata_prefix) == ("https://atom.example.org/;oai", "oai_dc")
    before = container.store.list_import_sources()
    secret = client.post(
        "/admin/ui/imports/add",
        data={
            "csrf_token": admin_ui_session,
            "label": "AtoM",
            "kind": "atom",
            "url": "https://u:p@atom.example.org/",
        },
    )
    assert secret.status_code == 400 and "u:p" not in secret.text
    assert container.store.list_import_sources() == before


def test_the_assistant_reads_atom_generically_at_its_oai_address() -> None:
    for detection_class in ("confirmed", "probable"):
        assert assistant_detect._route("atom", detection_class, None) == ("oai", None)
    found = assistant_detect.find_source(BASE, Atom().client)
    assert (found.route, found.product, found.address) == ("oai", "atom", OAI_URL)


# ---------------------------------------------------------------------------
# The harness
# ---------------------------------------------------------------------------


def _oai_repository() -> Any:
    import importlib.util
    import sys

    path = ROOT / "scripts" / "qualification" / "atom" / "oai_repository.py"
    spec = importlib.util.spec_from_file_location("silene_qual_atom_oai_repository_l5f", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_descriptor_follows_each_change() -> None:
    tool = _oai_repository()
    descriptor = {
        "identifiers": {"a": "A:1", "b": "A:2", "c": "A:3"},
        "public": ["a", "b", "c"],
        "hidden": [],
        "deleted": [],
        "identifiers_only": ["b"],
        "mutable": ["a", "b", "c"],
        "titles": {"a": "Titre A", "b": "Titre B", "c": "Titre C"},
    }
    hidden = tool.apply(descriptor, "hide", ["a"])
    assert (hidden["public"], hidden["hidden"]) == (["b", "c"], ["a"])
    shown = tool.apply(hidden, "show", ["a"])
    assert sorted(shown["public"]) == ["a", "b", "c"] and shown["hidden"] == []
    deleted = tool.apply(shown, "delete", ["b"])
    assert deleted["deleted"] == ["b"] and "b" not in deleted["public"]
    # AtoM keeps no deleted record: the identifier leaves ListIdentifiers too.
    assert deleted["identifiers_only"] == []
    assert deleted["mutable"] == ["c"]  # changed once: never offered again
    modified = tool.apply(deleted, "modify", ["c"])
    assert modified["titles"]["c"] == "Titre C (révisé)"
    assert descriptor["public"] == ["a", "b", "c"]  # the input is left alone
    with pytest.raises(ValueError):
        tool.apply(descriptor, "erase", ["a"])


def test_silene_never_writes_to_atom(state: SQLiteStore, mirror: MirrorStore) -> None:
    # Only the harness changes AtoM (atom.sh, its container scripts); the
    # application's AtoM code asks for nothing but OAI-PMH reads and one
    # EAD export.
    for path in (
        ROOT / "app" / "sync" / "atom.py",
        ROOT / "app" / "sync" / "recheck.py",
        ROOT / "app" / "connectors" / "detection.py",
    ):
        text = path.read_text(encoding="utf-8")
        assert ".post(" not in text and ".put(" not in text and ".delete(" not in text
    # Review of L5 (finding 10): what goes over the wire, not only the text.
    # Detection, the level check, a full run with its absence check and the
    # sample: every request is a GET.
    source = Atom()
    _detect(source)
    harness = Harness(state, mirror, source)
    assert harness.run().state == "activated"
    gone = Atom(pages=1)
    gone.served -= set(_page2_ids()[:2])
    assert Harness(state, mirror, gone).run().state == "activated"
    assert gone.asked("GetRecord")
    sample_source("atom", {"url": OAI_URL}, 5, client_factory=source.client)
    sent = source.requests + gone.requests
    assert sent and {r.method for r in sent} == {"GET"}


def test_the_atom_job_runs_the_preflight_the_profile_then_the_generic_suite() -> None:
    import yaml

    workflow = ROOT / ".github" / "workflows" / "qualification.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["atom"]
    assert job["name"] == "AtoM 2.10.2"
    assert job["timeout-minutes"] == 60
    names = [step.get("name", "") for step in job["steps"]]
    runs = {step.get("name", ""): str(step.get("run", "")) for step in job["steps"]}
    order = [
        "Preflight (every canary in AtoM's database)",
        "Record fixtures (dataset records only)",
        "AtoM profile (tests/qualification/atom)",
        "Generic OAI-PMH suite (tests/qualification/oai_generic)",
    ]
    assert [n for n in names if n in order] == order
    assert "test_preflight_atom.py" in runs[order[0]]
    assert "test_qualification_atom.py" not in runs[order[0]]
    assert "tests/qualification/atom" in runs[order[2]]
    steps = {s.get("name"): s for s in job["steps"]}
    assert steps[order[2]]["env"]["SILENE_QUAL_DESTRUCTIVE"] == "1"
    assert steps[order[3]]["env"]["SILENE_QUAL_DESTRUCTIVE"] == "1"
