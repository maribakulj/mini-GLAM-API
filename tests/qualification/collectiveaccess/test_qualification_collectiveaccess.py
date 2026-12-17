"""Lot L5-i: the CollectiveAccess profile, run on a real Providence 2.0.12 (D-5, I-43, I-45).

Runs against the instance ``scripts/qualification/collectiveaccess/ca.sh
install`` starts, populated with the CollectiveAccess projection of
``silene-synthetic-v1``. Silene reads it as the profile does: a
``collectiveaccess`` source, its GraphQL services with the dedicated
account (kept in Silene's secrets), the registry's mapping profile
(``collectiveaccess-v1``), synchronised into Silene's own store and served
by the real public routes:

* the level is C: the entry is experimental, the read-only role cannot be
  proven (lot L5-h) and no answer the account can read names the version
  (I-43); the generic fallback on CollectiveAccess's OAI-PMH provider is
  B;
* every GraphQL request Silene sends carries ``checkAccess`` with the
  public codes, and no document is a mutation;
* a full synchronisation stores exactly the public objects (access 1):
  none at code 0 or 2, with the dataset's titles, in their public
  collections; no relation to a private object, no restricted
  representation, no private collection is kept;
* what CollectiveAccess answers when the filter is not applied (the same
  objects asked without ``checkAccess``, by the harness): Silene's own
  reading drops the private relations, collections and representations of
  a public object whole;
* a server that ignores ``checkAccess`` (simulated: the filter is taken
  out of Silene's requests on the way) fails the job with
  ``source_access_breach``, and nothing is published or changed;
* code 2 is published only when the operator widens the public codes
  (I-32, I-45);
* no canary reaches a public surface (headers included) or the store;
* absence alone withdraws nothing: an object missing from the pages (a
  page that shifted) is asked again by id first; an object that was not
  public at the source is never asked again;
* changed at the source by the harness (``mutate``, never by Silene):
  an object whose access goes to 0 is withdrawn at the next full
  synchronisation, and served again once back at 1 (TST-08); an object
  deleted at the source is withdrawn (TST-16). Each withdrawn object that
  was served leaves a tombstone.

The changes need ``SILENE_QUAL_DESTRUCTIVE=1`` (a throwaway instance);
without it they are skipped and the report says the run qualifies
nothing. ``ca.sh mutate`` keeps the descriptor current, so the generic
suite run after this one starts from what CollectiveAccess serves then.

Environment (``instance.env``): ``SILENE_QUAL_CA_URL``,
``SILENE_QUAL_CA_VERSION``, ``SILENE_QUAL_CA_USER``,
``SILENE_QUAL_CA_PASSWORD_FILE``, ``SILENE_QUAL_CA_IDS``,
``SILENE_QUAL_OAI_REPOSITORY`` (the descriptor: cases, canaries, titles,
``mutate``), ``SILENE_QUAL_DESTRUCTIVE``, ``SILENE_QUAL_REPORT``.
"""

from __future__ import annotations

import contextlib
import json
import re
import subprocess
import time
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.admin_api.imports import pull_params, store_source_credential
from app.config.models import AppConfig
from app.connectors.registry import load_registry
from app.dependencies import container
from app.env import env_flag, env_str
from app.importers.source_credentials import SourceCredential
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mappers.schema_mapper import SchemaMapper
from app.mapping.service import mapping_profile
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.store.mirror import MirrorStore
from app.sync import collectiveaccess as ca, koha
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

CA_URL = env_str("QUAL_CA_URL")
VERSION = env_str("QUAL_CA_VERSION")
DESCRIPTOR = env_str("QUAL_OAI_REPOSITORY")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(
        not (CA_URL and DESCRIPTOR),
        reason="needs a CollectiveAccess instance (SILENE_QUAL_CA_URL, SILENE_QUAL_OAI_REPOSITORY)",
    ),
]

OAI = "{http://www.openarchives.org/OAI/2.0/}"
PAGE_SIZE = 50
FACETS = ("type",)
OAI_REPOSITORY = "qualification.silene.example"
EVIDENCE = (
    "CollectiveAccess GraphQL services read by Silene with a dedicated account, checkAccess "
    "sent and every access code read again (qualification harness, I-45)"
)
NO_SET_COLLECTION = "sans-collection"
FIELDS: dict[str, dict[str, bool]] = {
    "id": {"display": True},
    "type": {"display": True, "filter": True, "facet": True},
    "title": {"display": True, "search": True, "sort": True, "suggest": True},
    "description": {"display": True, "search": True},
    "date": {"display": True},
    "collection": {"display": True},
    "identifiers": {"display": True},
}


# ---------------------------------------------------------------------------
# The instance, as its harness describes it
# ---------------------------------------------------------------------------


@dataclass
class Instance:
    """The descriptor, the harness's ids, and what this suite changed at the source."""

    data: dict[str, Any]
    ids: dict[str, Any]
    hidden_now: set[str] = field(default_factory=set)
    deleted_now: set[str] = field(default_factory=set)
    used: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        assert self.data.get("descriptor_version") == 1, "unknown descriptor version"
        assert self.data.get("software") == "CollectiveAccess", self.data.get("software")
        self.hidden_now = set(self.data["hidden"])
        self.deleted_now = set(self.data["deleted"])

    @property
    def tokens(self) -> dict[str, str]:
        return {c["token"]: c["label"] for c in self.data["canaries"]}

    def object_id(self, dataset_id: str) -> str:
        return str(self.ids["objects"][dataset_id])

    def object_ids(self, dataset_ids: set[str] | list[str]) -> set[str]:
        return {self.object_id(i) for i in dataset_ids}

    def served(self) -> set[str]:
        """Dataset ids CollectiveAccess must serve now (access 1)."""
        return set(self.data["public"]) - self.hidden_now - self.deleted_now

    def withheld(self) -> set[str]:
        return set(self.ids["objects"]) - self.served()

    def collection_ids(self) -> dict[str, str]:
        return {str(v): k for k, v in self.ids["collections"].items()}

    def take(self) -> str:
        """A plain public object no test has changed yet."""
        free = [i for i in self.data["mutable"] if i not in self.used and i in self.served()]
        assert free, "the descriptor offers no object left to change"
        self.used.add(free[-1])  # from the end: the generic suite takes from the start
        return free[-1]

    def mutate(self, action: str, dataset_id: str) -> None:
        """The harness changes CollectiveAccess (never Silene)."""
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
    return Instance(
        json.loads(Path(DESCRIPTOR).read_text("utf-8")),
        json.loads(Path(env_str("QUAL_CA_IDS")).read_text("utf-8")),
    )


def _credential() -> SourceCredential:
    password = Path(env_str("QUAL_CA_PASSWORD_FILE")).read_text("utf-8").strip()
    return SourceCredential(username=env_str("QUAL_CA_USER"), password=password)


def _destructive(qual_facts: dict[str, Any]) -> None:
    if not env_flag("QUAL_DESTRUCTIVE"):
        qual_facts["qualifies"] = False
        qual_facts["skipped_changes"] = "SILENE_QUAL_DESTRUCTIVE is not set"
        pytest.skip("changes CollectiveAccess: needs SILENE_QUAL_DESTRUCTIVE=1")


class Recorder(httpx.BaseTransport):
    """What Silene asked CollectiveAccess; on demand, an answer that is not what it should be.

    * ``ignore_check_access``: the filter is taken out of every request on
      its way (a server that ignores ``checkAccess``);
    * ``skip_in_search``: object ids cut out of every ``search`` page, and
      the count lowered as much (a page that shifted while read).
    """

    def __init__(self) -> None:
        self.inner = httpx.HTTPTransport()
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.ignore_check_access = False
        self.skip_in_search: set[str] = set()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        body: dict[str, Any] = json.loads(request.content or b"{}")
        self.requests.append((request.url.path, body))
        if self.ignore_check_access and "access" in (body.get("variables") or {}):
            body["variables"]["access"] = None
            request = httpx.Request(
                request.method,
                request.url,
                headers={k: v for k, v in request.headers.items() if k.lower() != "content-length"},
                json=body,
            )
        resp = self.inner.handle_request(request)
        content = resp.read()
        resp.close()
        if self.skip_in_search and "search(" in str(body.get("query")):
            answer = json.loads(content)
            block = answer["data"]["search"]
            kept = [r for r in block["result"] if str(r["id"]) not in self.skip_in_search]
            block["count"] -= len(block["result"]) - len(kept)
            block["result"] = kept
            content = json.dumps(answer).encode("utf-8")
        headers = [
            (k, v)
            for k, v in resp.headers.items()
            if k.lower() not in {"content-encoding", "content-length", "transfer-encoding"}
        ]
        return httpx.Response(resp.status_code, headers=headers, content=content, request=request)

    def asked(self, since: int = 0) -> list[dict[str, Any]]:
        return [b for _path, b in self.requests[since:]]

    def close(self) -> None:
        self.inner.close()


# ---------------------------------------------------------------------------
# Silene, in mirror mode, publishing CollectiveAccess through its profile
# ---------------------------------------------------------------------------


def _config(instance: Instance) -> AppConfig:
    profile_id, profile = mapping_profile("collectiveaccess")
    assert profile_id == "collectiveaccess-v1", profile_id
    # The public collections are the collections (L5-i), and one for the
    # objects in none.
    collections = [
        {"id": idno, "label": idno, "predicate": {"field": SETS_FIELD, "values": [cid]}}
        for cid, idno in sorted(instance.collection_ids().items())
    ]
    collections.append(
        {
            "id": NO_SET_COLLECTION,
            "label": "Sans collection",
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
    )


@dataclass
class Silene:
    store: MirrorStore
    executor: JobExecutor
    source_id: str
    client: TestClient
    recorder: Recorder
    params: dict[str, Any]

    def sync(self, mode: str = "full", **params: Any) -> Job:
        job = self.executor.submit(
            "mirror_sync", self.source_id, {**self.params, **params, "mode": mode}
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def synced(self, **params: Any) -> Job:
        job = self.sync("full", **params)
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

    monkeypatch.setenv("SILENE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    _use(_config(instance))
    container.rate_limiter = InMemoryRateLimiter(max_requests=10**9, window_seconds=60)
    monkeypatch.setattr(
        oai_provider, "_utcnow", lambda: datetime.now(timezone.utc) + timedelta(seconds=2)
    )
    store = container.mirror_store
    # Declared as the admin API declares it: the installation's address,
    # the default public code, the dedicated account in Silene's secrets.
    src = container.store.add_import_source(
        label=str(instance.data["name"]),
        kind="collectiveaccess",
        url=ca.installation_url(CA_URL + "/service.php/Search"),
        metadata_prefix="1",
    )
    store_source_credential(src, _credential())
    secret = tmp_path / "home" / "secrets" / "sources" / f"source-{src.id}.json"
    assert secret.is_file() and (secret.stat().st_mode & 0o777) == 0o600
    params = pull_params(src)
    # ``address_scope`` added by L8-p (decision I-60): the declared perimeter
    # of the source's host goes with its parameters; ``auto`` here.
    assert params == {
        "address_scope": "auto",
        "url": CA_URL,
        "connector": "collectiveaccess",
        "source": src.id,
        "source_created_at": src.created_at,
        "public_codes": [1],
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
    probes = ("silenecanary", "silenec", "réserv", "reserv", "privée", "interne", "dossier")
    crawl = Crawl(site.client, PAGE_SIZE, FACETS, OAI_REPOSITORY).everything(probes)
    for token, label in instance.tokens.items():
        body = crawl.get("/v1/search", {"q": token}).json()
        assert body["total"] == 0, f"search finds {label}"
    crawl.get("/v1/search", {"q": CANARY_PREFIX})
    return crawl


def _nfc(text: Any) -> str | None:
    return unicodedata.normalize("NFC", str(text)).strip() if text else None


def _withdrawn(site: Silene, before: dict[str, tuple[str, dict[str, Any]]], object_id: str) -> None:
    """``object_id`` was served and is gone: a tombstone, 404/410, a deleted header."""
    assert object_id not in site.stored()
    public_id = before[object_id][0]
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
    """Object ids Silene asked CollectiveAccess for by id since request ``since``."""
    out: set[str] = set()
    for body in site.recorder.asked(since):
        if "find(" in str(body.get("query")):
            out.update(str(i) for i in body["variables"]["ids"])
    return out


def _raw_without_filter(object_ids: list[str]) -> list[dict[str, Any]]:
    """The harness asks CollectiveAccess for objects without ``checkAccess`` (never Silene)."""
    with httpx.Client(timeout=60.0) as client:
        session = ca.Session(client, CA_URL, _credential())
        data = session.query(
            "Search",
            ca.OBJECTS_BY_ID,
            {"access": None, "bundles": list(ca.BUNDLES), "ids": object_ids},
        )
    rows: list[dict[str, Any]] = data["find"]["result"]
    return rows


# ---------------------------------------------------------------------------
# The tests (in this order: the last ones change CollectiveAccess)
# ---------------------------------------------------------------------------


def test_the_level_is_c_and_the_generic_fallback_b(qual_facts: dict[str, Any]) -> None:
    assert VERSION
    entry = load_registry()["collectiveaccess"]
    assert [i.protocol for i in entry.interfaces] == ["graphql"]
    assert entry.interfaces[0].credentials == "basic_or_bearer"
    assert entry.fallback == "oai-pmh"
    with httpx.Client(timeout=60.0, follow_redirects=False) as client:
        session = ca.Session(client, CA_URL, _credential())
        identity = ca.recognised(session)
        profile = ca.assess(session)
        generic = koha.assess("oaipmh", f"{CA_URL}/service.php/OAI/dc", client=client)
    # Structure through the profile's interface, no version (I-43).
    assert (identity.detection_class, identity.version) == ("probable", None)
    certified = entry.qualification.status == "certified"
    assert not certified, "certify only with a read-only role and a proven version (I-45)"
    assert profile.level == "C", profile.reasons
    assert profile.fallback == "oai-pmh"
    assert generic.level == "B", generic.reasons
    qual_facts["levels"] = {
        "collectiveaccess": {"level": profile.level, "reasons": list(profile.reasons)},
        "oai-pmh": {"level": generic.level, "reasons": list(generic.reasons)},
    }
    qual_facts["identity"] = {"class": identity.detection_class, "version": identity.version}


def test_every_request_filters_and_none_writes(silene: Silene, qual_facts: dict[str, Any]) -> None:
    silene.synced()
    asked = silene.recorder.asked()
    assert asked
    reads = [b for b in asked if "search(" in b["query"] or "find(" in b["query"]]
    assert reads and all(b["variables"]["access"] == [1] for b in reads), reads[:2]
    assert all(b["query"] in ca.DOCUMENTS for b in asked)
    assert not [b for b in asked if re.match(r"\s*mutation\b", b["query"])]
    services = sorted({path.rsplit("/", 1)[-1] for path, _b in silene.recorder.requests})
    assert services == ["Auth", "Search", "Status"], services
    qual_facts["requests"] = {"total": len(asked), "services": services}


def test_a_full_synchronisation_stores_exactly_the_public_objects(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    started = time.monotonic()
    job = silene.synced()
    qual_facts["full_seconds"] = round(time.monotonic() - started, 2)
    qual_facts["full_counters"] = dict(job.counters)
    stored = silene.stored()
    assert set(stored) == instance.object_ids(instance.served())
    assert not set(stored) & instance.object_ids(instance.withheld())
    # Nothing was absent: no object was asked again.
    assert not _asked_again(silene, 0)
    # Each object in the collections of its public collections only.
    in_collections = silene.collections()
    projection = {
        o["idno"]: o
        for o in json.loads(Path(env_str("QUAL_CA_PROJECTION")).read_text("utf-8"))["objects"]
    }
    public_collections = {
        c["idno"]
        for c in json.loads(Path(env_str("QUAL_CA_PROJECTION")).read_text("utf-8"))["collections"]
        if c["access"] == 1
    }
    for did in instance.served():
        wanted = set(projection[did]["collections"]) & public_collections
        assert in_collections[instance.object_id(did)] == (wanted or {NO_SET_COLLECTION}), did
    titles = instance.data["titles"]
    mismatched = [
        did
        for did in instance.served()
        if _nfc(stored[instance.object_id(did)][1].get("title")) != _nfc(titles.get(did))
    ]
    qual_facts["titles_compared"] = len(instance.served())
    assert not mismatched, [
        (d, titles.get(d), stored[instance.object_id(d)][1].get("title")) for d in mismatched[:5]
    ]
    assert silene.tombstones() == set()
    assert leaks(instance.tokens, [("store", silene.dump())]) == []


def test_silene_drops_what_the_filter_should_have_dropped(
    instance: Instance, qual_facts: dict[str, Any]
) -> None:
    """Defence in depth on real answers: the same objects, asked without the filter."""
    projection = json.loads(Path(env_str("QUAL_CA_PROJECTION")).read_text("utf-8"))
    by_case: dict[str, list[str]] = {"relation": [], "representation": [], "collection": []}
    public_cols = {c["idno"] for c in projection["collections"] if c["access"] == 1}
    access = {o["idno"]: o["access"] for o in projection["objects"]}
    for o in projection["objects"]:
        if o["access"] != 1 or o["idno"] not in instance.served():
            continue
        if any(access[r] != 1 for r in o["related"]):
            by_case["relation"].append(o["idno"])
        if any(r["access"] != 1 for r in o["representations"]):
            by_case["representation"].append(o["idno"])
        if set(o["collections"]) - public_cols:
            by_case["collection"].append(o["idno"])
    assert all(by_case.values()), by_case
    wanted = sorted({i for ids in by_case.values() for i in ids})
    rows = _raw_without_filter([instance.object_id(i) for i in wanted])
    assert len(rows) == len(wanted)
    raw = json.dumps(rows, ensure_ascii=False)
    # Unfiltered, CollectiveAccess serves the private rows of public objects...
    assert leaks(instance.tokens, [("raw", raw)]) != []
    # ... which Silene's own reading drops whole.
    flat = [ca.flatten_object(row, frozenset({1})) for row in rows]
    assert leaks(instance.tokens, [("flat", json.dumps(flat, ensure_ascii=False))]) == []
    qual_facts["dropped_by_silene"] = {case: len(ids) for case, ids in by_case.items()}


def test_a_server_that_ignores_check_access_fails_the_job_and_publishes_nothing(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    # First run, never activated: nothing published at all.
    silene.recorder.ignore_check_access = True
    try:
        first = silene.sync()
    finally:
        silene.recorder.ignore_check_access = False
    assert first.state == "failed", first.state
    assert first.error_code == "source_access_breach", first.error_code
    assert silene.stored() == {}
    assert leaks(instance.tokens, [("store", silene.dump())]) == []
    # Once published, a run that meets the same answer changes nothing.
    silene.synced()
    before = silene.stored()
    silene.recorder.ignore_check_access = True
    try:
        again = silene.sync()
    finally:
        silene.recorder.ignore_check_access = False
    assert again.state == "failed" and again.error_code == "source_access_breach"
    assert silene.stored() == before
    assert silene.tombstones() == set()
    assert leaks(instance.tokens, [("store", silene.dump())]) == []
    qual_facts["ignored_check_access"] = {
        "first_run": first.error_code,
        "after_publication": again.error_code,
        "published": 0,
    }


def test_another_access_code_is_published_only_as_a_widening(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    restricted = set(
        json.loads(Path(env_str("QUAL_CA_PROJECTION")).read_text("utf-8"))["cases"]["restricted"]
    )
    assert restricted
    silene.synced()
    assert not set(silene.stored()) & instance.object_ids(restricted)
    # Widened by the operator (I-32): code 2 is public too.
    widened = silene.synced(public_codes=[1, 2])
    reads = [b for b in silene.recorder.asked() if "search(" in b["query"]]
    assert reads[-1]["variables"]["access"] == [1, 2]
    assert instance.object_ids(restricted) <= set(silene.stored())
    qual_facts["widening"] = {
        "code_2_objects": len(restricted),
        "counters": dict(widened.counters),
    }


def test_no_canary_on_any_public_surface(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    silene.synced()
    crawl = _crawl(silene, instance)
    qual_facts["crawled_responses"] = len(crawl.bodies)
    qual_facts["outbound_oai_pages"] = crawl.oai_pages
    qual_facts["suggestions"] = crawl.suggestions
    assert crawl.oai_pages > 4
    public_ids = {public for public, _record in silene.stored().values()}
    assert sorted(crawl.search_ids) == sorted(public_ids)
    assert set(crawl.oai_headers) == public_ids
    found = leaks(instance.tokens, crawl.bodies)
    assert found == [], "LEAK: " + "; ".join(found[:20])
    assert leaks(instance.tokens, [("store", silene.dump())]) == []


def test_absence_alone_withdraws_nothing(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    silene.synced()
    before = silene.stored()
    # A page that shifted while it was read: two public objects are missing
    # from the pages (and from the count). Each is asked again by id, still
    # public: it stays, and nothing is withdrawn.
    missing = sorted(instance.object_ids(sorted(instance.served())[:2]))
    silene.recorder.skip_in_search = set(missing)
    since = len(silene.recorder.requests)
    try:
        job = silene.synced()
    finally:
        silene.recorder.skip_in_search = set()
    assert _asked_again(silene, since) == set(missing)
    assert set(silene.stored()) == set(before)
    assert silene.tombstones() == set()
    assert not job.counters.get("deleted")
    qual_facts["absence_check"] = {"asked_again": len(missing)}


def test_tst08_an_object_made_private_is_withdrawn_then_served_again(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    silene.synced()
    before = silene.stored()
    did = instance.take()
    oid = instance.object_id(did)
    assert oid in before
    instance.mutate("hide", did)  # access 1 -> 0, through Providence's model
    since = len(silene.recorder.requests)
    hidden = silene.synced()
    assert oid in _asked_again(silene, since)  # asked again before withdrawal
    _withdrawn(silene, before, oid)
    instance.mutate("show", did)
    back = silene.synced()
    assert oid in silene.stored()
    public_id = silene.stored()[oid][0]
    assert silene.client.get(record_path(public_id)).status_code == 200
    assert leaks(instance.tokens, [("store", silene.dump())]) == []
    qual_facts["tst08"] = {
        "record": did,
        "hidden_counters": dict(hidden.counters),
        "shown_counters": dict(back.counters),
        "delay": "next full synchronisation, at most visibility_max_age_hours (24 h, I-6)",
    }


def test_tst16_an_object_deleted_at_the_source_is_withdrawn(
    silene: Silene, instance: Instance, qual_facts: dict[str, Any]
) -> None:
    _destructive(qual_facts)
    silene.synced()
    before = silene.stored()
    did = instance.take()
    oid = instance.object_id(did)
    assert oid in before
    instance.mutate("delete", did)
    since = len(silene.recorder.requests)
    job = silene.synced()
    assert oid in _asked_again(silene, since)
    qual_facts["tst16"] = {"record": did, "counters": dict(job.counters)}
    _withdrawn(silene, before, oid)
    assert leaks(instance.tokens, [("store", silene.dump())]) == []
