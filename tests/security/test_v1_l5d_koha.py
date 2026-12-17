"""Lot L5-d: the Koha profile over OAI-PMH, offline (decisions I-41 to I-46).

Koha itself is qualified by ``tests/qualification/koha`` against the live
instances of ``qualification.yml``; here, on the answers recorded from
them (``tests/fixtures/koha-25.11.11``):

* detection: ``confirmed`` needs Koha's ``Identify`` on its own path and
  its OPAC's asset suffix at the same origin, read strictly (I-43);
  versions other than 25.11.11 are the recorded OPAC page with its
  suffix rewritten, nothing else changed;
* levels: a refused version (``0 ≤ v < 25.11.05``, ``25.12 ≤ v < 26.05``)
  or an unreadable one is D, with no fallback and no acknowledgement,
  whatever the connector chosen (I-42); a later version is C with the
  generic fallback at B;
* the registry: ``unsafe_ranges``, its validator, the generated matrix;
* records: MARCXML chosen by namespace, items and local fields dropped,
  the flavour proposed and checked (I-46); a synchronisation from the
  recorded pages; the mapping profiles;
* the API, the imports page and the assistant's route.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_ui.assistant import detect as assistant_detect
from app.config.models import AppConfig
from app.connectors import detection
from app.connectors.detection import koha_asset_version
from app.connectors.levels import LiveChecks, SourceIdentity, support_level
from app.connectors.registry import RegistryEntry, load_mapping_profile, load_registry
from app.errors import AppError
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mapping.sample import sample_source
from app.mapping.service import mapping_profile
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.sync import koha
from app.sync.harvest import parse_page
from app.sync.task import MirrorSyncTask
from tests._publication import published

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "koha-25.11.11"
BASE = "http://koha.example.org"
OAI_URL = f"{BASE}/cgi-bin/koha/oai.pl"
SUFFIX = "_25.1111000."
MARC = "{http://www.loc.gov/MARC21/slim}"
OAI = "{http://www.openarchives.org/OAI/2.0/}"


def _fixture(flavour: str, name: str) -> str:
    return (FIXTURES / flavour / name).read_text(encoding="utf-8")


def _opac(flavour: str = "marc21", suffix: str | None = None) -> str:
    html = _fixture(flavour, "opac-main.html")
    assert html.count(SUFFIX) >= 2
    return html if suffix is None else html.replace(SUFFIX, f"_{suffix}.")


class _Crash(BaseException):
    """The process stops (not an error the job sees)."""


PAGES = (
    "oai-list-records-marc21-silene-v1-col-a-page1.xml",
    "oai-list-records-marc21-silene-v1-col-a-page2.xml",
)
SET_A = "silene-v1-col-a"
SET_B = "silene-v1-col-b"
RECORD = re.compile(r"<record><header>.*?</metadata></record>", re.S)
HEADER_ID = re.compile(r"<header><identifier>([^<]+)</identifier>")
TOKEN = re.compile(r"<resumptionToken[^>]*>[^<]*</resumptionToken>")


class Koha:
    """A Koha answering with the recorded pages (an ``httpx.MockTransport``)."""

    def __init__(
        self,
        flavour: str = "marc21",
        *,
        opac: str | None = None,
        identify: bool = True,
        formats: str | None = None,
    ) -> None:
        self.flavour = flavour
        self.opac = _opac(flavour) if opac is None else opac
        self.identify = identify
        self.formats = formats
        self.oai_path = "/cgi-bin/koha/oai.pl"
        self.requests: list[httpx.Request] = []
        self.fail_on_token = False
        # The listed pages (2: both; 1: the first, its token removed) and
        # what GetRecord serves: every record of both pages.
        self.pages = 2
        self.get_error: str | None = None
        self.records: dict[str, str] = {}
        for name in PAGES:
            for block in RECORD.findall(_fixture(flavour, name)):
                found = HEADER_ID.search(block)
                assert found is not None
                self.records[found.group(1)] = block
        self.served = set(self.records)

    def _get_record(self, identifier: str) -> httpx.Response:
        if self.get_error or identifier not in self.served:
            error = _fixture(self.flavour, "oai-error-id-does-not-exist.xml")
            if self.get_error:
                error = error.replace("code='idDoesNotExist'", f"code='{self.get_error}'")
            return httpx.Response(200, text=error, headers={"content-type": "text/xml"})
        envelope = _fixture(self.flavour, "oai-get-record-marcxml-public.xml")
        listed = RECORD.search(envelope)
        assert listed is not None
        body = envelope.replace(listed.group(0), self.records[identifier])
        return httpx.Response(200, text=body, headers={"content-type": "text/xml"})

    def _page(self, name: str) -> httpx.Response:
        return httpx.Response(
            200, text=_fixture(self.flavour, name), headers={"content-type": "text/xml"}
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, query = request.url.path, dict(request.url.params)
        if path == "/cgi-bin/koha/opac-main.pl" and self.opac:
            return httpx.Response(200, text=self.opac, headers={"content-type": "text/html"})
        if path != self.oai_path or not self.identify:
            return httpx.Response(404, text="Not Found")
        verb = query.get("verb")
        if verb == "Identify":
            return self._page("oai-identify.xml")
        if verb == "ListMetadataFormats":
            if self.formats is not None:
                return httpx.Response(200, text=self.formats)
            return self._page("oai-list-metadata-formats.xml")
        if verb == "ListSets":
            return self._page("oai-list-sets.xml")
        if verb == "GetRecord":
            return self._get_record(query.get("identifier", ""))
        if verb == "ListRecords":
            token = query.get("resumptionToken", "")
            if token.startswith("marc21/100/"):
                return self._page("oai-list-records-marc21-silene-v1-retraits.xml")
            if token:
                if self.fail_on_token:
                    raise _Crash  # the process stops here

                return self._page("oai-list-records-marc21-silene-v1-col-a-page2.xml")
            if self.pages == 1:
                first = TOKEN.sub("", _fixture(self.flavour, PAGES[0]))
                return httpx.Response(200, text=first, headers={"content-type": "text/xml"})
            return self._page("oai-list-records-marc21-silene-v1-col-a-page1.xml")
        return httpx.Response(404, text="Not Found")

    def asked(self, verb: str) -> list[dict[str, str]]:
        return [dict(r.url.params) for r in self.requests if r.url.params.get("verb") == verb]

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _detect(source: Koha, url: str = BASE) -> detection.DetectionResult:
    with source.client() as client:
        return detection.detect(url, client=client)


def _koha(result: detection.DetectionResult) -> detection.Candidate | None:
    return next((c for c in result.candidates if c.product == "koha"), None)


# ---------------------------------------------------------------------------
# Detection (I-43)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flavour", ["marc21", "unimarc"])
def test_identify_and_the_asset_suffix_confirm_koha_with_its_version(flavour: str) -> None:
    for url in (BASE, OAI_URL):
        result = _detect(Koha(flavour), url)
        found = _koha(result)
        assert found is not None
        assert (found.detection_class, found.version) == ("confirmed", "25.11.11")
        assert result.best is not None and result.best.product == "koha"


def test_koha_is_probed_on_its_own_paths_only() -> None:
    source = Koha()
    _detect(source, OAI_URL)
    paths = [r.url.path for r in source.requests]
    # Koha's probes go to the installation, not under the address typed
    # (Koha answers 200 on ``oai.pl/<anything>``, PATH_INFO).
    assert "/cgi-bin/koha/opac-main.pl" in paths
    identify = [r for r in source.requests if r.url.params.get("verb") == "Identify"]
    # Since lot L5-g one Identify also goes to AtoM's own path, ``/;oai`` at
    # the installation (the AtoM profile's probe, not Koha's): Koha's own
    # stay on oai.pl, and nothing goes under the address typed.
    koha_identify = [r for r in identify if r.url.path != "/;oai"]
    assert [r.url.path for r in identify if r not in koha_identify] == ["/;oai"]
    assert koha_identify and all(r.url.path == "/cgi-bin/koha/oai.pl" for r in koha_identify)
    assert not any("/cgi-bin/koha/oai.pl/cgi-bin/" in p for p in paths)


def test_the_suffix_is_decoded_strictly() -> None:
    assert koha_asset_version(_opac()) == ("25.11.11", None)
    assert koha_asset_version(_opac(suffix="25.1104000")) == ("25.11.04", None)
    assert koha_asset_version(_opac(suffix="26.1100000")) == ("26.11.00", None)
    assert koha_asset_version("<p>no asset</p>") == (None, None)
    # Not the MM.mmppbbb shape: not a version.
    for bad in ("25.111", "25.11.11", "v25.1111000", "25.1111000x"):
        assert koha_asset_version(_opac(suffix=bad))[0] is None, bad
    single = '<link href="/opac-tmpl/a_25.1111000.css">'
    assert koha_asset_version(single) == (None, "a single OPAC asset carries a version suffix")
    mixed = _opac().replace(SUFFIX, "_25.1104000.", 1)
    assert koha_asset_version(mixed) == (
        None,
        "the OPAC's assets carry different version suffixes",
    )


def test_identify_without_an_opac_is_probable_with_no_version() -> None:
    found = _koha(_detect(Koha(opac="")))
    assert found is not None
    assert (found.detection_class, found.version) == ("probable", None)


def test_mismatched_suffixes_are_probable_with_no_version() -> None:
    mixed = _opac().replace(SUFFIX, "_25.1104000.", 1)
    result = _detect(Koha(opac=mixed))
    found = _koha(result)
    assert found is not None
    assert (found.detection_class, found.version) == ("probable", None)
    assert any("different version suffixes" in e.note for e in found.evidence if e.note)


def test_a_suffix_without_identify_is_not_koha() -> None:
    # A page that copies Koha's asset names, with no Koha OAI-PMH server.
    assert _koha(_detect(Koha(identify=False))) is None
    assert _koha(_detect(Koha(identify=False, opac=_opac(suffix="25.1104000")))) is None


def test_the_generator_meta_proves_nothing() -> None:
    html = '<html><head><meta name="generator" content="Koha 25.11.11"></head></html>'
    assert koha_asset_version(html) == (None, None)
    found = _koha(_detect(Koha(opac=html)))
    assert found is not None and found.version is None


# ---------------------------------------------------------------------------
# Levels (I-2, I-42)
# ---------------------------------------------------------------------------


def _assess(connector: str, source: Koha, url: str = OAI_URL) -> Any:
    with source.client() as client:
        return koha.assess(connector, url, client=client, variant="marc21")


@pytest.mark.parametrize("suffix", ["25.1104000", "25.0506000", "24.1100000", "25.1200000"])
def test_a_refused_version_is_d_with_no_fallback_whatever_the_connector(suffix: str) -> None:
    for connector in ("koha", "oaipmh"):
        result = _assess(connector, Koha(opac=_opac(suffix=suffix)))
        assert result.level == "D", (connector, result)
        assert result.fallback is None
        assert "bug 37713" in " ".join(result.reasons) or "37713" in " ".join(result.reasons)
        with pytest.raises(AppError) as refused:
            koha.refuse_unreadable(result)
        assert refused.value.code == "support_level_refused"
        assert refused.value.status_code == 409


@pytest.mark.parametrize("opac", ["", "mixed"])
def test_an_unreadable_version_is_d(opac: str) -> None:
    html = _opac().replace(SUFFIX, "_25.1104000.", 1) if opac == "mixed" else ""
    for connector in ("koha", "oaipmh"):
        result = _assess(connector, Koha(opac=html))
        assert result.level == "D", connector
        assert result.fallback is None
        assert "cannot be read" in result.reasons[0]


def test_the_koha_connector_where_koha_is_not_recognised_is_d() -> None:
    elsewhere = Koha()
    elsewhere.oai_path = "/elsewhere/oai"  # a rewritten path: Koha is not recognised
    result = _assess("koha", elsewhere, url=f"{BASE}/elsewhere/oai")
    assert result.level == "D"
    assert not any("opac-main" in r.url.path for r in elsewhere.requests)


def test_a_later_version_is_c_with_the_generic_fallback_at_b() -> None:
    later = Koha(opac=_opac(suffix="26.1100000"))
    profile = _assess("koha", later)
    assert profile.level == "C"
    assert profile.fallback == "oai-pmh"
    generic = _assess("oaipmh", later)
    assert generic.level == "B", generic.reasons
    koha.refuse_unreadable(profile)  # C is a publication matter, not a refusal


def test_the_installed_version_is_not_refused() -> None:
    assert _assess("koha", Koha()).level in {"A", "C"}  # C until certified
    assert _assess("oaipmh", Koha()).level == "B"


def test_a_generic_source_elsewhere_costs_no_probe() -> None:
    source = Koha()
    with source.client() as client:
        koha.check_generic_source("http://other.example.org/oai", client=client)
    assert source.requests == []


def _certified(entry: RegistryEntry) -> RegistryEntry:
    data = entry.model_dump(mode="python")
    data["qualification"]["status"] = "certified"
    data["qualification"]["tested_versions"] = [
        {
            "line": "25.11",
            "exact": "25.11.11",
            "variant": "marc21",
            "qualified_on": "2026-12-15",
            "ci": "synthetic ci",
            "dataset": "synthetic dataset",
        }
    ]
    return RegistryEntry.model_validate(data)


def test_a_is_per_flavour_tested() -> None:
    entry = _certified(load_registry()["koha"])
    caps = LiveChecks(koha.capabilities({"deleted_record": "persistent"}))
    a = support_level(
        SourceIdentity("koha", "confirmed", "25.11.11", variant="marc21"), entry, caps, "passed"
    )
    assert a.level == "A"
    b = support_level(
        SourceIdentity("koha", "confirmed", "25.11.11", variant="unimarc"), entry, caps, "passed"
    )
    assert b.level == "B"


# ---------------------------------------------------------------------------
# Registry and matrix
# ---------------------------------------------------------------------------


def test_the_registry_entry_refuses_the_leaking_versions() -> None:
    entry = load_registry()["koha"]
    assert [(r.minimum, r.maximum_exclusive) for r in entry.unsafe_ranges] == [
        ("0", "25.11.05"),
        ("25.12", "26.05"),
    ]
    for version in ("23.11.1", "25.05.6", "25.11.04", "25.12.00", "26.04.9"):
        assert entry.unsafe_range(version) is not None, version
    for version in ("25.11.05", "25.11.11", "26.05.00", "26.11.00"):
        assert entry.unsafe_range(version) is None, version
    [supported] = entry.qualification.supported_ranges
    assert (supported.minimum, supported.maximum_exclusive) == ("25.11.05", "25.12")
    assert [i.protocol for i in entry.interfaces] == ["oai_pmh"]  # never SRU (I-41)
    assert entry.interfaces[0].credentials == "anonymous_only"
    assert entry.visibility.strategy == "harvest_scope"
    assert "full reconciliation" in entry.visibility.notes  # I-44: the delay is named
    assert "24 hours" in entry.visibility.notes
    assert entry.variant_mapping_profiles == {
        "marc21": "koha-marc21-v1",
        "unimarc": "koha-unimarc-v1",
    }


def _with(**changes: Any) -> dict[str, Any]:
    data = load_registry()["koha"].model_dump(mode="python")
    data.update(changes)
    return data


def test_an_unsafe_range_may_not_overlap_a_supported_one() -> None:
    data = _with()
    data["unsafe_ranges"] = [
        {**data["unsafe_ranges"][0], "maximum_exclusive": "25.11.06"},
    ]
    with pytest.raises(ValueError, match="overlap"):
        RegistryEntry.model_validate(data)


def test_a_tested_version_may_not_be_refused() -> None:
    data = _certified(load_registry()["koha"]).model_dump(mode="python")
    data["qualification"]["supported_ranges"] = [
        {**data["qualification"]["supported_ranges"][0], "minimum": "25.11.12"}
    ]
    data["qualification"]["tested_versions"][0]["exact"] = "25.11.04"
    with pytest.raises(ValueError):
        RegistryEntry.model_validate(data)


def test_a_version_signature_needs_the_evidence_it_completes() -> None:
    with pytest.raises(ValueError):
        RegistryEntry.model_validate(_with(evidence_required=()))
    with pytest.raises(ValueError):
        RegistryEntry.model_validate(_with(evidence_required=("koha_oai_identify", "nope")))


def test_the_matrix_names_the_refused_versions() -> None:
    matrix = (ROOT / "docs" / "compatibility.md").read_text(encoding="utf-8")
    assert "Refused versions" in matrix
    koha_row = next(line for line in matrix.splitlines() if line.startswith("| Koha"))
    assert "v < 25.11.05" in koha_row
    assert "25.12 ≤ v < 26.05" in koha_row
    assert "unknown version" in koha_row


# ---------------------------------------------------------------------------
# Records (I-46)
# ---------------------------------------------------------------------------


def _first_page(flavour: str) -> list[tuple[str, dict[str, Any]]]:
    root = ET.fromstring(
        _fixture(flavour, "oai-list-records-marc21-silene-v1-col-a-page1.xml").encode()
    )
    return parse_page(root, koha.record_parser()).upserts


@pytest.mark.parametrize("flavour", ["marc21", "unimarc"])
def test_items_and_local_fields_never_reach_a_document(flavour: str) -> None:
    raw = _fixture(flavour, "oai-list-records-marc21-silene-v1-col-a-page1.xml")
    assert "SLN-0001-1" in raw  # the items are in what Koha served
    records = _first_page(flavour)
    assert records
    for rid, doc in records:
        assert rid.startswith("KOHA-OAI-TEST:")
        assert doc["id"] == rid.rsplit(":", 1)[1]  # the biblionumber
        for key in doc:
            if key.startswith("marc_"):
                assert not key[5].startswith("9"), key
                assert not key.startswith("marc_00"), key
                assert key[8:] != "9", key
    text = json.dumps(records)
    assert "SLN-0001-1" not in text and "SLNDOC" not in text
    assert koha.propose_flavour([d for _r, d in records]) == flavour


def test_items_are_read_only_on_widening() -> None:
    root = ET.fromstring(
        _fixture("marc21", "oai-list-records-marc21-silene-v1-col-a-page1.xml").encode()
    )
    [first, *_] = parse_page(root, koha.record_parser(include_items=True)).upserts
    assert "marc_952p" in first[1]
    assert not any(k.startswith(("marc_942", "marc_977", "marc_999")) for k in first[1])


def test_a_record_of_the_other_flavour_stops_the_run() -> None:
    docs = [d for _r, d in _first_page("unimarc")]
    koha.check_flavour("unimarc", docs)
    with pytest.raises(AppError) as mismatch:
        koha.check_flavour("marc21", docs)
    assert mismatch.value.code == "marc_flavour_mismatch"
    assert koha.propose_flavour([{"@marc_flavour": "marc21"}, {"@marc_flavour": "unimarc"}]) is None


def test_the_format_is_chosen_by_namespace() -> None:
    with Koha().client() as client:
        formats = koha.marc_formats(client, OAI_URL)
    assert [f.prefix for f in formats] == ["marcxml", "marc21"]
    renamed = _fixture("marc21", "oai-list-metadata-formats.xml").replace(
        "<metadataPrefix>marcxml</metadataPrefix>", "<metadataPrefix>biblio</metadataPrefix>"
    )
    assert "biblio" in renamed
    with Koha(formats=renamed).client() as client:
        assert koha.marc_formats(client, OAI_URL)[0].prefix == "biblio"
        chosen = koha.choose_prefix(client, OAI_URL)
    assert chosen.prefix == "biblio"
    only_dc = re.sub(
        r"<metadataFormat><metadataPrefix>marc.*?</metadataFormat>",
        "",
        _fixture("marc21", "oai-list-metadata-formats.xml"),
        flags=re.S,
    )
    with Koha(formats=only_dc).client() as client, pytest.raises(AppError) as none:
        koha.choose_prefix(client, OAI_URL)
    assert none.value.code == "koha_format_unavailable"


def test_the_item_free_format_is_sampled_first_whatever_koha_s_order() -> None:
    """Koha lists its formats in an order that changes between requests.

    Run 49810549559 (UNIMARC) sampled ``marc21``, the format with items,
    first: a slow page that also carries what Silene drops. ``marcxml``,
    Koha's item-free format, is tried first whatever the order, and a
    widening (with items) tries it last.
    """
    original = _fixture("marc21", "oai-list-metadata-formats.xml")
    marcxml = re.search(
        r"<metadataFormat><metadataPrefix>marcxml</metadataPrefix>.*?</metadataFormat>",
        original,
        re.S,
    )
    assert marcxml is not None
    swapped = original.replace(marcxml.group(0), "").replace(
        "</ListMetadataFormats>", marcxml.group(0) + "</ListMetadataFormats>"
    )
    fake = Koha(formats=swapped)
    with fake.client() as client:
        assert [f.prefix for f in koha.marc_formats(client, OAI_URL)] == ["marc21", "marcxml"]
        fake.requests.clear()
        chosen = koha.choose_prefix(client, OAI_URL)
    # This fake serves the same page, with items, for every format, so
    # both are sampled; what matters is the order.
    assert chosen.prefix == "marcxml"
    sampled = [
        dict(r.url.params).get("metadataPrefix")
        for r in fake.requests
        if dict(r.url.params).get("verb") == "ListRecords"
    ]
    assert sampled == ["marcxml", "marc21"]
    widening = Koha(formats=original)
    with widening.client() as client:
        widening.requests.clear()
        assert koha.choose_prefix(client, OAI_URL, include_items=True).prefix == "marc21"
    sampled = [
        dict(r.url.params).get("metadataPrefix")
        for r in widening.requests
        if dict(r.url.params).get("verb") == "ListRecords"
    ]
    assert sampled == ["marc21"]


def test_the_profiles_map_each_flavour() -> None:
    assert mapping_profile("koha", "marc21")[0] == "koha-marc21-v1"
    assert mapping_profile("koha", "unimarc")[0] == "koha-unimarc-v1"
    assert mapping_profile("koha")[0] == "koha-marc21-v1"
    marc21 = load_mapping_profile("koha-marc21-v1")
    unimarc = load_mapping_profile("koha-unimarc-v1")
    assert marc21["title"].source == "marc_245a"
    assert unimarc["title"].source == "marc_200a"
    for rules in (marc21, unimarc):
        sources = {r.source for r in rules.values()} | {
            s for r in rules.values() for s in r.sources
        }
        assert not any(s and s.startswith("marc_9") for s in sources)


# ---------------------------------------------------------------------------
# Synchronisation from the recorded pages
# ---------------------------------------------------------------------------


def _config() -> AppConfig:
    mapping = {k: v.model_dump() for k, v in load_mapping_profile("koha-marc21-v1").items()}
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
    def __init__(self, state: SQLiteStore, mirror: MirrorStore, source: Koha) -> None:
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
            {
                "mode": mode,
                "url": OAI_URL,
                "connector": "koha",
                "marc_flavor": "marc21",
                "include_items": False,
                **params,
            },
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def stored(self) -> dict[str, dict[str, Any]]:
        rows = self.mirror.reader().execute(
            "SELECT d.source_record_id, d.record_json FROM documents d "
            "JOIN active_generation a USING (gen_id)"
        )
        return {str(r[0]): json.loads(r[1]) for r in rows}


def test_a_synchronisation_stores_the_public_projection(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    job = Harness(state, mirror, Koha()).run()
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, Koha()).stored()
    assert len(stored) == 100
    first = stored["KOHA-OAI-TEST:439"]
    assert first["title"] == "Atlas nautique de Sorelande n° 1"
    assert first["id"] == "439"
    text = json.dumps(stored)
    assert "SLN-0001-1" not in text and "silene-v1-col-a" not in text


def test_a_refused_version_reads_no_record(state: SQLiteStore, mirror: MirrorStore) -> None:
    source = Koha(opac=_opac(suffix="25.1104000"))
    job = Harness(state, mirror, source).run()
    assert job.state == "failed"
    assert any("support_level_refused" in json.dumps(e) for e in job.errors), job.errors
    assert not any(r.url.params.get("verb") == "ListRecords" for r in source.requests)


def test_a_generic_source_on_a_refused_koha_reads_no_record(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    source = Koha(opac=_opac(suffix="25.1104000"))
    job = Harness(state, mirror, source).run(
        connector=None, parser="marcxml", metadata_prefix="marcxml", set_spec=None
    )
    assert job.state == "failed"
    assert any("support_level_refused" in json.dumps(e) for e in job.errors), job.errors
    assert not any(r.url.params.get("verb") == "ListRecords" for r in source.requests)


def test_an_unconfirmed_flavour_reads_nothing(state: SQLiteStore, mirror: MirrorStore) -> None:
    source = Koha()
    job = Harness(state, mirror, source).run(marc_flavor=None)
    assert job.state == "failed"
    assert source.requests == []


def test_the_wrong_flavour_writes_nothing(state: SQLiteStore, mirror: MirrorStore) -> None:
    job = Harness(state, mirror, Koha()).run(marc_flavor="unimarc")
    assert job.state == "failed"
    assert any("marc_flavour_mismatch" in json.dumps(e) for e in job.errors), job.errors
    assert Harness(state, mirror, Koha()).stored() == {}


def test_a_run_resumes_at_its_checkpoint_with_its_format(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    source = Koha()
    source.fail_on_token = True
    h = Harness(state, mirror, source)
    job = h.executor.submit(
        "mirror_sync",
        "source-1",
        {"mode": "full", "url": OAI_URL, "connector": "koha", "marc_flavor": "marc21"},
    )
    with pytest.raises(_Crash):
        h.executor.run_next()
    assert mirror.active_generation("source-1") is None  # half written: never visible
    source.fail_on_token = False
    source.requests.clear()
    restarted = Harness(state, mirror, source)
    assert restarted.executor.recovered == [job.id]
    restarted.executor.resume(job.id)
    assert restarted.executor.run_next()
    done = restarted.executor.repository.get(job.id)
    assert done.state == "activated", done.errors
    # Resumed at the checkpoint, in the format it started with: neither the
    # version nor the format is asked again, nor the first page.
    asked = [dict(r.url.params) for r in source.requests]
    assert {a.get("verb") for a in asked} == {"ListRecords"}
    assert all("resumptionToken" in a for a in asked)
    assert asked[0]["resumptionToken"].startswith("marc21/50/")
    assert len(restarted.stored()) == 100


def _listed_without_token(source: Koha) -> list[dict[str, str]]:
    return [p for p in source.asked("ListRecords") if "resumptionToken" not in p]


def test_a_set_is_read_alone(state: SQLiteStore, mirror: MirrorStore) -> None:
    # Review of L5 (finding 1): the set was stored, never sent. Every list
    # that starts (the format samples and the harvest) names it; the
    # resumption tokens Koha returns carry it.
    source = Koha()
    job = Harness(state, mirror, source).run(set_spec=SET_A)
    assert job.state == "activated", job.errors
    started = _listed_without_token(source)
    assert len(started) >= 2  # a format sample, then the harvest
    assert all(p.get("set") == SET_A for p in started), started
    without = Koha()
    assert Harness(state, mirror, without).run().state == "activated"
    assert not any("set" in p for p in without.asked("ListRecords"))


def test_the_format_samples_read_the_set() -> None:
    source = Koha()
    with source.client() as client:
        koha.choose_prefix(client, OAI_URL, set_spec=SET_A)
    assert source.asked("ListRecords")
    assert all(p.get("set") == SET_A for p in source.asked("ListRecords"))


def test_the_sample_reads_the_set() -> None:
    source = Koha()
    sample = sample_source(
        "koha",
        {"url": OAI_URL, "marc_flavor": "marc21", "set_spec": SET_A},
        5,
        client_factory=source.client,
    )
    assert len(sample.records) == 5
    started = _listed_without_token(source)
    assert started and all(p.get("set") == SET_A for p in started), started


def _page2_ids() -> list[str]:
    return HEADER_ID.findall(_fixture("marc21", PAGES[1]))


def test_a_record_koha_still_serves_is_kept(state: SQLiteStore, mirror: MirrorStore) -> None:
    # Review of L5 (finding 9): a full run withdrew on absence alone. A
    # page shifted while it was read: Koha still serves each record of the
    # page the run did not list, asked again by GetRecord in the run's format.
    assert Harness(state, mirror, Koha()).run().state == "activated"
    source = Koha()
    source.pages = 1
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    assert len(Harness(state, mirror, source).stored()) == 100
    asked = source.asked("GetRecord")
    assert sorted(p["identifier"] for p in asked) == sorted(_page2_ids())
    harvested = {p["metadataPrefix"] for p in _listed_without_token(source)}
    assert {p["metadataPrefix"] for p in asked} <= harvested


def test_a_record_koha_no_longer_serves_is_withdrawn(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    assert Harness(state, mirror, Koha()).run().state == "activated"
    gone = _page2_ids()[:3]
    source = Koha()
    source.pages = 1
    source.served -= set(gone)
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, source).stored()
    assert len(stored) == 97 and not set(gone) & set(stored)


def test_a_record_moved_out_of_the_set_is_withdrawn(
    state: SQLiteStore, mirror: MirrorStore
) -> None:
    assert Harness(state, mirror, Koha()).run(set_spec=SET_A).state == "activated"
    moved = _page2_ids()[0]
    source = Koha()
    source.pages = 1
    source.records[moved] = source.records[moved].replace(
        f"<setSpec>{SET_A}</setSpec>", f"<setSpec>{SET_B}</setSpec>"
    )
    assert SET_B in source.records[moved]
    job = Harness(state, mirror, source).run(set_spec=SET_A)
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, source).stored()
    assert moved not in stored and len(stored) == 99


@pytest.mark.parametrize("code", ["badArgument", "cannotDisseminateFormat"])
def test_any_other_answer_withdraws_nothing(
    state: SQLiteStore, mirror: MirrorStore, code: str
) -> None:
    assert Harness(state, mirror, Koha()).run().state == "activated"
    before = Harness(state, mirror, Koha()).stored()
    source = Koha()
    source.pages = 1
    source.get_error = code
    job = Harness(state, mirror, source).run()
    assert job.state == "failed"
    assert "nothing was withdrawn" in json.dumps(job.errors), job.errors
    assert Harness(state, mirror, Koha()).stored() == before


def test_an_incremental_run_asks_nothing_again(state: SQLiteStore, mirror: MirrorStore) -> None:
    assert Harness(state, mirror, Koha()).run().state == "activated"
    source = Koha()
    source.pages = 1
    assert Harness(state, mirror, source).run("incremental").state == "activated"
    assert source.asked("GetRecord") == []


def test_the_absence_check_is_bounded() -> None:
    source = Koha()
    with source.client() as client, pytest.raises(AppError) as many:
        list(
            koha.still_served(
                client, OAI_URL, "marcxml", _page2_ids()[:3], max_checked=2, sleep=lambda _s: None
            )
        )
    assert many.value.code == "source_changed" and many.value.status_code == 409
    assert source.asked("GetRecord") == []
    ticks = iter(range(0, 10_000, 7))
    with source.client() as client, pytest.raises(AppError) as slow:
        list(
            koha.still_served(
                client,
                OAI_URL,
                "marcxml",
                _page2_ids(),
                max_seconds=20.0,
                sleep=lambda _s: None,
                clock=lambda: float(next(ticks)),
            )
        )
    assert slow.value.code == "backend_unavailable"
    assert "nothing was withdrawn" in slow.value.message


def test_silene_never_writes_to_koha(state: SQLiteStore, mirror: MirrorStore) -> None:
    # Detection, the version check, a full run with its absence check and
    # the sample: every request sent is a GET.
    source = Koha()
    _detect(source)
    assert Harness(state, mirror, source).run().state == "activated"
    again = Koha()
    again.pages = 1
    again.served -= set(_page2_ids()[:2])
    assert Harness(state, mirror, again).run().state == "activated"
    assert again.asked("GetRecord")
    sample_source(
        "koha", {"url": OAI_URL, "marc_flavor": "marc21"}, 5, client_factory=source.client
    )
    sent = source.requests + again.requests
    assert sent and {r.method for r in sent} == {"GET"}


# ---------------------------------------------------------------------------
# Sample, API, imports page and assistant
# ---------------------------------------------------------------------------


def test_the_sample_reads_as_a_synchronisation(monkeypatch: pytest.MonkeyPatch) -> None:
    sample = sample_source(
        "koha", {"url": OAI_URL, "marc_flavor": None}, 5, client_factory=Koha().client
    )
    assert len(sample.records) == 5
    assert all(not k.startswith("marc_9") for _r, d in sample.records for k in d)
    with pytest.raises(AppError) as refused:
        sample_source(
            "koha",
            {"url": OAI_URL},
            5,
            client_factory=Koha(opac=_opac(suffix="25.1104000")).client,
        )
    assert refused.value.code == "support_level_refused"
    with pytest.raises(AppError) as generic:
        sample_source(
            "oaipmh",
            {"url": OAI_URL, "parser": "dc", "metadata_prefix": "oai_dc"},
            5,
            client_factory=Koha(opac=_opac(suffix="25.1104000")).client,
        )
    assert generic.value.code == "support_level_refused"


def test_the_api_declares_a_koha_source(client: TestClient, admin_headers: dict[str, str]) -> None:
    created = client.post(
        "/admin/v1/imports",
        json={"label": "Koha", "kind": "koha", "url": "https://opac.example.org/"},
        headers=admin_headers,
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["url"] == "https://opac.example.org/cgi-bin/koha/oai.pl"
    assert body["metadata_prefix"] is None
    from app.admin_api.imports import pull_params
    from app.dependencies import container

    src = container.store.get_import_source(body["id"])
    # ``set_spec`` added by the review of L5 (finding 1): the set the
    # operator chose was stored but never sent to Koha; it is read now.
    assert pull_params(src) == {
        "url": "https://opac.example.org/cgi-bin/koha/oai.pl",
        "connector": "koha",
        "marc_flavor": None,
        "include_items": False,
        "set_spec": None,
        # Decision I-60 (lot L8-p): how a source is read carries its declared
        # perimeter.
        "address_scope": "auto",
    }
    one_set = client.post(
        "/admin/v1/imports",
        json={
            "label": "Koha, one set",
            "kind": "koha",
            "url": "https://opac.example.org/",
            "set_spec": SET_A,
        },
        headers=admin_headers,
    )
    assert one_set.status_code == 201, one_set.text
    src = container.store.get_import_source(one_set.json()["id"])
    assert pull_params(src)["set_spec"] == SET_A
    wrong = client.post(
        "/admin/v1/imports",
        json={"label": "Koha", "kind": "koha", "url": BASE, "metadata_prefix": "dc"},
        headers=admin_headers,
    )
    assert wrong.status_code == 400
    secret = client.post(
        "/admin/v1/imports",
        json={"label": "Koha", "kind": "koha", "url": "https://u:p@opac.example.org/"},
        headers=admin_headers,
    )
    assert secret.status_code in {400, 422}
    assert "u:p" not in secret.text


def test_the_imports_page_reads_a_koha_set(client: TestClient, admin_ui_session: str) -> None:
    from app.admin_api.imports import pull_params
    from app.dependencies import container

    ui = client.post(
        "/admin/ui/imports/add",
        data={
            "csrf_token": admin_ui_session,
            "label": "Koha UI set",
            "kind": "koha",
            "url": "https://opac.example.org/",
            "marc_flavor": "unimarc",
            "set_spec": SET_A,
        },
    )
    assert ui.status_code == 200, ui.text
    [stored] = [s for s in container.store.list_import_sources() if s.label == "Koha UI set"]
    assert pull_params(stored)["set_spec"] == SET_A


@pytest.mark.parametrize(
    ("detection_class", "version", "route"),
    [
        ("confirmed", "25.11.11", ("koha", None)),
        ("confirmed", "25.11.05", ("koha", None)),
        ("confirmed", "25.11.04", ("sheet", "unsafe_version")),
        ("confirmed", "25.05.06", ("sheet", "unsafe_version")),
        ("confirmed", "25.12.01", ("sheet", "unsafe_version")),
        ("probable", None, ("sheet", "version_unknown")),
        ("confirmed", "26.11.00", ("oai", None)),
        ("unsupported", "26.11.00", ("oai", None)),
        ("unsupported", "25.11.04", ("sheet", "unsafe_version")),
    ],
)
def test_the_assistant_routes_koha_by_its_version(
    detection_class: str, version: str | None, route: tuple[str, str | None]
) -> None:
    assert assistant_detect._route("koha", detection_class, version) == route


def test_the_assistant_reads_koha_at_its_oai_address() -> None:
    factory: Callable[[], httpx.Client] = Koha().client
    found = assistant_detect.find_source(BASE, factory)
    assert (found.route, found.version, found.address) == ("koha", "25.11.11", OAI_URL)
    assert assistant_detect.propose_flavour(found.address, factory) == "marc21"
    later = assistant_detect.find_source(BASE, Koha(opac=_opac(suffix="26.1100000")).client)
    assert (later.route, later.address) == ("oai", OAI_URL)
    refused = assistant_detect.find_source(BASE, Koha(opac=_opac(suffix="25.1104000")).client)
    assert (refused.route, refused.reason) == ("sheet", "unsafe_version")


# ---------------------------------------------------------------------------
# The harness: the descriptor follows the changes ``koha.sh mutate`` makes
# ---------------------------------------------------------------------------


def _oai_repository() -> Any:
    import importlib.util
    import sys

    path = ROOT / "scripts" / "qualification" / "koha" / "oai_repository.py"
    spec = importlib.util.spec_from_file_location("silene_qual_koha_oai_repository_l5d", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_descriptor_follows_each_change() -> None:
    tool = _oai_repository()
    descriptor = {
        "identifiers": {"a": "K:1", "b": "K:2", "c": "K:3"},
        "public": ["a", "b", "c"],
        "hidden": [],
        "deleted": [],
        "mutable": ["a", "b", "c"],
        "titles": {"a": "Titre A", "b": "Titre B", "c": "Titre C"},
    }
    hidden = tool.apply(descriptor, "hide-items", ["a"])
    assert (hidden["public"], hidden["hidden"], hidden["mutable"]) == (
        ["b", "c"],
        ["a"],
        ["b", "c"],
    )
    shown = tool.apply(hidden, "show-items", ["a"])
    assert sorted(shown["public"]) == ["a", "b", "c"] and shown["hidden"] == []
    assert shown["mutable"] == ["b", "c"]  # changed once: never offered again
    deleted = tool.apply(shown, "delete", ["b"])
    assert deleted["deleted"] == ["b"] and "b" not in deleted["public"]
    modified = tool.apply(deleted, "modify", ["c"])
    assert modified["titles"]["c"] == "Titre C (révisé)"
    assert descriptor["public"] == ["a", "b", "c"]  # the input is left alone
    with pytest.raises(ValueError):
        tool.apply(descriptor, "erase", ["a"])
    with pytest.raises(ValueError):
        tool.apply(descriptor, "hide", ["z"])


def test_mutate_changes_the_rules_not_the_record() -> None:
    script = (ROOT / "scripts" / "qualification" / "koha" / "container" / "mutate.pl").read_text()
    assert "hide-items|show-items" in script
    block = script[script.index("if ( $action eq 'hide-items'") : script.index("exit 0;")]
    assert "set_preference( 'OpacHiddenItems'" in block
    assert "ModBiblio" not in block


def test_the_koha_jobs_run_the_profile_before_the_generic_suite() -> None:
    import yaml

    workflow = ROOT / ".github" / "workflows" / "qualification.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["koha"]
    names = [step.get("name", "") for step in job["steps"]]
    runs = {step.get("name", ""): str(step.get("run", "")) for step in job["steps"]}
    order = [
        "Preflight (every canary in Koha's database) and SRU sentinel",
        "Record fixtures (dataset records only)",
        "The simple assistant in a browser",
        "Koha profile (tests/qualification/koha)",
        "Generic OAI-PMH suite (tests/qualification/oai_generic)",
    ]
    assert [n for n in names if n in order] == order
    # The harness checks alone first, on the instance as installed.
    assert "test_qualification_koha.py" not in runs[order[0]]
    assert "test_preflight_koha.py" in runs[order[0]]
    assert "tests/browser/test_l5d_qualification_koha.py" in runs[order[2]]
    assert "tests/qualification/koha" in runs[order[3]]
    profile = next(s for s in job["steps"] if s.get("name") == order[3])
    assert profile["env"]["SILENE_QUAL_DESTRUCTIVE"] == "1"
