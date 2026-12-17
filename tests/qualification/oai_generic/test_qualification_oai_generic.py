"""Lot L5-c: the generic OAI-PMH harvester, qualified on a real repository (I-48, I-42, I-6, I-7).

Runs against any real OAI-PMH repository a qualification harness
describes: ``SILENE_QUAL_OAI_REPOSITORY`` names its descriptor
(``descriptor_version`` 1, written by the harness; Koha's is
``scripts/qualification/koha/oai_repository.py``), and the module is
skipped without it. The first repository that passes certifies the
generic ``oai-pmh`` entry of the registry (level B), and each one adds
its line (decision I-48): Koha 25.11.11 in MARC 21 and in UNIMARC, AtoM
and CollectiveAccess's provider once their harnesses run.

Silene reads the repository as the generic path does: an ``oaipmh``
source, ``oai_dc`` (the registry's ``oai-dc-v1`` mapping profile), every
record its anonymous surface serves (I-6), harvested into Silene's own
store (``backend.type: mirror``), served by the real public routes:

* every answer of the repository, to Silene and to the independent
  harvester of this suite, is valid against the OAI-PMH and Dublin Core
  schemas (``tests/fixtures/xsd``), but for the departures the descriptor
  declares, each with its reason;
* resumption tokens are followed to the end, by Silene and by the
  independent harvester, which agree on what the repository serves;
* a full harvest stores exactly the records the repository must serve,
  in their sets; hidden records arrive as ``deleted`` headers, never
  served and never leaving a trace (I-7);
* no canary reaches a public surface (JSON API, outbound OAI-PMH) or the
  store; a format of the repository that does carry canaries (Koha's
  UNIMARC ``marc21``, items included) is shown to do so, and shown never
  to reach Silene by any path the generic connector offers;
* ``from`` and ``until`` select exactly the records changed in a window,
  changed at the source by the harness (``mutate``: a title modified, a
  record hidden, a record deleted); Silene's incremental harvest reads
  only them, withdraws what is gone with a tombstone (it was served),
  and takes a record back when the source shows it again.

Only the harness changes the repository; Silene only reads it. The
changes need ``SILENE_QUAL_DESTRUCTIVE=1`` (a throwaway instance); without
it they are skipped and the report says the run qualifies nothing.

Environment: ``SILENE_QUAL_OAI_REPOSITORY``, ``SILENE_QUAL_DESTRUCTIVE``,
``SILENE_QUAL_REPORT`` (``conftest.py``).
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.admin_api.imports import pull_params
from app.config.models import AppConfig
from app.connectors.detection import detect
from app.connectors.registry import load_mapping_profile
from app.dependencies import container
from app.env import env_flag, env_str
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.store.mirror import MirrorStore
from app.sync.harvest import NO_SET, SETS_FIELD
from app.sync.task import MirrorSyncTask
from tests._publication import published
from tests._xsd import xsd_errors
from tests.qualification._surfaces import (
    CANARY_PREFIX,
    Crawl,
    leaks,
    one_loop_client,
    record_path,
)

DESCRIPTOR = env_str("QUAL_OAI_REPOSITORY")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(
        not DESCRIPTOR, reason="needs a real OAI-PMH repository (SILENE_QUAL_OAI_REPOSITORY)"
    ),
]

OAI = "{http://www.openarchives.org/OAI/2.0/}"
# The generic path's format: the oaipmh kind's default, read by the
# registry's oai-dc-v1 profile.
PREFIX = "oai_dc"
PAGE_SIZE = 50
FACETS = ("type", "language", "subject")
OAI_REPOSITORY = "qualification.silene.example"
EVIDENCE = (
    "OAI-PMH repository read anonymously by Silene in generic mode; the qualification "
    "harness made sure that what it serves without a password is public (I-6)"
)
NO_SET_COLLECTION = "sans-ensemble"
# Every field of the oai-dc-v1 profile, approved for display; the usual
# uses on the ones that take them.
FIELDS: dict[str, dict[str, bool]] = {
    "id": {"display": True},
    "type": {"display": True, "filter": True, "facet": True},
    "title": {"display": True, "search": True, "sort": True, "suggest": True},
    "description": {"display": True, "search": True},
    "creators": {"display": True, "search": True},
    "subjects": {"display": True, "search": True, "filter": True, "facet": True},
    "languages": {"display": True, "filter": True, "facet": True},
    "date": {"display": True},
    "rights": {"display": True},
    "links": {"display": True},
}
# What the repository's datestamps and windows are written in.
SECOND = "%Y-%m-%dT%H:%M:%SZ"


# ---------------------------------------------------------------------------
# The repository under test, as its harness describes it
# ---------------------------------------------------------------------------


@dataclass
class Repository:
    """The descriptor, and what the harness changed at the source since."""

    data: dict[str, Any]
    hidden_now: set[str] = field(default_factory=set)
    deleted_now: set[str] = field(default_factory=set)
    modified: set[str] = field(default_factory=set)
    used: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        assert self.data.get("descriptor_version") == 1, "unknown descriptor version"
        self.hidden_now = set(self.data["hidden"])
        self.deleted_now = set(self.data["deleted"])
        self.by_identifier = {v: k for k, v in self.data["identifiers"].items()}

    @property
    def name(self) -> str:
        return str(self.data["name"])

    @property
    def url(self) -> str:
        return str(self.data["base_url"])

    @property
    def tokens(self) -> dict[str, str]:
        return {c["token"]: c["label"] for c in self.data["canaries"]}

    def identifier(self, dataset_id: str) -> str:
        return str(self.data["identifiers"][dataset_id])

    def identifiers(self, dataset_ids: set[str] | list[str]) -> set[str]:
        return {self.identifier(i) for i in dataset_ids}

    def served(self) -> set[str]:
        """Dataset ids the repository must serve now."""
        return (set(self.data["public"]) | set(self.data["hidden"])) - (
            self.hidden_now | self.deleted_now
        )

    def withheld(self) -> set[str]:
        """Dataset ids the repository holds or held and must not serve now."""
        return set(self.data["identifiers"]) - self.served()

    @property
    def keeps_deletions(self) -> bool:
        """Whether the repository lists what it no longer serves (``deletedRecord``).

        AtoM's is ``no``: a record deleted or hidden is simply absent, and
        withdrawn at a full harvest only (decision I-44).
        """
        return self.data.get("deleted_record", "persistent") != "no"

    def identifiers_only(self) -> set[str]:
        """OAI identifiers listed by ``ListIdentifiers`` and served by no other verb.

        AtoM 2.10.2 checks the anonymous read permission in ``ListRecords``
        and ``GetRecord`` but not in ``ListIdentifiers``: its
        non-communicable descriptions appear there, header only. The
        harness declares them (``identifiers_only``); none is ever served.
        """
        return self.identifiers(self.data.get("identifiers_only", []))

    def sets_of(self, dataset_id: str) -> set[str]:
        return {spec for spec, ids in self.data["sets"].items() if dataset_id in ids}

    def take(self, count: int) -> list[str]:
        """Plain public records no test has changed yet."""
        free = [i for i in self.data["mutable"] if i not in self.used and i in self.served()]
        assert len(free) >= count, "the descriptor offers too few records to change"
        chosen = free[:count]
        self.used.update(chosen)
        return chosen

    def mutate(self, action: str, dataset_ids: list[str]) -> None:
        """The harness changes the source (never Silene)."""
        done = subprocess.run(
            [*self.data["mutate"], action],
            input="".join(f"{i}\n" for i in dataset_ids),
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        assert done.returncode == 0, (action, done.stdout[-2000:], done.stderr[-2000:])
        if action == "hide":
            self.hidden_now.update(dataset_ids)
        elif action == "show":
            self.hidden_now.difference_update(dataset_ids)
        elif action == "delete":
            self.deleted_now.update(dataset_ids)
        elif action == "modify":
            self.modified.update(dataset_ids)


@pytest.fixture(scope="module")
def repo() -> Repository:
    return Repository(json.loads(Path(DESCRIPTOR).read_text("utf-8")))


def _destructive(qual_facts: dict[str, Any]) -> None:
    if not env_flag("QUAL_DESTRUCTIVE"):
        qual_facts["qualifies"] = False
        qual_facts["skipped_changes"] = "SILENE_QUAL_DESTRUCTIVE is not set"
        pytest.skip("changes the repository: needs SILENE_QUAL_DESTRUCTIVE=1")


# ---------------------------------------------------------------------------
# Every answer, checked against the schemas
# ---------------------------------------------------------------------------

# Declared departures met, by verb (the report lists them).
DEVIATIONS: dict[str, set[str]] = {}
ANSWERS: dict[str, int] = {}
# Metadata in a namespace whose schema is not shipped (MARC formats, read
# only by the formats control): the envelope is checked, not the record.
UNCHECKED: dict[str, int] = {}
UNAVAILABLE = re.compile(r"unavailable namespace '([^']+)'")
DC_NAMESPACE = "http://www.openarchives.org/OAI/2.0/oai_dc/"


def schema_problems(repo: Repository, params: dict[str, str], body: bytes) -> list[str]:
    """What makes ``body`` invalid OAI-PMH, but for the departures the descriptor declares."""
    root = ET.fromstring(body)
    request = root.find(f"{OAI}request")
    verb = (request.get("verb") if request is not None else None) or params.get("verb", "?")
    ANSWERS[verb] = ANSWERS.get(verb, 0) + 1
    unexplained = []
    for error in xsd_errors(body.decode("utf-8")):
        missing = UNAVAILABLE.search(error)
        if missing and missing.group(1) != DC_NAMESPACE:
            UNCHECKED[missing.group(1)] = UNCHECKED.get(missing.group(1), 0) + 1
            continue
        declared = [
            d
            for d in repo.data.get("xsd_deviations", [])
            if verb in d["verbs"] and re.search(d["pattern"], error)
        ]
        if declared:
            DEVIATIONS.setdefault(verb, set()).update(d["pattern"] for d in declared)
        else:
            unexplained.append(f"{verb} {params}: {error}")
    return unexplained


def check_answer(repo: Repository, params: dict[str, str], body: bytes) -> None:
    problems = schema_problems(repo, params, body)
    assert not problems, problems[:3]


@dataclass
class Header:
    identifier: str
    status: str | None
    datestamp: str
    sets: list[str]


@dataclass
class Listing:
    headers: list[Header]
    pages: int
    tokens: list[str]

    def by_status(self) -> dict[str, str | None]:
        return {h.identifier: h.status for h in self.headers}


class Source:
    """The repository read directly: the independent harvester (spec §15.1)."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self.client = httpx.Client(timeout=60.0, follow_redirects=False)

    def get(self, params: dict[str, str]) -> ET.Element:
        resp = self.client.get(self.repo.url, params=params)
        assert resp.status_code == 200, (params, resp.status_code)
        check_answer(self.repo, params, resp.content)
        return ET.fromstring(resp.content)

    def now(self) -> datetime:
        """The repository's clock: an Identify's ``responseDate``."""
        stamp = self.get({"verb": "Identify"}).findtext(f"{OAI}responseDate") or ""
        return datetime.strptime(stamp, SECOND).replace(tzinfo=timezone.utc)

    def list(self, verb: str, prefix: str = PREFIX, **window: str) -> Listing:
        """Every page of a list, following resumption tokens to the end."""
        params = {"verb": verb, "metadataPrefix": prefix, **window}
        headers: list[Header] = []
        tokens: list[str] = []
        pages = 0
        while True:
            pages += 1
            assert pages < 1000, "endless resumption"
            root = self.get(params)
            error = root.find(f"{OAI}error")
            if error is not None:
                assert error.get("code") == "noRecordsMatch", ET.tostring(error)
                return Listing(headers, pages, tokens)
            listing = root.find(f"{OAI}{verb}")
            assert listing is not None
            for header in listing.iter(f"{OAI}header"):
                headers.append(
                    Header(
                        header.findtext(f"{OAI}identifier") or "",
                        header.get("status"),
                        header.findtext(f"{OAI}datestamp") or "",
                        [s.text or "" for s in header.findall(f"{OAI}setSpec")],
                    )
                )
            token = listing.find(f"{OAI}resumptionToken")
            value = (token.text or "").strip() if token is not None else ""
            if token is not None and token.get("completeListSize"):
                assert int(token.get("completeListSize") or 0) >= len(headers)
            if not value:
                return Listing(headers, pages, tokens)
            assert value not in tokens, "a resumption token came back"
            tokens.append(value)
            params = {"verb": verb, "resumptionToken": value}

    def text(self, verb: str, prefix: str) -> str:
        """Every page of ``verb`` in ``prefix``, as one text (the canary control)."""
        params = {"verb": verb, "metadataPrefix": prefix}
        out = []
        for _ in range(1000):
            resp = self.client.get(self.repo.url, params=params)
            assert resp.status_code == 200
            out.append(resp.text)
            token = re.search(r"<resumptionToken[^>]*>([^<]+)</resumptionToken>", resp.text)
            if token is None:
                return "\n".join(out)
            params = {"verb": verb, "resumptionToken": token.group(1).strip()}
        raise AssertionError("endless resumption")

    def formats(self) -> list[str]:
        root = self.get({"verb": "ListMetadataFormats"})
        return [p.text or "" for p in root.iter(f"{OAI}metadataPrefix")]

    def close(self) -> None:
        self.client.close()


@pytest.fixture
def source(repo: Repository) -> Iterator[Source]:
    src = Source(repo)
    yield src
    src.close()


class Recorder(httpx.BaseTransport):
    """What Silene's own harvest asked and received, every answer checked."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self.inner = httpx.HTTPTransport()
        self.requests: list[dict[str, str]] = []
        # Schema errors are kept, not raised: the job would only say
        # "AssertionError"; each test asserts there are none.
        self.problems: list[str] = []

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        resp = self.inner.handle_request(request)
        body = resp.read()
        resp.close()
        params = dict(request.url.params)
        self.requests.append(params)
        # Only the repository's answers are OAI-PMH: the version probes of
        # a Koha repository (its OPAC page, lot L5-d) are not checked here.
        if resp.status_code == 200 and request.url.path == urlsplit(self.repo.url).path:
            self.problems.extend(schema_problems(self.repo, params, body))
        headers = [
            (k, v)
            for k, v in resp.headers.items()
            if k.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        return httpx.Response(resp.status_code, headers=headers, content=body, request=request)

    def tokens(self) -> list[str]:
        return [p["resumptionToken"] for p in self.requests if "resumptionToken" in p]

    def close(self) -> None:
        self.inner.close()


# ---------------------------------------------------------------------------
# Silene, in mirror mode, publishing the repository through the generic path
# ---------------------------------------------------------------------------


def _slug(spec: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", spec)[:64].strip("-") or "ensemble"


def _config(repo: Repository, status: str = "public") -> AppConfig:
    profile = load_mapping_profile("oai-dc-v1")
    # One collection per set (I-6, I-37), and one for the records in none.
    collections = [
        {"id": _slug(spec), "label": spec, "predicate": {"field": SETS_FIELD, "values": [spec]}}
        for spec in sorted(repo.data["sets"])
    ]
    collections.append(
        {
            "id": NO_SET_COLLECTION,
            "label": "Sans ensemble",
            "predicate": {"field": SETS_FIELD, "values": [NO_SET]},
        }
    )
    cfg = published(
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
                    # The operator's bound on search depth, set here above the
                    # repository's size so that the crawl reaches every record
                    # (KTD's UNIMARC sample records take Koha past 2,000);
                    # the bound itself is still enforced.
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
    assert set(cfg.mapping) == set(profile)
    return cfg


@dataclass
class Silene:
    store: MirrorStore
    executor: JobExecutor
    source_id: str
    client: TestClient
    recorder: Recorder
    params: dict[str, Any]

    def sync(self, mode: str, **params: Any) -> Job:
        job = self.executor.submit(
            "mirror_sync", self.source_id, {**self.params, **params, "mode": mode}
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def synced(self, mode: str = "full", **params: Any) -> Job:
        job = self.sync(mode, **params)
        assert self.recorder.problems == [], self.recorder.problems[:3]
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
        """``source_record_id -> collections`` of the active generation."""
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
        """``source_record_id -> code`` of what the active generation left out."""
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
def silene(repo: Repository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Silene]:
    from app import oai_provider

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    _use(_config(repo))
    # The crawl sends thousands of requests from one address.
    container.rate_limiter = InMemoryRateLimiter(max_requests=10**9, window_seconds=60)
    # An OAI list stops at the start of the current second: what a test
    # just synchronised is listed at once.
    monkeypatch.setattr(
        oai_provider, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(seconds=2)
    )
    store = container.mirror_store
    src = container.store.add_import_source(
        label=repo.name, kind="oaipmh", url=repo.url, metadata_prefix=PREFIX
    )
    recorder = Recorder(repo)
    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    stack = contextlib.ExitStack()
    client = stack.enter_context(one_loop_client(_app()))
    site = Silene(
        store,
        executor,
        f"source-{src.id}",
        client,
        recorder,
        # The parameters the admin API gives a sync job of this source.
        pull_params(src),
    )

    def client_factory() -> httpx.Client:
        return httpx.Client(transport=recorder, timeout=60.0, follow_redirects=False)

    executor.register(
        "mirror_sync",
        lambda job: MirrorSyncTask(
            job, store=store, config=lambda: container.config, client_factory=client_factory
        ),
    )
    with stack:
        yield site
    store.close()
    recorder.close()


def _crawl(site: Silene, repo: Repository) -> Crawl:
    probes = ("silenecanary", "silenec", "note", "réserv", "reserv", "fonds")
    crawl = Crawl(site.client, PAGE_SIZE, FACETS, OAI_REPOSITORY).everything(probes)
    # A canary is one token: searching for it finds nothing.
    for token, label in repo.tokens.items():
        body = crawl.get("/v1/search", {"q": token}).json()
        assert body["total"] == 0, f"search finds {label}"
    crawl.get("/v1/search", {"q": CANARY_PREFIX})
    return crawl


def _nfc(text: str | None) -> str | None:
    return unicodedata.normalize("NFC", text).strip() if text else None


def _identifier_in(identifier: str, text: str) -> bool:
    """``identifier`` in ``text`` as a whole (``…:65`` is not in ``…:650``)."""
    return re.search(re.escape(identifier) + r"(?![\w])", text) is not None


# ---------------------------------------------------------------------------
# The tests (in this order: the later ones change the repository)
# ---------------------------------------------------------------------------


def test_the_repository_is_recognised_and_its_answers_are_valid(
    repo: Repository, source: Source, qual_facts: dict[str, Any]
) -> None:
    qual_facts["repository"] = repo.name
    qual_facts["descriptor"] = {
        "software": repo.data["software"],
        "version": repo.data["version"],
        "variant": repo.data.get("variant"),
        "public": len(repo.data["public"]),
        "hidden": len(repo.data["hidden"]),
        "deleted": len(repo.data["deleted"]),
        "canaries": len(repo.tokens),
    }
    result = detect(repo.url)
    found = {c.product: (c.detection_class, c.version) for c in result.candidates}
    # Detection recognises the protocol; the generic path names no software.
    assert found.get("oai-pmh") == ("protocol_recognized", "2.0"), result.evidence
    # Since lot L5-d detection also recognises Koha at its own OAI-PMH path
    # (``Identify`` there and the OPAC's asset suffix, I-43): what the
    # descriptor says the repository is, at its version. The generic path
    # still reads it as the protocol, but never in a refused Koha version
    # (I-42): the level of this source is checked before each harvest.
    others = {p: v for p, v in found.items() if p != "oai-pmh"}
    if repo.data["software"] == "Koha":
        assert others == {"koha": ("confirmed", repo.data["version"])}, others
    elif repo.data["software"] == "AtoM":
        # Since lot L5-g, AtoM at its own path (``/;oai``): ``Identify`` and
        # the version its EAD export names (I-43).
        assert others == {"atom": ("confirmed", repo.data["version"])}, others
    else:
        assert others == {}, others
    qual_facts["detection"] = {p: list(v) for p, v in found.items()}
    identify = source.get({"verb": "Identify"}).find(f"{OAI}Identify")
    assert identify is not None
    assert identify.findtext(f"{OAI}protocolVersion") == "2.0"
    assert identify.findtext(f"{OAI}deletedRecord") in {"persistent", "transient", "no"}
    qual_facts["identify"] = {
        "deletedRecord": identify.findtext(f"{OAI}deletedRecord"),
        "granularity": identify.findtext(f"{OAI}granularity"),
    }
    assert PREFIX in source.formats()
    listed = {s.text for s in source.get({"verb": "ListSets"}).iter(f"{OAI}setSpec")}
    assert set(repo.data["sets"]) <= listed


def test_a_full_harvest_follows_every_token_and_stores_exactly_the_public_records(
    silene: Silene, repo: Repository, source: Source, qual_facts: dict[str, Any]
) -> None:
    started = time.monotonic()
    job = silene.synced("full")
    qual_facts["full_harvest_seconds"] = round(time.monotonic() - started, 2)
    qual_facts["full_harvest_counters"] = dict(job.counters)
    # Silene followed the repository's tokens to the end: the last page
    # it asked for answered no further token, none came back twice.
    tokens = silene.recorder.tokens()
    assert len(tokens) == len(set(tokens))
    assert tokens, "the repository answered in one page: no resumption token was followed"
    # The independent harvester sees the same repository.
    listing = source.list("ListIdentifiers")
    records = source.list("ListRecords")
    # Both lists agree, but for the identifiers the harness declares
    # listed by ListIdentifiers alone (AtoM's non-communicable
    # descriptions, header only: a fact of AtoM, recorded, and checked
    # exactly; their metadata is served by no verb).
    only = repo.identifiers_only()
    assert set(listing.by_status()) - set(records.by_status()) == only
    assert {i: v for i, v in listing.by_status().items() if i not in only} == records.by_status()
    qual_facts["listed_by_list_identifiers_only"] = len(only)
    assert records.pages == len(tokens) + 1
    qual_facts["pages"] = {"ListRecords": records.pages, "ListIdentifiers": listing.pages}
    served = {h.identifier for h in records.headers if h.status != "deleted"}
    deleted = {h.identifier for h in records.headers if h.status == "deleted"}
    dataset = set(repo.data["identifiers"].values())
    # The dataset's records only are compared: a harness may load others.
    assert served & dataset == repo.identifiers(repo.served())
    assert repo.identifiers(repo.withheld()) <= deleted | (dataset - served - deleted)
    qual_facts["deleted_headers"] = len(deleted & dataset)
    # Hidden records arrive as deleted headers (I-42), never with metadata.
    for header in records.headers:
        if header.identifier in repo.identifiers(repo.withheld()):
            assert header.status == "deleted", header
    stored = silene.stored()
    assert set(stored) & dataset == served & dataset
    # A record outside the dataset may be quarantined (two of a harness's
    # sample records sharing their first dc:identifier, Silene's public id,
    # are never merged): reported, never one of the dataset's.
    quarantined = silene.quarantined()
    assert not set(quarantined) & dataset, quarantined
    assert set(stored) | set(quarantined) == served
    qual_facts["quarantined_outside_the_dataset"] = sorted(set(quarantined.values()))
    qual_facts["records_outside_the_dataset"] = len(served - dataset)
    assert job.counters.get("read") == len(served)
    assert int(job.counters.get("invalid") or 0) == len(quarantined)
    assert not job.counters.get("deleted")
    # Each record is in the collections of its sets, or in the one of no set.
    in_collections = silene.collections()
    for header in records.headers:
        if header.status == "deleted" or header.identifier not in dataset:
            continue
        wanted = {_slug(s) for s in header.sets} or {NO_SET_COLLECTION}
        assert in_collections[header.identifier] == wanted, header
    # The titles the repository serves are the dataset's (Unicode NFC).
    titles = repo.data["titles"]
    mismatched = [
        did
        for did in repo.served()
        if titles.get(did)
        and _nfc(stored[repo.identifier(did)][1].get("title")) != _nfc(titles[did])
    ]
    qual_facts["titles_compared"] = sum(1 for d in repo.served() if titles.get(d))
    assert not mismatched, [
        (d, titles[d], stored[repo.identifier(d)][1].get("title")) for d in mismatched[:5]
    ]
    # A deleted header for a record never served leaves no trace (I-7).
    assert silene.tombstones() == set()
    dump = silene.dump()
    assert not [i for i in repo.identifiers(repo.withheld()) if _identifier_in(i, dump)]
    assert leaks(repo.tokens, [("store", dump)]) == []


def test_no_canary_on_any_public_surface(
    silene: Silene, repo: Repository, qual_facts: dict[str, Any]
) -> None:
    silene.synced("full")
    crawl = _crawl(silene, repo)
    qual_facts["crawled_responses"] = len(crawl.bodies)
    qual_facts["outbound_oai_pages"] = crawl.oai_pages
    qual_facts["facet_buckets"] = crawl.facet_buckets
    qual_facts["suggestions"] = crawl.suggestions
    assert crawl.oai_pages > 4
    assert crawl.suggestions > 0
    public_ids = {public for public, _record in silene.stored().values()}
    assert sorted(crawl.search_ids) == sorted(public_ids)
    assert set(crawl.oai_headers) == public_ids
    assert not any(crawl.oai_headers.values())
    found = leaks(repo.tokens, crawl.bodies)
    assert found == [], "LEAK: " + "; ".join(found[:20])
    assert leaks(repo.tokens, [("store", silene.dump())]) == []
    # The records the repository hides are served by no route.
    for identifier in repo.identifiers(repo.withheld()):
        assert not _identifier_in(identifier, "\n".join(b for _u, b in crawl.bodies))


def test_a_format_that_carries_canaries_never_reaches_silene(
    tmp_path: Path,
    silene: Silene,
    repo: Repository,
    source: Source,
    qual_facts: dict[str, Any],
) -> None:
    # The control: each format the repository announces, harvested whole,
    # and the canaries it carries.
    carried: dict[str, list[str]] = {}
    for prefix in source.formats():
        text = source.text("ListRecords", prefix)
        carried[prefix] = sorted(f"{repo.tokens[t]} ({t})" for t in repo.tokens if t in text)
    qual_facts["canaries_by_format_at_the_source"] = carried
    # The generic path's own format carries none: otherwise nothing Silene
    # does could keep them out, and the repository cannot be certified.
    assert carried.get(PREFIX) == [], carried.get(PREFIX)
    leaking = [p for p, found in carried.items() if found]
    # Every path the generic connector offers, on every format that leaks:
    # an oaipmh source asking for it (read as Dublin Core: nothing of a
    # MARC record is kept), and the MARCXML kind, which always asks for
    # ``marcxml`` (never Koha's ``marc21``, which carries items).
    marcxml = pull_params(
        SimpleNamespace(
            kind="oaipmh_marcxml",
            url=repo.url,
            metadata_prefix=repo.data.get("variant"),
            set_spec=None,
            # Added by L8-p (decision I-60): a source row carries its
            # declared perimeter, which ``pull_params`` passes on.
            address_scope="auto",
        )
    )
    assert marcxml["metadata_prefix"] == "marcxml"
    paths: list[dict[str, Any]] = [{"metadata_prefix": p} for p in leaking]
    if "marcxml" in source.formats():
        paths.append(marcxml)
    proven: dict[str, int] = {}
    for params in paths:
        job = silene.synced("full", **params)
        name = f"{params.get('parser', 'dc')}:{params['metadata_prefix']}"
        proven[name] = int(job.counters.get("read") or 0)
        assert leaks(repo.tokens, [(name, silene.dump())]) == []
    qual_facts["formats_harvested_without_canary"] = proven


def test_incremental_harvests_follow_real_changes(
    silene: Silene, repo: Repository, source: Source, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    declared = {d["code"] for d in repo.data.get("protocol_deviations", [])}
    # Changed route, written reason: the descriptor declares that this
    # repository reads ``from`` and ``until`` to the minute, seconds dropped
    # (PMB 8.1.1.8, iso8601::iso8601_to_unixtime). The windows below are
    # then laid on minute boundaries: nothing changes in the minute of the
    # full harvest before it starts, the changes start a minute of their
    # own, and ``until`` falls in the minute after them. The declaration is
    # proven below.
    to_the_minute = "window_to_the_minute" in declared
    if to_the_minute:
        _next_minute(source)
    silene.synced("full")
    before = silene.stored()
    modified, hidden, deleted = repo.take(2), repo.take(2), repo.take(1)
    if to_the_minute:
        _next_minute(source)
    t0 = source.now()
    time.sleep(1.5)
    repo.mutate("modify", modified)
    repo.mutate("hide", hidden)
    repo.mutate("delete", deleted)
    time.sleep(1.5)
    if to_the_minute:
        _next_minute(source)
    t1 = source.now()
    # The repository's own windows: [t0, t1] holds exactly the changes,
    # up to t0 - 1 s everything else; together, the whole repository.
    changed = source.list(
        "ListIdentifiers", **{"from": t0.strftime(SECOND), "until": t1.strftime(SECOND)}
    )
    # A repository without deleted records (AtoM, ``deletedRecord=no``)
    # lists only the modified ones: the others are simply gone.
    gone_status = {repo.identifier(i): "deleted" for i in hidden + deleted}
    assert changed.by_status() == {
        **{repo.identifier(i): None for i in modified},
        **(gone_status if repo.keeps_deletions else {}),
    }
    if to_the_minute:
        # The declaration must still be true: a record changed inside a
        # minute is listed from one second after its datestamp.
        probe = [
            h
            for h in changed.headers
            if h.status != "deleted" and 0 < datetime.strptime(h.datestamp, SECOND).second < 59
        ]
        assert probe, "no changed record to prove the window's precision on"
        later = datetime.strptime(probe[0].datestamp, SECOND) + timedelta(seconds=1)
        after = source.list("ListIdentifiers", **{"from": later.strftime(SECOND)})
        assert probe[0].identifier in after.by_status(), "from is now read to the second"
        qual_facts.setdefault("protocol_deviations_met", []).append("window_to_the_minute")
        # The same minute bounds the earlier window below as ``until``: PMB
        # keeps a window's ids for its record cache's duration under a key
        # that holds the minute, not which bound it is. Wait it out.
        time.sleep(2)
    until = (t0 - timedelta(seconds=1)).strftime(SECOND)
    everything = source.list("ListIdentifiers")
    if "until_alone_ignored" in declared:
        # Changed route, written reason: the descriptor declares that this
        # repository drops an ``until`` given alone (CollectiveAccess 2.0.12,
        # OAIPMHService::listResponse). The declaration must still be true,
        # so the suite proves it (the changed records are listed although
        # newer than ``until``), then reads the same window bounded on both
        # sides from Identify's earliestDatestamp. Silene never sends
        # ``until``, so its harvests do not meet the departure.
        alone = source.list("ListIdentifiers", until=until)
        assert set(changed.by_status()) <= set(alone.by_status()), "until is no longer ignored"
        earliest = (
            source.get({"verb": "Identify"}).findtext(f"{OAI}Identify/{OAI}earliestDatestamp") or ""
        )
        qual_facts.setdefault("protocol_deviations_met", []).append("until_alone_ignored")
        earlier = source.list("ListIdentifiers", **{"from": earliest, "until": until})
    else:
        earlier = source.list("ListIdentifiers", until=until)
    overlap = set(earlier.by_status()) & set(changed.by_status())
    if "window_on_any_change" in declared:
        # Changed assertion, written reason: the descriptor declares that
        # this repository selects a window on any change of a record inside
        # it, and stamps a header with one of its changes, not the last one
        # (CollectiveAccess 2.0.12: ``modified:"<range>"`` over the change
        # log, ApplicationChangeLog::getLastChangeTimestampsForIDs grouped
        # by log entry). The declaration must still be true: a record listed
        # in the window of the changes carries a datestamp before it. The
        # earlier window may then hold the changed records too, never
        # another one; Silene's harvest is checked below as for any
        # repository (only the changes, from its last harvest).
        stale = {h.identifier for h in changed.headers if h.datestamp < t0.strftime(SECOND)}
        assert stale, "the datestamps now follow the last change"
        assert overlap <= set(changed.by_status())
        qual_facts.setdefault("protocol_deviations_met", []).append("window_on_any_change")
        qual_facts["stale_datestamps"] = len(stale)
    else:
        assert not overlap
    assert set(earlier.by_status()) | set(changed.by_status()) == set(everything.by_status())
    qual_facts["windows"] = {
        "changed": len(changed.headers),
        "earlier": len(earlier.headers),
        "whole": len(everything.headers),
    }
    # Silene's incremental harvest: from its last harvest (minus a one
    # second overlap), only the changes.
    asked = len(silene.recorder.requests)
    job = silene.synced("incremental")
    window = [p for p in silene.recorder.requests[asked:] if p.get("verb") == "ListRecords"]
    assert window and "from" in window[0], window
    qual_facts["incremental_from"] = window[0]["from"]
    qual_facts["incremental_counters"] = dict(job.counters)
    assert job.counters.get("read") == len(modified)
    if repo.keeps_deletions:
        assert job.counters.get("deleted") == len(hidden) + len(deleted)
    else:
        # Nothing tells an incremental harvest: the records stay until the
        # next full harvest, which withdraws what is absent (I-44).
        assert not job.counters.get("deleted")
        assert {repo.identifier(d) for d in hidden + deleted} <= set(silene.stored())
        job = silene.synced("full")
        qual_facts["withdrawn_at_full_harvest"] = len(hidden) + len(deleted)
    after = silene.stored()
    for did in modified:
        title = after[repo.identifier(did)][1].get("title") or ""
        assert title.endswith("(révisé)"), title
    gone = {before[repo.identifier(did)][0] for did in hidden + deleted}
    assert not {repo.identifier(d) for d in hidden + deleted} & set(after)
    # Served before: a tombstone each, and a deleted header outbound.
    assert gone <= silene.tombstones()
    crawl = Crawl(silene.client, PAGE_SIZE, FACETS, OAI_REPOSITORY)
    for public_id in gone:
        crawl.get(record_path(public_id), expect=(404, 410))
        identifier = f"oai:{OAI_REPOSITORY}:{public_id}"
        root = crawl.oai(
            {"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier}
        )
        header = root.find(f"{OAI}GetRecord/{OAI}record/{OAI}header")
        assert header is not None and header.get("status") == "deleted"
    # The source shows the hidden records again: they come back.
    repo.mutate("show", hidden)
    job = silene.synced("incremental")
    assert job.counters.get("read") == len(hidden)
    back = silene.stored()
    for did in hidden:
        public_id = back[repo.identifier(did)][0]
        assert silene.client.get(record_path(public_id)).status_code == 200
    assert leaks(repo.tokens, [("store", silene.dump())]) == []


def _next_minute(source: Source) -> None:
    """Wait for the repository's clock to start a new minute (one second in)."""
    time.sleep(61 - source.now().second)


def test_a_record_hidden_before_it_was_served_leaves_no_trace(
    silene: Silene, repo: Repository, source: Source, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    # Harvested while the publication is closed: nothing was served.
    _use(_config(repo, "unpublished"))
    silene.synced("full")
    hidden, deleted = repo.take(2), repo.take(1)
    time.sleep(1.5)
    repo.mutate("hide", hidden)
    repo.mutate("delete", deleted)
    asked = len(silene.recorder.requests)
    job = silene.synced("incremental")
    identifiers = {repo.identifier(i) for i in hidden + deleted}
    # Silene reads what the repository lists live in its window, no more:
    # the withdrawn records arrive deleted. (After the previous test, Koha
    # may still list there the records it showed again.)
    [first] = [
        p
        for p in silene.recorder.requests[asked:]
        if p.get("verb") == "ListRecords" and "from" in p
    ]
    window = source.list("ListIdentifiers", **{"from": first["from"]}).by_status()
    live = sorted(i for i, status in window.items() if status != "deleted")
    qual_facts["never_served_window_live"] = live
    assert not identifiers & set(live)
    assert job.counters.get("read") == len(live)
    if repo.keeps_deletions:
        assert {i for i, status in window.items() if status == "deleted"} >= identifiers
        assert job.counters.get("deleted") == len(window) - len(live)
    else:
        # Absent from the window: the next full harvest withdraws them (I-44).
        assert not identifiers & set(window)
        assert not job.counters.get("deleted")
        silene.synced("full")
    assert not identifiers & set(silene.stored())
    assert silene.tombstones() == set()
    dump = silene.dump()
    assert not [i for i in identifiers if _identifier_in(i, dump)]
    qual_facts["never_served_withdrawn"] = len(identifiers)


def test_every_answer_was_valid(repo: Repository, qual_facts: dict[str, Any]) -> None:
    """The schema check ran on every answer above; what it met is reported."""
    assert ANSWERS.get("ListRecords", 0) > 0 and ANSWERS.get("ListIdentifiers", 0) > 0
    qual_facts["answers_validated"] = dict(sorted(ANSWERS.items()))
    qual_facts["xsd_deviations_met"] = {k: sorted(v) for k, v in sorted(DEVIATIONS.items())}
    qual_facts["metadata_not_schema_checked"] = dict(sorted(UNCHECKED.items()))
    qual_facts["certifies"] = {
        "entry": "oai-pmh",
        "line": "2.0",
        "server": repo.name,
        "format": PREFIX,
    }
