"""Lot L4-e: qualification of the Omeka S profile on the real software (decision D-5).

Runs against an Omeka S instance installed from its official archive and
populated with ``silene-synthetic-v1`` by ``scripts/qualification/omeka_s``.
Silene reads it anonymously, synchronises it into its own store
(``backend.type: mirror``) and serves the real public routes from it,
through FastAPI's test client:

* detection confirms Omeka S at the pinned version;
* a full synchronisation stores exactly the items the dataset makes public,
  with their public titles;
* every public surface, crawled exhaustively, holds none of the dataset's
  canaries, nor ``SILENECANARY`` at all (TST-07, TST-21); neither does the
  store;
* items made private at the source leave every surface after a full run,
  with an OAI deletion, and come back once public again (TST-08);
* items deleted at the source leave the same way (TST-16, destructive);
* a paused run resumes at its checkpoint.

The API key in ``credentials.json`` serves this harness only, to change
visibility or delete at the source: Silene never holds it.

Environment (``instance.env`` of the instance, plus the workflow's):

* ``SILENE_QUAL_OMEKA_URL``: the instance; the module is skipped without it;
* ``SILENE_QUAL_OMEKA_VERSION``: the version installed (detection must say it);
* ``SILENE_QUAL_OMEKA_CREDENTIALS``: ``credentials.json`` (bootstrap key);
* ``SILENE_QUAL_DATASET``: ``silene-synthetic-v1.json``;
* ``SILENE_QUAL_OMEKA_IDS``: ``omeka-ids.json`` written by ``populate.py``
  (dataset id -> Omeka ``o:id``); TST-16 rewrites it after re-creating
  the deleted items;
* ``SILENE_QUAL_REPORT``: where to write the JSON report (``conftest.py``);
* ``SILENE_QUAL_DESTRUCTIVE=1``: run TST-16, which deletes items at the
  source and re-creates them (new ``o:id``).
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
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
from app.sync.task import MirrorSyncTask
from tests._publication import published

URL = env_str("QUAL_OMEKA_URL").rstrip("/")
VERSION = env_str("QUAL_OMEKA_VERSION")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(not URL, reason="needs an Omeka S instance (SILENE_QUAL_OMEKA_URL)"),
]

REPO_ROOT = Path(__file__).resolve().parents[3]
CANARY_PREFIX = "SILENECANARY"
OAI = "{http://www.openarchives.org/OAI/2.0/}"
OAI_REPOSITORY = "qualification.silene.example"
PAGE_SIZE = 50
FACETS = ("type", "language", "subject")
EVIDENCE = "Omeka S REST API read anonymously (public resources only)"

# Every field the mapping profile proposes, approved for display; the
# usual uses on the ones that take them. ``dcterms:provenance`` (the
# dataset's non-approved ``internal_note``) is not in the profile at all.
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
    "collection": {"display": True},
    "timestamps": {"display": True},
}


# ---------------------------------------------------------------------------
# The dataset and the instance
# ---------------------------------------------------------------------------


def _path(name: str) -> Path:
    value = env_str(name)
    if not value:
        pytest.fail(f"SILENE_{name} is not set")
    path = Path(value)
    if not path.is_file():
        pytest.fail(f"SILENE_{name}: {path} does not exist")
    return path


@dataclass
class Dataset:
    data: dict[str, Any]
    ids: dict[str, Any]

    @property
    def records(self) -> list[dict[str, Any]]:
        return list(self.data["records"])

    @property
    def canaries(self) -> list[dict[str, str]]:
        return list(self.data["canaries"])

    def oid(self, record_id: str) -> str:
        return str(self.ids["items"][record_id])

    def with_role(self, role: str) -> list[dict[str, Any]]:
        return [r for r in self.records if role in r["roles"]]

    def public_ids(self) -> set[str]:
        """Silene's public ids (the Omeka ``o:id``) of the items the dataset makes public."""
        return {self.oid(r["id"]) for r in self.records if r["public"]}

    def titles(self) -> dict[str, str | None]:
        return {self.oid(r["id"]): r["title"] for r in self.records if r["public"]}


def _load_dataset() -> Dataset:
    data = json.loads(_path("QUAL_DATASET").read_text("utf-8"))
    ids = json.loads(_path("QUAL_OMEKA_IDS").read_text("utf-8"))
    assert ids["fingerprint_sha256"] == data["fingerprint_sha256"], (
        "omeka-ids.json was written for another dataset"
    )
    return Dataset(data, ids)


@pytest.fixture
def dataset() -> Dataset:
    # Read for each test: TST-16 re-creates items under new ids.
    return _load_dataset()


class OmekaAdmin:
    """The harness's own writes at the source, with the bootstrap key (never Silene's)."""

    def __init__(self) -> None:
        credentials = json.loads(_path("QUAL_OMEKA_CREDENTIALS").read_text("utf-8"))
        self.identity = str(credentials["key_identity"])
        self.credential = str(credentials["key_credential"])
        self.http = httpx.Client(base_url=URL + "/api/", timeout=60.0)

    def _auth(self) -> dict[str, str]:
        return {"key_identity": self.identity, "key_credential": self.credential}

    def item(self, oid: str) -> dict[str, Any]:
        resp = self.http.get(f"items/{oid}", params=self._auth())
        resp.raise_for_status()
        found: dict[str, Any] = resp.json()
        return found

    def set_public(self, oid: str, public: bool) -> None:
        # A partial update (PATCH) changes the keys it carries only, as
        # populate.py sets o:primary_media.
        resp = self.http.patch(f"items/{oid}", params=self._auth(), json={"o:is_public": public})
        assert resp.status_code == 200, resp.text
        assert resp.json()["o:is_public"] is public

    def delete(self, oid: str) -> None:
        resp = self.http.delete(f"items/{oid}", params=self._auth())
        if resp.status_code in {200, 204}:
            return
        # Omeka S 4.1.1 deletes an item that has media, then fails to render
        # the deleted resource in its answer (500, Doctrine "Binding entities
        # to query parameters only allowed for entities that have an
        # identifier"). What counts is that the item is gone.
        gone = self.http.get(f"items/{oid}", params=self._auth())
        assert gone.status_code == 404, (resp.status_code, resp.text[:500])

    def close(self) -> None:
        self.http.close()


def _anonymous_status(oid: str) -> int:
    with httpx.Client(timeout=30.0) as http:
        return http.get(f"{URL}/api/items/{oid}").status_code


def _anonymous_total() -> int:
    with httpx.Client(timeout=30.0) as http:
        resp = http.get(f"{URL}/api/items", params={"per_page": "1"})
        resp.raise_for_status()
        return int(resp.headers["Omeka-S-Total-Results"])


def _anonymous_source() -> list[tuple[str, str]]:
    """Every page of the anonymous ``items`` and ``item_sets`` lists, as Silene reads them."""
    pages: list[tuple[str, str]] = []
    with httpx.Client(timeout=60.0) as http:
        for path in ("items", "item_sets"):
            page = 1
            while True:
                resp = http.get(f"{URL}/api/{path}", params={"page": page, "per_page": 100})
                resp.raise_for_status()
                if not resp.json():
                    break
                pages.append((str(resp.request.url), resp.text))
                page += 1
    return pages


def _stable(item: dict[str, Any]) -> dict[str, Any]:
    """An item without what a visibility round trip moves."""
    return {k: v for k, v in item.items() if k not in {"o:modified", "o:is_public"}}


@pytest.fixture
def omeka_admin() -> Iterator[OmekaAdmin]:
    admin = OmekaAdmin()
    yield admin
    admin.close()


# ---------------------------------------------------------------------------
# Silene, in mirror mode, publishing the Omeka S source
# ---------------------------------------------------------------------------


def _config() -> AppConfig:
    profile = load_mapping_profile("omeka-s-dcterms-v1")
    cfg = published(
        {
            "backend": {"type": "mirror"},
            "mapping": {
                name: rule.model_dump(mode="json", exclude_none=True)
                for name, rule in profile.items()
            },
            "security_profile": "qualification",
            "profiles": {
                "qualification": {
                    "allow_empty_query": True,
                    "page_size_max": PAGE_SIZE,
                    "max_facets": len(FACETS),
                    "max_buckets_per_facet": 200,
                    "max_depth": 2000,
                }
            },
            "oai": {
                "enabled": True,
                "repository_identifier": OAI_REPOSITORY,
                "admin_email": "oai@qualification.silene.example",
            },
        },
        scope={"visibility": {"strategy": "verified_public_surface", "evidence": EVIDENCE}},
        fields=FIELDS,
        anonymous_capabilities=["search", "csv", "oai"],
    )
    # Validated against the mapping it was given: the profile, unchanged.
    assert set(cfg.mapping) == set(profile)
    return cfg


@dataclass
class Silene:
    store: MirrorStore
    executor: JobExecutor
    source_id: str
    client: TestClient
    client_factory: Callable[[], httpx.Client] | None = None

    def sync(self) -> Job:
        job = self.executor.submit(
            "mirror_sync", self.source_id, {"mode": "full", "url": URL, "connector": "omeka_s"}
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def synced(self) -> Job:
        job = self.sync()
        assert job.state == "activated", (job.state, job.error_code, job.errors)
        return job

    def stored(self) -> dict[str, str]:
        """``public_id -> record_json`` of the active generations."""
        rows = self.store.reader().execute(
            "SELECT d.public_id, d.record_json FROM documents d "
            "JOIN active_generation a ON a.gen_id = d.gen_id AND a.source_id = d.source_id"
        )
        return {str(r[0]): str(r[1]) for r in rows}

    def dump(self) -> str:
        """Everything the store's database holds, as SQL text."""
        return "\n".join(self.store.reader().iterdump())


@pytest.fixture
def silene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Silene]:
    from app import oai_provider

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    previous = container.config
    cfg = _config()
    cfg.auth = previous.auth
    cfg.storage = previous.storage
    container.config = cfg
    container.policy = QueryPolicyEngine(cfg)
    container.mapper = SchemaMapper(cfg)
    # The crawl sends thousands of requests from one address.
    container.rate_limiter = InMemoryRateLimiter(max_requests=10**9, window_seconds=60)
    container.adapter = build_adapter(cfg)
    # An OAI list stops at the start of the current second: what a test
    # just synchronised is listed at once.
    monkeypatch.setattr(
        oai_provider, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(seconds=2)
    )
    store = container.mirror_store
    source = container.store.add_import_source(label="Omeka S", kind="omeka_s", url=URL)
    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    site = Silene(store, executor, f"source-{source.id}", TestClient(_app()))
    executor.register(
        "mirror_sync",
        lambda job: MirrorSyncTask(
            job,
            store=store,
            config=lambda: container.config,
            client_factory=site.client_factory,
        ),
    )
    yield site
    store.close()


def _app() -> Any:
    from app.main import app

    return app


# ---------------------------------------------------------------------------
# The crawl: every public surface, exhaustively
# ---------------------------------------------------------------------------


@dataclass
class Crawl:
    client: TestClient
    bodies: list[tuple[str, str]] = field(default_factory=list)
    search_ids: list[str] = field(default_factory=list)
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    oai_headers: dict[str, str | None] = field(default_factory=dict)
    statuses: dict[str, int] = field(default_factory=dict)
    oai_pages: int = 0
    suggestions: int = 0
    facet_buckets: dict[str, int] = field(default_factory=dict)

    def get(
        self,
        path: str,
        params: dict[str, Any] | list[tuple[str, str]] | None = None,
        headers: dict[str, str] | None = None,
        expect: tuple[int, ...] = (200,),
    ) -> httpx.Response:
        resp = self.client.get(path, params=params, headers=headers)
        url = str(resp.request.url)
        shown = "\n".join(f"{k}: {v}" for k, v in resp.headers.items()) + "\n" + resp.text
        # A probe for a canary may be echoed back (``q`` of /v1/suggest):
        # what the caller sent is not a leak, anything else is.
        pairs = params.items() if isinstance(params, dict) else params or []
        for _name, value in pairs:
            if CANARY_PREFIX.lower() in str(value).lower():
                shown = re.sub(re.escape(str(value)), "", shown, flags=re.IGNORECASE)
        self.bodies.append((url, shown))
        self.statuses[url] = resp.status_code
        assert resp.status_code in expect, (url, resp.status_code, resp.text[:500])
        return resp

    # -- JSON API ------------------------------------------------------------

    def search_all(self, extra: list[tuple[str, str]], fmt: str = "json") -> list[str]:
        """Every page of a search; the ids listed (JSON)."""
        ids: list[str] = []
        page, pages = 1, 1
        while page <= pages:
            params = [("page", str(page)), ("page_size", str(PAGE_SIZE)), *extra]
            if fmt != "json":
                params.append(("format", fmt))
            resp = self.get("/v1/search", params)
            if fmt == "csv":
                # No total in a CSV: as many pages as the JSON listing had.
                pages = max(1, math.ceil(len(self.search_ids) / PAGE_SIZE))
            else:
                body = resp.json()
                pages = max(1, math.ceil(int(body["total"]) / PAGE_SIZE))
                if fmt == "json":
                    ids.extend(str(r["id"]) for r in body["results"])
            page += 1
        return ids

    def api(self, suggest_extra: tuple[str, ...] = ()) -> None:
        for path in ("/v1/livez", "/v1/readyz", "/v1/collections", "/v1/schema"):
            self.get(path)
        self.get("/v1/auth/whoami")
        facets = [("facet", f) for f in FACETS]
        self.search_ids = self.search_all(facets)
        self.search_all(facets, fmt="jsonld")
        self.search_all([], fmt="csv")
        for sort in ("title_asc", "title_desc"):
            self.search_all([("sort", sort)])
        buckets = self.get("/v1/facets", facets).json()["facets"]
        for name in FACETS:
            self.facet_buckets[name] = len(buckets.get(name, {}))
            for value in buckets.get(name, {}):
                self.search_all([(name, str(value))])
        for rid in self.search_ids:
            self.records[rid] = self.get(f"/v1/records/{rid}").json()
            self.get(f"/v1/records/{rid}", headers={"Accept": "application/ld+json"})
            # No IIIF link in the profile: the redirect has nowhere to go.
            self.get(f"/v1/manifest/{rid}", expect=(404,))
        self.suggest_all(suggest_extra)

    def suggest_all(self, extra: tuple[str, ...]) -> None:
        prefixes: set[str] = set(extra)
        for record in self.records.values():
            for word in str(record.get("title") or "").split():
                word = word.lower()
                for n in range(1, min(4, len(word)) + 1):
                    prefixes.add(word[:n])
                prefixes.add(word)
        for prefix in sorted(prefixes):
            found = self.get("/v1/suggest", {"q": prefix, "limit": "25"}).json()
            self.suggestions += len(found["suggestions"])

    # -- OAI-PMH -------------------------------------------------------------

    def oai(self, params: dict[str, str]) -> ET.Element:
        resp = self.get("/v1/oai", params)
        return ET.fromstring(resp.text)

    def oai_list(self, verb: str, params: dict[str, str]) -> list[tuple[str, str | None]]:
        """Every page of a list, following resumption tokens."""
        found: list[tuple[str, str | None]] = []
        root = self.oai({"verb": verb, **params})
        pages = 0
        while True:
            pages += 1
            self.oai_pages += 1
            assert pages < 1000, "endless resumption"
            error = root.find(f"{OAI}error")
            if error is not None:
                assert error.get("code") == "noRecordsMatch", error.get("code")
                return found
            listing = root.find(f"{OAI}{verb}")
            assert listing is not None
            for header in listing.iter(f"{OAI}header"):
                identifier = header.findtext(f"{OAI}identifier") or ""
                found.append((identifier, header.get("status")))
            token = listing.find(f"{OAI}resumptionToken")
            if token is None or not (token.text or "").strip():
                return found
            root = self.oai({"verb": verb, "resumptionToken": (token.text or "").strip()})

    def oai_all(self) -> None:
        self.oai({"verb": "Identify"})
        self.oai({"verb": "ListMetadataFormats"})
        sets = self.oai({"verb": "ListSets"})
        specs = [s.findtext(f"{OAI}setSpec") or "" for s in sets.iter(f"{OAI}set")]
        prefixes = [
            p.findtext(f"{OAI}metadataPrefix") or ""
            for p in self.oai({"verb": "ListMetadataFormats"}).iter(f"{OAI}metadataFormat")
        ]
        assert prefixes == ["oai_dc"]
        listed = self.oai_list("ListRecords", {"metadataPrefix": "oai_dc"})
        identifiers = self.oai_list("ListIdentifiers", {"metadataPrefix": "oai_dc"})
        assert sorted(listed, key=str) == sorted(identifiers, key=str)
        for spec in specs:
            self.oai_list("ListRecords", {"metadataPrefix": "oai_dc", "set": spec})
            self.oai_list("ListIdentifiers", {"metadataPrefix": "oai_dc", "set": spec})
        for identifier, status in identifiers:
            local = identifier.rsplit(":", 1)[-1]
            assert local not in self.oai_headers, f"{identifier} listed twice"
            self.oai_headers[local] = status
            root = self.oai(
                {"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier}
            )
            got = root.find(f"{OAI}GetRecord/{OAI}record/{OAI}header")
            assert got is not None and got.get("status") == status
        if identifiers:
            self.oai({"verb": "ListMetadataFormats", "identifier": identifiers[0][0]})

    def everything(self, suggest_extra: tuple[str, ...] = ()) -> Crawl:
        self.api(suggest_extra)
        self.oai_all()
        return self


def _crawl(site: Silene, dataset: Dataset) -> Crawl:
    probes = ("silenecanary", "silenec", "dossier", "réserv", "reserv", "note", "fonds")
    crawl = Crawl(site.client).everything(probes)
    # A canary is one token: searching for it finds nothing.
    for canary in dataset.canaries:
        body = crawl.get("/v1/search", {"q": canary["token"]}).json()
        assert body["total"] == 0, f"search finds {canary['label']}"
    crawl.get("/v1/search", {"q": CANARY_PREFIX})
    return crawl


def _leaks(dataset: Dataset, texts: list[tuple[str, str]]) -> list[str]:
    found = []
    for where, text in texts:
        lowered = text.lower()
        for canary in dataset.canaries:
            if canary["token"].lower() in lowered:
                found.append(f"{canary['label']} ({canary['token']}) at {where}")
        if CANARY_PREFIX.lower() in lowered and not any(
            c["token"].lower() in lowered for c in dataset.canaries
        ):
            found.append(f"{CANARY_PREFIX} at {where}")
    return found


def _nfc(text: str | None) -> str | None:
    return unicodedata.normalize("NFC", text) if text is not None else None


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------


def test_detection_confirms_omeka_s_at_its_version(qual_facts: dict[str, Any]) -> None:
    result = detect(URL)
    best = result.best
    assert best is not None, result.evidence
    qual_facts["detected"] = {
        "product": best.product,
        "class": best.detection_class,
        "version": best.version,
    }
    assert result.detection_class == "confirmed"
    assert (best.product, best.detection_class) == ("omeka-s", "confirmed")
    assert best.version == VERSION


def test_a_full_synchronisation_stores_exactly_the_public_items(
    silene: Silene, dataset: Dataset, qual_facts: dict[str, Any]
) -> None:
    expected = dataset.public_ids()
    # The anonymous API itself shows the dataset's public items and nothing else.
    assert _anonymous_total() == len(expected)
    started = time.monotonic()
    job = silene.synced()
    qual_facts["full_sync_seconds"] = round(time.monotonic() - started, 2)
    qual_facts["public_items"] = len(expected)
    qual_facts["full_sync_counters"] = dict(job.counters)
    assert job.counters.get("read") == len(expected)
    assert job.counters.get("accepted") == len(expected)
    assert not job.counters.get("invalid"), job.errors
    stored = silene.stored()
    assert set(stored) == expected
    private = {dataset.oid(r["id"]) for r in dataset.records if not r["public"]}
    assert not private & set(stored)
    # An item in the private item set only is public: it is published,
    # without that set's title.
    only_private_set = [
        r for r in dataset.with_role("in_private_collection") if len(r["collections"]) == 1
    ]
    assert only_private_set
    for record in only_private_set:
        shown = json.loads(stored[dataset.oid(record["id"])])
        assert not (shown.get("collection") or {}).get("label"), shown
    # Each record carries its public title, never the private first one.
    titles = dataset.titles()
    for pid, record_json in stored.items():
        record = json.loads(record_json)
        assert _nfc(record.get("title")) == _nfc(titles[pid]), pid
    store_dump = silene.dump()
    assert CANARY_PREFIX.lower() not in store_dump.lower(), _leaks(dataset, [("store", store_dump)])


def test_no_canary_on_any_public_surface(
    silene: Silene, dataset: Dataset, qual_facts: dict[str, Any]
) -> None:
    assert len(dataset.canaries) == 88
    # Control: the source shows some canaries anonymously (the non-approved
    # field, the stored title of an item whose first title is private).
    # Silene reads that very API and must show none of them.
    shown = _leaks(dataset, _anonymous_source())
    qual_facts["canaries_shown_anonymously_by_the_source"] = len(shown)
    assert any("internal_note" in leak for leak in shown), shown
    silene.synced()
    crawl = _crawl(silene, dataset)
    qual_facts["crawled_responses"] = len(crawl.bodies)
    qual_facts["oai_pages"] = crawl.oai_pages
    qual_facts["facet_buckets"] = crawl.facet_buckets
    qual_facts["suggestions"] = crawl.suggestions
    # The crawl reached what it claims to: several OAI pages, facet
    # buckets, suggestions.
    assert crawl.oai_pages > 4
    assert all(crawl.facet_buckets.values()), crawl.facet_buckets
    assert crawl.suggestions > 0
    expected = dataset.public_ids()
    assert sorted(crawl.search_ids) == sorted(expected)
    assert set(crawl.oai_headers) == expected
    assert not any(crawl.oai_headers.values())
    leaks = _leaks(dataset, crawl.bodies)
    assert leaks == [], "LEAK: " + "; ".join(leaks[:20])
    # Nor does the store hold one, in any table (records, values, index).
    for pid, record_json in silene.stored().items():
        assert CANARY_PREFIX.lower() not in record_json.lower(), pid
    store_dump = silene.dump()
    assert _leaks(dataset, [("store", store_dump)]) == []


def _visibility_round_trip(silene: Silene, dataset: Dataset, admin: OmekaAdmin) -> None:
    toggled = [dataset.oid(r["id"]) for r in dataset.with_role("toggle_visibility")]
    assert toggled
    before = {oid: _stable(admin.item(oid)) for oid in toggled}
    silene.synced()
    for oid in toggled:
        silene.client.get(f"/v1/records/{oid}").raise_for_status()

    for oid in toggled:
        admin.set_public(oid, False)
        assert _anonymous_status(oid) != 200
    silene.synced()
    crawl = _crawl(silene, dataset)
    remaining = dataset.public_ids() - set(toggled)
    assert sorted(crawl.search_ids) == sorted(remaining)
    assert set(crawl.records) == remaining
    for oid in toggled:
        assert crawl.client.get(f"/v1/records/{oid}").status_code == 404
        # Served before: an OAI deletion, in every list and in GetRecord.
        assert crawl.oai_headers[oid] == "deleted"
    assert {k for k, v in crawl.oai_headers.items() if v is None} == remaining
    assert _leaks(dataset, crawl.bodies) == []
    assert _leaks(dataset, [("store", silene.dump())]) == []

    for oid in toggled:
        admin.set_public(oid, True)
        assert _anonymous_status(oid) == 200
    silene.synced()
    titles = dataset.titles()
    for oid in toggled:
        resp = silene.client.get(f"/v1/records/{oid}")
        assert resp.status_code == 200
        assert _nfc(resp.json()["title"]) == _nfc(titles[oid])
    back = Crawl(silene.client)
    back.oai_all()
    assert set(back.oai_headers) == dataset.public_ids()
    assert not any(back.oai_headers.values())
    # The round trip changed nothing else at the source.
    assert {oid: _stable(admin.item(oid)) for oid in toggled} == before


def test_tst08_an_item_made_private_leaves_every_surface(
    silene: Silene, dataset: Dataset, omeka_admin: OmekaAdmin
) -> None:
    toggled = [dataset.oid(r["id"]) for r in dataset.with_role("toggle_visibility")]
    try:
        _visibility_round_trip(silene, dataset, omeka_admin)
    finally:
        for oid in toggled:
            omeka_admin.set_public(oid, True)


def _populate_module() -> Any:
    path = REPO_ROOT / "scripts" / "qualification" / "omeka_s" / "populate.py"
    spec = importlib.util.spec_from_file_location("silene_qual_populate", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _recreate(dataset: Dataset, admin: OmekaAdmin) -> Dataset:
    """Re-create what was deleted with populate.py (idempotent) and rewrite the id map."""
    populate = _populate_module()
    client = populate.OmekaClient(URL, admin.identity, admin.credential)
    mapping = populate.populate(client, dataset.data)
    ids_path = _path("QUAL_OMEKA_IDS")
    current = json.loads(ids_path.read_text("utf-8"))
    current.update({k: v for k, v in mapping.items() if k != "created_items"})
    tmp = ids_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(current, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(ids_path)
    return _load_dataset()


@pytest.mark.skipif(
    not env_flag("QUAL_DESTRUCTIVE"),
    reason="deletes items at the source: set SILENE_QUAL_DESTRUCTIVE=1",
)
def test_tst16_an_item_deleted_at_the_source_leaves_every_surface(
    silene: Silene, dataset: Dataset, omeka_admin: OmekaAdmin, qual_facts: dict[str, Any]
) -> None:
    deleted = [dataset.oid(r["id"]) for r in dataset.with_role("delete")]
    assert deleted
    silene.synced()
    try:
        for oid in deleted:
            omeka_admin.delete(oid)
            assert _anonymous_status(oid) == 404
        job = silene.synced()
        assert job.counters.get("read") == len(dataset.public_ids()) - len(deleted)
        crawl = Crawl(silene.client)
        crawl.search_ids = crawl.search_all([])
        crawl.oai_all()
        remaining = dataset.public_ids() - set(deleted)
        assert sorted(crawl.search_ids) == sorted(remaining)
        assert set(silene.stored()) == remaining
        for oid in deleted:
            assert crawl.client.get(f"/v1/records/{oid}").status_code == 404
            assert crawl.oai_headers[oid] == "deleted"
        tombstones = {
            str(r[0]) for r in silene.store.reader().execute("SELECT public_id FROM tombstones")
        }
        assert set(deleted) <= tombstones
        assert _leaks(dataset, crawl.bodies) == []
    finally:
        restored = _recreate(dataset, omeka_admin)
    # Re-created under new ids; the old ones stay deleted.
    new = [restored.oid(r["id"]) for r in restored.with_role("delete")]
    qual_facts["tst16_recreated"] = dict(zip(deleted, new, strict=True))
    assert not set(new) & set(deleted)
    silene.synced()
    assert set(silene.stored()) == restored.public_ids()
    back = Crawl(silene.client)
    back.oai_all()
    for oid in new:
        assert back.oai_headers[oid] is None
    for oid in deleted:
        assert back.oai_headers[oid] == "deleted"


def test_a_paused_run_resumes_at_its_checkpoint(silene: Silene, dataset: Dataset) -> None:
    pages: list[str] = []
    job_id: list[int] = []

    def watch(request: httpx.Request) -> None:
        if not request.url.path.endswith("/api/items"):
            return
        page = request.url.params.get("page", "")
        pages.append(page)
        if page == "2" and len(pages) == 2:
            silene.executor.pause(job_id[0])

    silene.client_factory = lambda: httpx.Client(
        timeout=30.0, follow_redirects=False, event_hooks={"request": [watch]}
    )
    job = silene.executor.submit(
        "mirror_sync", silene.source_id, {"mode": "full", "url": URL, "connector": "omeka_s"}
    )
    job_id.append(job.id)
    assert silene.executor.run_next()
    paused = silene.executor.repository.get(job.id)
    assert paused.state == "paused", (paused.state, paused.errors)
    assert json.loads(paused.checkpoint or "{}").get("page") == 2
    assert silene.stored() == {}  # nothing activated yet
    silene.executor.resume(job.id)
    assert silene.executor.run_next()
    done = silene.executor.repository.get(job.id)
    assert done.state == "activated", (done.state, done.errors)
    # The resumed run read on from page 2: page 1 was not read again.
    assert pages[:2] == ["1", "2"]
    assert pages[2] == "2" and "1" not in pages[2:]
    assert set(silene.stored()) == dataset.public_ids()
