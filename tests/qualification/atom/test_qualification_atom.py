"""Lot L5-g: the AtoM profile, qualified on a real AtoM (decisions D-5, I-43, I-44).

Runs against the instance ``scripts/qualification/atom/atom.sh install``
starts (AtoM 2.10.2 by its own development compose file, at its tag),
populated with the AtoM projection of ``silene-synthetic-v1``. Silene
reads it as the AtoM profile does: an ``atom`` source, its OAI-PMH
provider at ``/;oai``, Dublin Core, the sets as collections, the
registry's mapping profile (``oai-dc-v1``), harvested into Silene's own
store and served by the real public routes:

* detection confirms AtoM with the installed version, from the site's
  address and from the OAI-PMH one, by two proofs of one origin:
  ``Identify`` on ``/;oai`` and the version the EAD export of a public
  description names (I-43); the profile's level and its generic
  fallback's are measured;
* a full synchronisation stores exactly the descriptions AtoM serves, in
  their sets, with the dataset's titles; drafts, the private fonds and
  the non-communicable descriptions never reach the store; no hierarchy
  is kept (AtoM's Dublin Core carries none);
* a draft is never served, by a direct ``GetRecord`` either, and neither
  is a non-communicable description;
* no canary reaches a public surface (headers included) or the store;
* absence alone withdraws nothing: a description missing from the lists
  is asked again by ``GetRecord`` first; an error then stops the run;
* changed at the source by the harness (``mutate``, never by Silene): a
  description published then put back in draft stays until the next full
  synchronisation (AtoM lists no deletion, I-44), which withdraws it; a
  description deleted at the source is withdrawn (TST-16). Each withdrawn
  description that was served leaves a tombstone.

The changes need ``SILENE_QUAL_DESTRUCTIVE=1`` (a throwaway instance);
without it they are skipped and the report says the run qualifies
nothing. ``atom.sh mutate`` keeps the descriptor current, so the generic
suite run after this one starts from what AtoM serves then.

Environment (``instance.env``): ``SILENE_QUAL_ATOM_SITE_URL``,
``SILENE_QUAL_ATOM_OAI_URL``, ``SILENE_QUAL_ATOM_VERSION``,
``SILENE_QUAL_OAI_REPOSITORY`` (the descriptor: cases, canaries, sets,
titles, ``mutate``), ``SILENE_QUAL_DESTRUCTIVE``, ``SILENE_QUAL_REPORT``.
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
from app.sync import atom, koha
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

SITE_URL = env_str("QUAL_ATOM_SITE_URL")
OAI_URL = env_str("QUAL_ATOM_OAI_URL")
VERSION = env_str("QUAL_ATOM_VERSION")
DESCRIPTOR = env_str("QUAL_OAI_REPOSITORY")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(
        not (OAI_URL and DESCRIPTOR),
        reason="needs an AtoM instance (SILENE_QUAL_ATOM_OAI_URL, SILENE_QUAL_OAI_REPOSITORY)",
    ),
]

OAI = "{http://www.openarchives.org/OAI/2.0/}"
PREFIX = "oai_dc"
PAGE_SIZE = 50
FACETS = ("type", "language", "subject")
OAI_REPOSITORY = "qualification.silene.example"
EVIDENCE = (
    "AtoM OAI-PMH provider read anonymously by Silene in Dublin Core, its version proven "
    "before each synchronisation (qualification harness, I-43)"
)
NO_SET_COLLECTION = "sans-ensemble"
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
        assert self.data.get("software") == "AtoM", self.data.get("software")
        assert self.data.get("deleted_record") == "no"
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
        """Dataset ids AtoM must serve now."""
        return (set(self.data["public"]) | set(self.data["hidden"])) - (
            self.hidden_now | self.deleted_now
        )

    def withheld(self) -> set[str]:
        return set(self.data["identifiers"]) - self.served()

    def take(self) -> str:
        """A plain public description no test has changed yet."""
        free = [i for i in self.data["mutable"] if i not in self.used and i in self.served()]
        assert free, "the descriptor offers no description left to change"
        self.used.add(free[-1])  # from the end: the generic suite takes from the start
        return free[-1]

    def mutate(self, action: str, dataset_id: str) -> None:
        """The harness changes AtoM (never Silene)."""
        done = subprocess.run(
            [*self.data["mutate"], action],
            input=f"{dataset_id}\n",
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        assert done.returncode == 0, (action, done.stdout[-2000:], done.stderr[-2000:])
        if action == "hide":
            self.hidden_now.add(dataset_id)
        elif action == "show":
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
        pytest.skip("changes AtoM: needs SILENE_QUAL_DESTRUCTIVE=1")


class Source:
    """AtoM's OAI-PMH provider read directly: the independent harvester (spec §15.1)."""

    def __init__(self) -> None:
        self.client = httpx.Client(timeout=60.0, follow_redirects=False)

    def get(self, params: dict[str, str]) -> ET.Element:
        resp = self.client.get(OAI_URL, params=params)
        assert resp.status_code == 200, (params, resp.status_code)
        return ET.fromstring(resp.content)

    def headers(self, verb: str = "ListRecords") -> dict[str, tuple[str | None, list[str]]]:
        """``identifier -> (status, sets)`` of every page of ``verb``."""
        params = {"verb": verb, "metadataPrefix": PREFIX}
        out: dict[str, tuple[str | None, list[str]]] = {}
        for _ in range(1000):
            root = self.get(params)
            error = root.find(f"{OAI}error")
            if error is not None:
                assert error.get("code") == "noRecordsMatch", ET.tostring(error)
                return out
            listing = root.find(f"{OAI}{verb}")
            assert listing is not None
            for header in listing.iter(f"{OAI}header"):
                identifier = header.findtext(f"{OAI}identifier") or ""
                sets = [s.text or "" for s in header.findall(f"{OAI}setSpec")]
                out[identifier] = (header.get("status"), sets)
            token = listing.findtext(f"{OAI}resumptionToken")
            if not (token or "").strip():
                return out
            params = {"verb": verb, "resumptionToken": (token or "").strip()}
        raise AssertionError("endless resumption")

    def record(self, identifier: str) -> str:
        """``served``, or the OAI error code AtoM answers for ``identifier``."""
        root = self.get({"verb": "GetRecord", "metadataPrefix": PREFIX, "identifier": identifier})
        error = root.find(f"{OAI}error")
        if error is not None:
            return str(error.get("code"))
        header = root.find(f"{OAI}GetRecord/{OAI}record/{OAI}header")
        assert header is not None, ET.tostring(root)[:500]
        return "deleted" if header.get("status") == "deleted" else "served"

    def close(self) -> None:
        self.client.close()


@pytest.fixture
def source() -> Iterator[Source]:
    src = Source()
    yield src
    src.close()


_RECORD = re.compile(r"<record>.*?</record>", re.DOTALL)


class Recorder(httpx.BaseTransport):
    """What Silene asked AtoM; on demand, a list that skips records or a failing GetRecord."""

    def __init__(self) -> None:
        self.inner = httpx.HTTPTransport()
        self.requests: list[tuple[str, dict[str, str]]] = []
        # Identifiers cut out of every ListRecords page (a page that
        # shifted while it was read), and a GetRecord that answers 500.
        self.skip_in_lists: set[str] = set()
        self.fail_get_record = False

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.requests.append((request.url.path, params))
        if self.fail_get_record and params.get("verb") == "GetRecord":
            return httpx.Response(500, text="Internal Server Error", request=request)
        resp = self.inner.handle_request(request)
        body = resp.read()
        resp.close()
        if self.skip_in_lists and params.get("verb") == "ListRecords":
            text = body.decode("utf-8")

            def keep(match: re.Match[str]) -> str:
                block = match.group(0)
                cut = any(f"<identifier>{i}</identifier>" in block for i in self.skip_in_lists)
                return "" if cut else block

            body = _RECORD.sub(keep, text).encode("utf-8")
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
# Silene, in mirror mode, publishing AtoM through its profile
# ---------------------------------------------------------------------------


def _slug(spec: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "-", spec)[:64].strip("-") or "ensemble"


def _config(instance: Instance, status: str = "public") -> AppConfig:
    profile_id, profile = mapping_profile("atom")
    assert profile_id == "oai-dc-v1", profile_id
    # The sets are the collections (L5-g), and one for the records in none.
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
    # Declared as the admin API declares it: the site's address in, the
    # OAI-PMH address stored.
    src = container.store.add_import_source(
        label=str(instance.data["name"]),
        kind="atom",
        url=atom.oai_url(SITE_URL or OAI_URL),
        metadata_prefix="oai_dc",
    )
    params = pull_params(src)
    # ``address_scope`` added by L8-p (decision I-60): the declared perimeter
    # of the source's host goes with its parameters; ``auto`` here.
    assert params == {
        "url": OAI_URL,
        "connector": "atom",
        "set_spec": None,
        "address_scope": "auto",
    }
    recorder = Recorder()

    def client_factory() -> httpx.Client:
        return httpx.Client(transport=recorder, timeout=60.0, follow_redirects=False)

    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    executor.register(
        "mirror_sync",
        lambda job: MirrorSyncTask(
            job, store=store, config=lambda: container.config, client_factory=client_factory
        ),
    )
    stack = contextlib.ExitStack()
    client = stack.enter_context(one_loop_client(_app()))
    site = Silene(store, executor, f"source-{src.id}", client, recorder, params)
    with stack:
        yield site
    store.close()
    recorder.close()


def _crawl(site: Silene, instance: Instance) -> Crawl:
    probes = ("silenecanary", "silenec", "note", "réserv", "reserv", "fonds", "archiv")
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


def _asked_again(site: Silene, since: int) -> set[str]:
    """Identifiers Silene asked AtoM for by ``GetRecord`` since request ``since``."""
    return {p["identifier"] for p in site.recorder.asked(since) if p.get("verb") == "GetRecord"}


# ---------------------------------------------------------------------------
# The tests (in this order: the last ones change AtoM)
# ---------------------------------------------------------------------------


def test_atom_is_confirmed_at_its_installed_version(qual_facts: dict[str, Any]) -> None:
    assert VERSION
    found: dict[str, Any] = {}
    for name, url in (("site", SITE_URL), ("oai", OAI_URL)):
        result = detect(url)
        [candidate] = [c for c in result.candidates if c.product == "atom"]
        signatures = {e.signature: e.path for e in candidate.evidence}
        found[name] = {
            "class": candidate.detection_class,
            "version": candidate.version,
            "evidence": signatures,
            "requests": result.requests_made,
        }
        # Two proofs of one origin (I-43): Identify on AtoM's path (the
        # structure) and its EAD export (the version), never one alone.
        assert candidate.detection_class == "confirmed", found[name]
        assert candidate.version == VERSION, found[name]
        assert set(signatures) == {"atom_oai_identify", "atom_ead_version"}, signatures
        # Evidence paths are relative to the URL given: from the site, the
        # registry's interface path; from /;oai itself, the query alone.
        identify = "/;oai?verb=Identify" if name == "site" else "?verb=Identify"
        assert signatures["atom_oai_identify"].startswith(identify), signatures
        assert re.fullmatch(r"/[a-z0-9-]+;ead\?sf_format=xml", signatures["atom_ead_version"])
    qual_facts["detection"] = found
    qual_facts["version_proof"] = (
        "Identify on /;oai (structure) and <profiledesc><creation> of the EAD 2002 export "
        "of a published description named by the first ListRecords page (version)"
    )
    entry = load_registry()["atom"]
    with httpx.Client(timeout=60.0, follow_redirects=False) as client:
        profile = atom.assess(OAI_URL, client=client)
        generic = koha.assess("oaipmh", OAI_URL, client=client)
    qual_facts["levels"] = {
        "atom": {"level": profile.level, "reasons": list(profile.reasons)},
        "oai-pmh": {"level": generic.level, "reasons": list(generic.reasons)},
    }
    tested = entry.qualification.tested_line(VERSION, None)
    certified = entry.qualification.status == "certified" and tested is not None
    # A on a certified, tested line; C while the profile is experimental
    # (before this suite's first green run is recorded).
    assert profile.level == ("A" if certified else "C"), profile.reasons
    assert generic.level == "B", generic.reasons


def test_a_full_synchronisation_stores_exactly_what_atom_serves(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    started = time.monotonic()
    job = silene.synced("full")
    qual_facts["full_seconds"] = round(time.monotonic() - started, 2)
    qual_facts["full_counters"] = dict(job.counters)
    asked = silene.recorder.asked()
    harvest = [p for p in asked if p.get("verb") == "ListRecords" and "resumptionToken" not in p]
    # The detection's own first page, then the harvest: Dublin Core, every set.
    assert harvest and all(p.get("metadataPrefix") == PREFIX for p in harvest), harvest
    assert all("set" not in p for p in harvest), harvest
    tokens = [p["resumptionToken"] for p in asked if "resumptionToken" in p]
    assert tokens and len(tokens) == len(set(tokens))
    qual_facts["pages"] = len(tokens) + 1
    listing = source.headers()
    served = {i for i, (status, _s) in listing.items() if status != "deleted"}
    dataset = instance.dataset()
    assert served & dataset == instance.identifiers(instance.served())
    assert not instance.identifiers(instance.withheld()) & set(listing)
    stored = silene.stored()
    quarantined = silene.quarantined()
    assert not set(quarantined) & dataset, quarantined
    assert set(stored) | set(quarantined) == served
    # Nothing was absent: no description was asked again.
    assert not _asked_again(silene, 0)
    qual_facts["records_outside_the_dataset"] = len(served - dataset)
    qual_facts["quarantined_outside_the_dataset"] = sorted(set(quarantined.values()))
    # Each description in the collection of its set (its collection root).
    in_collections = silene.collections()
    for did in instance.served():
        identifier = instance.identifier(did)
        sets = {_slug(s) for s, ids in instance.data["sets"].items() if did in ids}
        assert in_collections[identifier] == (sets or {NO_SET_COLLECTION}), did
        assert {_slug(s) for s in listing[identifier][1]} == in_collections[identifier]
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
    # The hierarchy: AtoM's Dublin Core names no parent (the set is the
    # collection root only), so none is kept (spec V1 §2.2).
    assert not any("parent" in record for _p, record in stored.values())
    qual_facts["hierarchy_in_oai_dc"] = False
    # What AtoM withholds leaves no trace.
    assert silene.tombstones() == set()
    dump = silene.dump()
    assert not [i for i in instance.identifiers(instance.withheld()) if _identifier_in(i, dump)]
    assert leaks(instance.tokens, [("store", dump)]) == []


def test_a_draft_is_never_served_even_by_a_direct_get_record(
    instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    non_communicable = set(instance.data["identifiers_only"])
    answers: dict[str, dict[str, str]] = {}
    # Drafts (the private fonds' included), non-communicable descriptions
    # and, after the changes of the generic suite, deleted ones.
    for did in sorted(instance.withheld()):
        case = "non_communicable" if did in non_communicable else "draft"
        answer = source.record(instance.identifier(did))
        answers.setdefault(case, {})[did] = answer
        assert answer == "idDoesNotExist", (did, case, answer)
    qual_facts["get_record_of_withheld"] = {
        case: sorted(set(found.values())) for case, found in answers.items()
    }
    qual_facts["withheld_asked"] = {case: len(found) for case, found in answers.items()}
    assert answers.get("draft") and answers.get("non_communicable")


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
    for identifier in instance.identifiers(instance.withheld()):
        assert not _identifier_in(identifier, everything)
    assert leaks(instance.tokens, [("store", silene.dump())]) == []


def test_absence_alone_withdraws_nothing(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    silene.synced("full")
    before = silene.stored()
    # A page that shifted while it was read: two served descriptions are
    # missing from the lists. AtoM is asked again for each, still serves
    # them: they stay, and nothing is withdrawn.
    missing = sorted(instance.identifiers(sorted(instance.served())[:2]))
    silene.recorder.skip_in_lists = set(missing)
    since = len(silene.recorder.requests)
    try:
        job = silene.synced("full")
    finally:
        silene.recorder.skip_in_lists = set()
    assert _asked_again(silene, since) == set(missing)
    assert set(silene.stored()) == set(before)
    assert silene.tombstones() == set()
    assert not job.counters.get("deleted")
    # An error when asking again stops the run: nothing is withdrawn.
    silene.recorder.skip_in_lists = set(missing)
    silene.recorder.fail_get_record = True
    try:
        failed = silene.sync("full")
    finally:
        silene.recorder.skip_in_lists = set()
        silene.recorder.fail_get_record = False
    assert failed.state == "failed", failed.state
    assert set(silene.stored()) == set(before)
    assert silene.tombstones() == set()
    qual_facts["absence_check"] = {
        "asked_again": len(missing),
        "error_stops_the_run": failed.error_code,
    }


def test_a_description_put_back_in_draft_is_withdrawn_at_the_next_full_sync(
    silene: Silene, instance: Instance, source: Source, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    silene.synced("full")
    before = silene.stored()
    did = instance.take()
    identifier = instance.identifier(did)
    assert identifier in before
    time.sleep(1.5)
    instance.mutate("hide", did)  # published -> draft, through AtoM's model
    assert source.record(identifier) == "idDoesNotExist"
    # AtoM lists no deletion (deletedRecord=no): the incremental reads its
    # window and cannot see the draft; it stays until the full run (I-44).
    incremental = silene.synced("incremental")
    kept_by_incremental = identifier in silene.stored()
    since = len(silene.recorder.requests)
    full = silene.synced("full")
    assert identifier in _asked_again(silene, since)  # asked again before withdrawal
    _withdrawn(silene, before, identifier)
    qual_facts["draft_after_publication"] = {
        "record": did,
        "kept_by_the_incremental": kept_by_incremental,
        "incremental_counters": dict(incremental.counters),
        "full_counters": dict(full.counters),
        "delay": "next full synchronisation, at most visibility_max_age_hours (24 h, I-44)",
    }
    assert kept_by_incremental
    # Published again: the incremental takes it back.
    time.sleep(1.5)
    instance.mutate("show", did)
    back = silene.synced("incremental")
    assert int(back.counters.get("read") or 0) >= 1
    assert identifier in silene.stored()
    public_id = silene.stored()[identifier][0]
    assert silene.client.get(record_path(public_id)).status_code == 200
    assert leaks(instance.tokens, [("store", silene.dump())]) == []


def test_tst16_a_description_deleted_at_the_source_is_withdrawn(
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
    assert source.record(identifier) == "idDoesNotExist"
    since = len(silene.recorder.requests)
    job = silene.synced("full")
    assert identifier in _asked_again(silene, since)
    qual_facts["tst16"] = {"record": did, "counters": dict(job.counters)}
    _withdrawn(silene, before, identifier)
    assert leaks(instance.tokens, [("store", silene.dump())]) == []
