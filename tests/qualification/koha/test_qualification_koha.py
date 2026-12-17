"""Lot L5-d: the Koha profile, qualified on a real Koha (decisions I-41 to I-46).

Runs against the instance ``scripts/qualification/koha/koha.sh install``
starts (Koha 25.11.11 by koha-testing-docker, one instance per MARC
flavour), populated with the Koha projection of ``silene-synthetic-v1``.
Silene reads it as the Koha profile does: a ``koha`` source, its OAI-PMH
server at ``/cgi-bin/koha/oai.pl``, MARCXML chosen by namespace, the
flavour of the instance confirmed, the registry's mapping profile of that
flavour, harvested into Silene's own store and served by the real public
routes:

* detection confirms Koha with the installed version, from the OPAC's
  address and from the OAI-PMH one (``Identify`` on Koha's path and the
  OPAC's asset suffix, I-43); the profile's level and its generic
  fallback's are measured;
* a full synchronisation stores exactly the records Koha serves, in their
  sets, with the dataset's titles; what Koha hides (942$n, the
  ``OpacHiddenItems`` rules, deleted records) never reaches the store;
* no canary reaches a public surface (headers included) or the store,
  and no item, local field or barcode does;
* records of the other MARC flavour stop the run, nothing written;
* an interrupted run resumes at its checkpoint, in its format;
* changed at the source by the harness (``mutate``, never by Silene):
  942$n set during the session, the record is withdrawn at the next
  (incremental) synchronisation (TST-08); an ``OpacHiddenItems`` rule
  changed without touching the record, it is withdrawn at the latest by
  the full reconciliation (I-6, I-44); a record deleted at the source is
  withdrawn (TST-16). Each withdrawn record that was served leaves a
  tombstone.

The changes need ``SILENE_QUAL_DESTRUCTIVE=1`` (a throwaway instance);
without it they are skipped and the report says the run qualifies
nothing. ``koha.sh mutate`` keeps the descriptor current, so the generic
suite run after this one starts from what Koha serves then.

Environment (``instance.env``): ``SILENE_QUAL_KOHA_OAI_URL``,
``SILENE_QUAL_KOHA_OPAC_URL``, ``SILENE_QUAL_KOHA_VERSION``,
``SILENE_QUAL_KOHA_FLAVOUR``, ``SILENE_QUAL_OAI_REPOSITORY`` (the
descriptor: cases, canaries, sets, titles, ``mutate``),
``SILENE_QUAL_DESTRUCTIVE``, ``SILENE_QUAL_REPORT``.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.admin_api.imports import pull_params
from app.config.models import AppConfig
from app.connectors.detection import detect
from app.connectors.registry import load_registry
from app.dependencies import container
from app.env import env_flag, env_str
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mappers.schema_mapper import SchemaMapper
from app.mapping.service import mapping_profile
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.store.mirror import MirrorStore
from app.sync import koha
from app.sync.harvest import NO_SET, SETS_FIELD
from app.sync.task import MirrorSyncTask
from tests._publication import published
from tests.qualification._surfaces import (
    CANARY_PREFIX,
    Crawl,
    leaks,
    one_loop_client,
    record_path,
)

OAI_URL = env_str("QUAL_KOHA_OAI_URL")
OPAC_URL = env_str("QUAL_KOHA_OPAC_URL")
VERSION = env_str("QUAL_KOHA_VERSION")
FLAVOUR = env_str("QUAL_KOHA_FLAVOUR")
DESCRIPTOR = env_str("QUAL_OAI_REPOSITORY")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(
        not (OAI_URL and DESCRIPTOR),
        reason="needs a Koha instance (SILENE_QUAL_KOHA_OAI_URL, SILENE_QUAL_OAI_REPOSITORY)",
    ),
]

OAI = "{http://www.openarchives.org/OAI/2.0/}"
# The format Koha must be read in: the MARCXML namespace's, without items.
PREFIX = "marcxml"
PAGE_SIZE = 50
FACETS = ("type", "language", "subject")
OAI_REPOSITORY = "qualification.silene.example"
EVIDENCE = (
    "Koha OAI-PMH server read anonymously by Silene in MARCXML, its version proven "
    "before each synchronisation (qualification harness, I-42)"
)
NO_SET_COLLECTION = "sans-ensemble"
FIELDS: dict[str, dict[str, bool]] = {
    "id": {"display": True},
    "type": {"display": True, "filter": True, "facet": True},
    "title": {"display": True, "search": True, "sort": True, "suggest": True},
    "description": {"display": True, "search": True},
    "creators": {"display": True, "search": True},
    "contributors": {"display": True, "search": True},
    "subjects": {"display": True, "search": True, "filter": True, "facet": True},
    "languages": {"display": True, "filter": True, "facet": True},
    "date": {"display": True},
    "rights": {"display": True},
}
# Barcodes of the projection's items: never in Silene (no item is read).
BARCODE = re.compile(r"SLN-\d{4}-\d")


# ---------------------------------------------------------------------------
# The instance, as its harness describes it
# ---------------------------------------------------------------------------


@dataclass
class Instance:
    """The descriptor, and what this suite changed at the source since."""

    data: dict[str, Any]
    hidden_now: set[str] = field(default_factory=set)
    deleted_now: set[str] = field(default_factory=set)
    used: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        assert self.data.get("descriptor_version") == 1, "unknown descriptor version"
        assert self.data.get("software") == "Koha", self.data.get("software")
        assert self.data.get("variant") == FLAVOUR
        self.hidden_now = set(self.data["hidden"])
        self.deleted_now = set(self.data["deleted"])

    @property
    def tokens(self) -> dict[str, str]:
        return {c["token"]: c["label"] for c in self.data["canaries"]}

    def identifier(self, dataset_id: str) -> str:
        return str(self.data["identifiers"][dataset_id])

    def identifiers(self, dataset_ids: set[str] | list[str]) -> set[str]:
        return {self.identifier(i) for i in dataset_ids}

    def dataset(self) -> set[str]:
        return set(self.data["identifiers"].values())

    def served(self) -> set[str]:
        """Dataset ids Koha must serve now."""
        return (set(self.data["public"]) | set(self.data["hidden"])) - (
            self.hidden_now | self.deleted_now
        )

    def withheld(self) -> set[str]:
        return set(self.data["identifiers"]) - self.served()

    def take(self) -> str:
        """A plain public record no test has changed yet."""
        free = [i for i in self.data["mutable"] if i not in self.used and i in self.served()]
        assert free, "the descriptor offers no record left to change"
        self.used.add(free[-1])  # from the end: the generic suite takes from the start
        return free[-1]

    def mutate(self, action: str, dataset_id: str) -> None:
        """The harness changes Koha (never Silene)."""
        done = subprocess.run(
            [*self.data["mutate"], action],
            input=f"{dataset_id}\n",
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        assert done.returncode == 0, (action, done.stdout[-2000:], done.stderr[-2000:])
        if action in {"hide", "hide-items"}:
            self.hidden_now.add(dataset_id)
        elif action in {"show", "show-items"}:
            self.hidden_now.discard(dataset_id)
        elif action == "delete":
            self.deleted_now.add(dataset_id)


@pytest.fixture(scope="module")
def instance() -> Instance:
    return Instance(json.loads(Path(DESCRIPTOR).read_text("utf-8")))


def _destructive(qual_facts: dict[str, Any]) -> None:
    if not env_flag("QUAL_DESTRUCTIVE"):
        qual_facts["qualifies"] = False
        qual_facts["skipped_changes"] = "SILENE_QUAL_DESTRUCTIVE is not set"
        pytest.skip("changes Koha: needs SILENE_QUAL_DESTRUCTIVE=1")


class Source:
    """Koha's OAI-PMH server read directly: the independent harvester (spec §15.1)."""

    def __init__(self) -> None:
        self.client = httpx.Client(timeout=60.0, follow_redirects=False)

    def get(self, params: dict[str, str]) -> ET.Element:
        resp = self.client.get(OAI_URL, params=params)
        assert resp.status_code == 200, (params, resp.status_code)
        return ET.fromstring(resp.content)

    def headers(self, prefix: str = PREFIX, **window: str) -> dict[str, tuple[str | None, str]]:
        """``identifier -> (status, datestamp)`` of every page of ``ListIdentifiers``."""
        params = {"verb": "ListIdentifiers", "metadataPrefix": prefix, **window}
        out: dict[str, tuple[str | None, str]] = {}
        for _ in range(1000):
            root = self.get(params)
            error = root.find(f"{OAI}error")
            if error is not None:
                assert error.get("code") == "noRecordsMatch", ET.tostring(error)
                return out
            listing = root.find(f"{OAI}ListIdentifiers")
            assert listing is not None
            for header in listing.iter(f"{OAI}header"):
                identifier = header.findtext(f"{OAI}identifier") or ""
                out[identifier] = (header.get("status"), header.findtext(f"{OAI}datestamp") or "")
            token = listing.findtext(f"{OAI}resumptionToken")
            if not (token or "").strip():
                return out
            params = {"verb": "ListIdentifiers", "resumptionToken": (token or "").strip()}
        raise AssertionError("endless resumption")

    def record(self, identifier: str) -> tuple[str | None, str]:
        root = self.get({"verb": "GetRecord", "metadataPrefix": PREFIX, "identifier": identifier})
        header = root.find(f"{OAI}GetRecord/{OAI}record/{OAI}header")
        assert header is not None, ET.tostring(root)[:500]
        return header.get("status"), header.findtext(f"{OAI}datestamp") or ""

    def close(self) -> None:
        self.client.close()


@pytest.fixture
def source() -> Iterator[Source]:
    src = Source()
    yield src
    src.close()


class _Crash(BaseException):
    """The process dies in the middle of a request (power cut, kill -9)."""


class Recorder(httpx.BaseTransport):
    """What Silene asked Koha (every request, the version probes included)."""

    def __init__(self) -> None:
        self.inner = httpx.HTTPTransport()
        self.requests: list[tuple[str, dict[str, str]]] = []
        # Raise at the n-th ListRecords request that follows a resumption
        # token (the resume test): the format samples, one page each and
        # as many as Koha's order makes it read, are not counted.
        self.crash_at: int | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.requests.append((request.url.path, params))
        if (
            self.crash_at is not None
            and params.get("verb") == "ListRecords"
            and "resumptionToken" in params
        ):
            self.crash_at -= 1
            if self.crash_at == 0:
                self.crash_at = None
                raise _Crash
        resp = self.inner.handle_request(request)
        body = resp.read()
        resp.close()
        headers = [
            (k, v)
            for k, v in resp.headers.items()
            if k.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        return httpx.Response(resp.status_code, headers=headers, content=body, request=request)

    def asked(self, since: int = 0) -> list[dict[str, str]]:
        return [p for _path, p in self.requests[since:]]

    def close(self) -> None:
        self.inner.close()


# ---------------------------------------------------------------------------
# Silene, in mirror mode, publishing Koha through its profile
# ---------------------------------------------------------------------------


def _slug(spec: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", spec)[:64].strip("-") or "ensemble"


def _config(instance: Instance, status: str = "public") -> AppConfig:
    # The registry's profile of the instance's flavour (I-46).
    profile_id, profile = mapping_profile("koha", FLAVOUR)
    assert profile_id == f"koha-{FLAVOUR}-v1", profile_id
    collections = [
        {"id": _slug(spec), "label": spec, "predicate": {"field": SETS_FIELD, "values": [spec]}}
        for spec in sorted(instance.data["sets"])
    ]
    collections.append(
        {
            "id": NO_SET_COLLECTION,
            "label": "Sans ensemble",
            "predicate": {"field": SETS_FIELD, "values": [NO_SET]},
        }
    )
    return published(
        {
            "backend": {"type": "mirror"},
            "mapping": {
                name: rule.model_dump(mode="json", exclude_none=True)
                for name, rule in profile.items()
            },
            "mirror": {"overlap_seconds": 1},
            "security_profile": "qualification",
            "profiles": {
                "qualification": {
                    "allow_empty_query": True,
                    "page_size_max": PAGE_SIZE,
                    "max_facets": len(FACETS),
                    "max_buckets_per_facet": 200,
                    # Above the instance's size (KTD's UNIMARC sample records
                    # take Koha past 2,000), so that the crawl reaches every
                    # record; the bound itself is still enforced.
                    "max_depth": 20_000,
                }
            },
            "oai": {
                "enabled": True,
                "repository_identifier": OAI_REPOSITORY,
                "admin_email": "oai@qualification.silene.example",
            },
        },
        scope={
            "collections": collections,
            "visibility": {"strategy": "verified_public_surface", "evidence": EVIDENCE},
        },
        fields=FIELDS,
        anonymous_capabilities=["search", "csv", "oai"],
        status=status,
    )


@dataclass
class Silene:
    store: MirrorStore
    executor: JobExecutor
    source_id: str
    client: TestClient
    recorder: Recorder
    params: dict[str, Any]
    register: Callable[[JobExecutor], None]

    def sync(self, mode: str, **params: Any) -> Job:
        job = self.executor.submit(
            "mirror_sync", self.source_id, {**self.params, **params, "mode": mode}
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def synced(self, mode: str = "full", **params: Any) -> Job:
        job = self.sync(mode, **params)
        assert job.state == "activated", (job.state, job.error_code, job.errors)
        return job

    def stored(self) -> dict[str, tuple[str, dict[str, Any]]]:
        """``source_record_id -> (public_id, record)`` of the active generation."""
        rows = self.store.reader().execute(
            "SELECT d.source_record_id, d.public_id, d.record_json FROM documents d "
            "JOIN active_generation a ON a.gen_id = d.gen_id AND a.source_id = d.source_id"
        )
        return {str(r[0]): (str(r[1]), json.loads(r[2])) for r in rows}

    def collections(self) -> dict[str, set[str]]:
        from app.store.writer import COLLECTION_FIELD

        rows = self.store.reader().execute(
            "SELECT d.source_record_id, v.value FROM documents d "
            "JOIN active_generation a ON a.gen_id = d.gen_id AND a.source_id = d.source_id "
            "JOIN doc_values v ON v.rowid = d.rowid WHERE v.field = ?",
            (COLLECTION_FIELD,),
        )
        out: dict[str, set[str]] = {}
        for rid, value in rows:
            out.setdefault(str(rid), set()).add(str(value))
        return out

    def quarantined(self) -> dict[str, str]:
        rows = self.store.reader().execute(
            "SELECT q.source_record_id, q.code FROM quarantine q "
            "JOIN active_generation a ON a.gen_id = q.gen_id AND a.source_id = q.source_id"
        )
        return {str(r[0]): str(r[1]) for r in rows}

    def tombstones(self) -> set[str]:
        return {str(r[0]) for r in self.store.reader().execute("SELECT public_id FROM tombstones")}

    def dump(self) -> str:
        return "\n".join(self.store.reader().iterdump())


def _app() -> Any:
    from app.main import app

    return app


def _use(cfg: AppConfig) -> None:
    cfg.auth = container.config.auth
    cfg.storage = container.config.storage
    container.config = cfg
    container.policy = QueryPolicyEngine(cfg)
    container.mapper = SchemaMapper(cfg)
    container.adapter = build_adapter(cfg)


@pytest.fixture
def silene(instance: Instance, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Silene]:
    from app import oai_provider

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    _use(_config(instance))
    container.rate_limiter = InMemoryRateLimiter(max_requests=10**9, window_seconds=60)
    monkeypatch.setattr(
        oai_provider, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(seconds=2)
    )
    store = container.mirror_store
    # Declared as the admin API declares it: OPAC address in, OAI-PMH
    # address stored, the flavour of the instance confirmed.
    src = container.store.add_import_source(
        label=str(instance.data["name"]),
        kind="koha",
        url=koha.oai_url(OPAC_URL or OAI_URL),
        metadata_prefix=FLAVOUR,
    )
    params = pull_params(src)
    # ``set_spec`` added by the review of L5: a Koha source's set is now
    # passed to the synchronisation (it used to be dropped, so a source
    # declared on one set harvested the whole repository). None here: the
    # source is declared on the whole repository.
    # ``address_scope`` added by L8-p (decision I-60): the declared perimeter
    # of the source's host goes with its parameters; ``auto`` here.
    assert params == {
        "address_scope": "auto",
        "url": OAI_URL,
        "connector": "koha",
        "marc_flavor": FLAVOUR,
        "include_items": False,
        "set_spec": None,
    }
    recorder = Recorder()

    def client_factory() -> httpx.Client:
        return httpx.Client(transport=recorder, timeout=60.0, follow_redirects=False)

    def register(executor: JobExecutor) -> None:
        executor.register(
            "mirror_sync",
            lambda job: MirrorSyncTask(
                job, store=store, config=lambda: container.config, client_factory=client_factory
            ),
        )

    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    register(executor)
    stack = contextlib.ExitStack()
    client = stack.enter_context(one_loop_client(_app()))
    site = Silene(store, executor, f"source-{src.id}", client, recorder, params, register)
    with stack:
        yield site
    store.close()
    recorder.close()


def _crawl(site: Silene, instance: Instance) -> Crawl:
    probes = ("silenecanary", "silenec", "note", "réserv", "reserv", "fonds", "sln")
    crawl = Crawl(site.client, PAGE_SIZE, FACETS, OAI_REPOSITORY).everything(probes)
    for token, label in instance.tokens.items():
        body = crawl.get("/v1/search", {"q": token}).json()
        assert body["total"] == 0, f"search finds {label}"
    crawl.get("/v1/search", {"q": CANARY_PREFIX})
    return crawl


def _nfc(text: Any) -> str | None:
    return unicodedata.normalize("NFC", str(text)).strip() if text else None


def _identifier_in(identifier: str, text: str) -> bool:
    return re.search(re.escape(identifier) + r"(?![\w])", text) is not None


def _withdrawn(
    site: Silene, before: dict[str, tuple[str, dict[str, Any]]], identifier: str
) -> None:
    """``identifier`` was served and is gone: a tombstone, 404/410, a deleted header."""
    assert identifier not in site.stored()
    public_id = before[identifier][0]
    assert public_id in site.tombstones()
    crawl = Crawl(site.client, PAGE_SIZE, FACETS, OAI_REPOSITORY)
    crawl.get(record_path(public_id), expect=(404, 410))
    root = crawl.oai(
        {
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": f"oai:{OAI_REPOSITORY}:{public_id}",
        }
    )
    header = root.find(f"{OAI}GetRecord/{OAI}record/{OAI}header")
    assert header is not None and header.get("status") == "deleted"


# ---------------------------------------------------------------------------
# The tests (in this order: the last ones change Koha)
# ---------------------------------------------------------------------------


def test_koha_is_confirmed_at_its_installed_version(qual_facts: dict[str, Any]) -> None:
    assert VERSION and FLAVOUR
    found: dict[str, Any] = {}
    for name, url in (("opac", OPAC_URL), ("oai", OAI_URL)):
        result = detect(url)
        [candidate] = [c for c in result.candidates if c.product == "koha"]
        found[name] = {
            "class": candidate.detection_class,
            "version": candidate.version,
            "evidence": sorted({e.path for e in candidate.evidence}),
            "requests": result.requests_made,
        }
        # Inside the supported range Koha is confirmed; outside, unsupported:
        # both proofs held and named the version either way.
        assert candidate.detection_class in {"confirmed", "unsupported"}, found[name]
        assert candidate.version == VERSION, found[name]
    qual_facts["detection"] = found
    entry = load_registry()["koha"]
    assert entry.qualification.in_supported_range(VERSION)
    assert {f["class"] for f in found.values()} == {"confirmed"}
    with httpx.Client(timeout=60.0, follow_redirects=False) as client:
        profile = koha.assess("koha", OAI_URL, client=client, variant=FLAVOUR)
        generic = koha.assess("oaipmh", OAI_URL, client=client)
    qual_facts["levels"] = {
        "koha": {"level": profile.level, "reasons": list(profile.reasons)},
        "oai-pmh": {"level": generic.level, "reasons": list(generic.reasons)},
    }
    tested = entry.qualification.tested_line(VERSION, FLAVOUR)
    certified = entry.qualification.status == "certified" and tested is not None
    # A on a certified, tested line and flavour; C while the profile is
    # experimental (before this suite's first green run is recorded).
    assert profile.level == ("A" if certified else "C"), profile.reasons
    assert generic.level == "B", generic.reasons


def test_a_full_synchronisation_stores_exactly_what_koha_serves(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    started = time.monotonic()
    job = silene.synced("full")
    qual_facts["full_seconds"] = round(time.monotonic() - started, 2)
    qual_facts["full_counters"] = dict(job.counters)
    asked = silene.recorder.asked()
    # Read in the MARCXML format without items, chosen by namespace: the
    # MARCXML formats are sampled one page each in the order Koha announces
    # them, until one carries no item field, then that one is harvested.
    # Written reason for not asserting [PREFIX, PREFIX] (the assertion of
    # 979574f): the order of ListMetadataFormats is that of a Perl hash
    # (the ``format`` map of OAI-PMH:ConfFile) and changes from one Koha
    # process to the next. marcxml came first locally, marc21 first in
    # qualification run 49667675058. A format with items is then sampled
    # (one page, never stored: the canary tests prove it) and passed over.
    formats = [p["metadataPrefix"] for p in asked if "metadataPrefix" in p]
    marc = {f.prefix for f in koha.marc_formats(source.client, OAI_URL)}
    assert formats[-2:] == [PREFIX, PREFIX], formats  # its sample, then the harvest
    assert set(formats[:-2]) <= marc - {PREFIX}, formats  # one page of each passed over
    assert len(formats[:-2]) == len(set(formats[:-2])), formats
    qual_facts["formats_sampled"] = formats[:-1]
    tokens = [p["resumptionToken"] for p in asked if "resumptionToken" in p]
    assert tokens and len(tokens) == len(set(tokens))
    qual_facts["pages"] = len(tokens) + 1
    listing = source.headers()
    served = {i for i, (status, _d) in listing.items() if status != "deleted"}
    deleted = {i for i, (status, _d) in listing.items() if status == "deleted"}
    dataset = instance.dataset()
    assert served & dataset == instance.identifiers(instance.served())
    assert instance.identifiers(instance.withheld()) <= deleted | (dataset - served - deleted)
    qual_facts["deleted_headers"] = len(deleted & dataset)
    stored = silene.stored()
    quarantined = silene.quarantined()
    assert not set(quarantined) & dataset, quarantined
    assert set(stored) | set(quarantined) == served
    qual_facts["records_outside_the_dataset"] = len(served - dataset)
    qual_facts["quarantined_outside_the_dataset"] = sorted(set(quarantined.values()))
    # The biblionumber is the public record's id.
    for identifier, (_public, record) in stored.items():
        assert record["id"] == identifier.rsplit(":", 1)[1]
    in_collections = silene.collections()
    for did in instance.served():
        identifier = instance.identifier(did)
        sets = {_slug(s) for s, ids in instance.data["sets"].items() if did in ids}
        assert in_collections[identifier] == (sets or {NO_SET_COLLECTION}), did
    titles = instance.data["titles"]
    mismatched = [
        did
        for did in instance.served()
        if titles.get(did)
        and _nfc(stored[instance.identifier(did)][1].get("title")) != _nfc(titles[did])
    ]
    qual_facts["titles_compared"] = sum(1 for d in instance.served() if titles.get(d))
    assert not mismatched, [
        (d, titles[d], stored[instance.identifier(d)][1].get("title")) for d in mismatched[:5]
    ]
    # What Koha withholds leaves no trace; no item ever reaches the store.
    assert silene.tombstones() == set()
    dump = silene.dump()
    assert not [i for i in instance.identifiers(instance.withheld()) if _identifier_in(i, dump)]
    assert BARCODE.search(dump) is None
    assert leaks(instance.tokens, [("store", dump)]) == []


def test_no_canary_on_any_public_surface(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    silene.synced("full")
    crawl = _crawl(silene, instance)
    qual_facts["crawled_responses"] = len(crawl.bodies)
    qual_facts["outbound_oai_pages"] = crawl.oai_pages
    qual_facts["facet_buckets"] = crawl.facet_buckets
    qual_facts["suggestions"] = crawl.suggestions
    assert crawl.oai_pages > 4
    public_ids = {public for public, _record in silene.stored().values()}
    assert sorted(crawl.search_ids) == sorted(public_ids)
    assert set(crawl.oai_headers) == public_ids
    found = leaks(instance.tokens, crawl.bodies)
    assert found == [], "LEAK: " + "; ".join(found[:20])
    everything = "\n".join(b for _u, b in crawl.bodies)
    assert BARCODE.search(everything) is None
    for identifier in instance.identifiers(instance.withheld()):
        assert not _identifier_in(identifier, everything)
    assert leaks(instance.tokens, [("store", silene.dump())]) == []


def test_records_of_the_other_flavour_stop_the_run(
    silene: Silene, qual_facts: dict[str, Any]
) -> None:
    other = "unimarc" if FLAVOUR == "marc21" else "marc21"
    job = silene.sync("full", marc_flavor=other)
    assert job.state == "failed"
    assert job.error_code == "marc_flavour_mismatch", (job.error_code, job.errors)
    assert silene.stored() == {}
    qual_facts["other_flavour"] = job.errors[:1]


def test_an_interrupted_run_resumes_at_its_checkpoint(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    # The run dies at its third page, two pages written (the format
    # samples of choose_prefix are first pages and are not counted).
    silene.recorder.crash_at = 2
    job = silene.executor.submit("mirror_sync", silene.source_id, {**silene.params, "mode": "full"})
    with pytest.raises(_Crash):
        silene.executor.run_next()
    assert silene.store.active_generation(silene.source_id) is None  # never half visible
    restarted = JobExecutor(JobRepository(container.store), start_thread=False)
    silene.register(restarted)
    assert restarted.recovered == [job.id]
    checkpoint = json.loads(restarted.repository.get(job.id).checkpoint or "{}")
    assert checkpoint.get("prefix") == PREFIX and checkpoint.get("token"), checkpoint
    since = len(silene.recorder.requests)
    restarted.resume(job.id)
    assert restarted.run_next()
    done = restarted.repository.get(job.id)
    assert done.state == "activated", done.errors
    asked = silene.recorder.asked(since)
    # Resumed at the checkpoint, in its format: neither the version nor
    # the format is checked again, the first pages are not read again.
    assert {p.get("verb") for p in asked} == {"ListRecords"}, asked[:3]
    assert asked[0].get("resumptionToken") == checkpoint["token"]
    served = {i for i, (status, _d) in source.headers().items() if status != "deleted"}
    assert set(silene.stored()) | set(silene.quarantined()) == served
    qual_facts["resumed"] = {"pages_after_resume": len(asked), "counters": dict(done.counters)}


def test_tst08_a_record_suppressed_during_the_session_is_withdrawn_at_the_next_sync(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    silene.synced("full")
    before = silene.stored()
    did = instance.take()
    identifier = instance.identifier(did)
    assert identifier in before
    time.sleep(1.5)
    instance.mutate("hide", did)  # 942$n = 1: the record itself changes
    assert source.record(identifier)[0] == "deleted"
    job = silene.synced("incremental")
    qual_facts["tst08"] = {"record": did, "counters": dict(job.counters)}
    assert int(job.counters.get("deleted") or 0) >= 1
    _withdrawn(silene, before, identifier)


def test_an_opachiddenitems_rule_is_applied_by_the_full_reconciliation(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    silene.synced("full")
    before = silene.stored()
    did = instance.take()
    identifier = instance.identifier(did)
    assert identifier in before
    _status, stamp = source.record(identifier)
    time.sleep(1.5)
    instance.mutate("hide-items", did)  # the rules change, the record does not
    try:
        status, after_stamp = source.record(identifier)
        assert status == "deleted"  # OpacHiddenItemsHidesRecord: every item hidden
        incremental = silene.synced("incremental")
        seen = identifier not in silene.stored()
        qual_facts["i44"] = {
            "record": did,
            "datestamp_moved": after_stamp != stamp,
            "incremental_withdrew_it": seen,
            "incremental_counters": dict(incremental.counters),
        }
        # Whatever the incremental saw, the full reconciliation withdraws it
        # (I-6: at most visibility_max_age_hours after the change, I-44).
        silene.synced("full")
        _withdrawn(silene, before, identifier)
    finally:
        instance.mutate("show-items", did)
    assert source.record(identifier)[0] != "deleted"


def test_tst16_a_record_deleted_at_the_source_is_withdrawn(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    silene.synced("full")
    before = silene.stored()
    did = instance.take()
    identifier = instance.identifier(did)
    assert identifier in before
    time.sleep(1.5)
    instance.mutate("delete", did)
    assert source.record(identifier)[0] == "deleted"
    job = silene.synced("incremental")
    qual_facts["tst16"] = {"record": did, "counters": dict(job.counters)}
    _withdrawn(silene, before, identifier)
    assert leaks(instance.tokens, [("store", silene.dump())]) == []
