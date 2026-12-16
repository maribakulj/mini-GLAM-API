"""Lot L5-a: qualification of the generic SRU client on a real SRU server (decision I-40).

Runs against a Zebra 2.2.7 SRU server (YAZ 5.34) built and started by
``scripts/qualification/sru_zebra/install.sh`` from the SRU projection of
``silene-synthetic-v1``: database ``public`` holds the dataset's public
records, database ``autre`` its private ones with their canaries. Silene
reads ``public`` anonymously, in SRU 1.2 and in SRU 1.1, in Dublin Core
and in MARCXML, synchronises it into its own store
(``backend.type: mirror``) and serves the real public routes from it:

* detection recognises the protocol from the explain (``protocol_recognized``,
  never the software's name), and not from a server whose explain
  describes nothing;
* a full synchronisation reads exactly ``numberOfRecords`` records, all of
  ``public`` and nothing of ``autre``;
* no surface and no table holds a canary: neither ``autre``'s, nor the
  unapproved field the server does serve (MARC 590, ``dc:source``);
* a record withdrawn at the source leaves after a full run, with a
  tombstone since it was served, and comes back once restored; with the
  exact identifier index, it is asked for again first (SRU 1.2), and an
  index that finds nothing (``exact`` in SRU 1.1 on this server) stops
  the run before anything is withdrawn;
* a record in another schema than asked, or a server refusing the
  listing, fails the run and withdraws nothing.

Environment (``instance.env`` of the instance):

* ``SILENE_QUAL_SRU_URL``: the ``public`` database; skipped without it;
* ``SILENE_QUAL_SRU_OTHER_URL``, ``SILENE_QUAL_SRU_BARE_URL``: the
  ``autre`` database, and a listener without an explain record;
* ``SILENE_QUAL_SRU_DIR``: the instance (zebra.cfg, records/), where the
  harness withdraws and restores a record with ``zebraidx``;
* ``SILENE_QUAL_SRU_VERSION``: the server version (2.2.7);
* ``SILENE_QUAL_SRU_PROJECTION``: ``projection.json`` written by ``project.py``;
* ``SILENE_QUAL_REPORT``: where to write the JSON report (``conftest.py``).
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import unicodedata
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.factory import build_adapter
from app.config.models import AppConfig
from app.connectors.detection import detect
from app.dependencies import container
from app.env import env_str
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.store.mirror import MirrorStore
from app.sync import sru
from app.sync.task import MirrorSyncTask
from tests._publication import published

URL = env_str("QUAL_SRU_URL").rstrip("/")
OTHER_URL = env_str("QUAL_SRU_OTHER_URL").rstrip("/")
BARE_URL = env_str("QUAL_SRU_BARE_URL").rstrip("/")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(not URL, reason="needs an SRU server (SILENE_QUAL_SRU_URL)"),
]

CANARY_PREFIX = "SILENECANARY"
PAGE_SIZE = 50
VERSIONS = ("1.2", "1.1")
FORMATS = ("dc", "marc21")
EVIDENCE = "SRU database read anonymously; acknowledged (decision I-40)"
FIELDS: dict[str, dict[str, bool]] = {
    "id": {"display": True},
    "type": {"display": True},
    "title": {"display": True, "search": True, "sort": True},
    "description": {"display": True, "search": True},
    "creators": {"display": True, "search": True},
}
SOFTWARE_NAMES = ("zebra", "yaz", "indexdata", "koha")


def _path(name: str) -> Path:
    value = env_str(name)
    if not value:
        pytest.fail(f"SILENE_{name} is not set")
    return Path(value)


@dataclass
class Projection:
    data: dict[str, Any]

    def ids(self, database: str) -> list[str]:
        return list(self.data["databases"][database]["ids"])

    def canaries(self, database: str) -> list[str]:
        return list(self.data["databases"][database]["canaries"])

    @property
    def unapproved(self) -> list[str]:
        return list(self.data["unapproved_field_canaries"])


@pytest.fixture(scope="module")
def projection() -> Projection:
    return Projection(json.loads(_path("QUAL_SRU_PROJECTION").read_text("utf-8")))


# ---------------------------------------------------------------------------
# The server: what it answers, and the harness's own changes to its register
# ---------------------------------------------------------------------------


def _rewriting(**rewrites: Callable[[str], str]) -> Callable[[], httpx.Client]:
    """A client whose requests have some parameters rewritten on the way out.

    ``version`` turns every request into an SRU 1.1 one; ``recordSchema``
    or ``query`` make the server answer what a misconfigured or a refusing
    server would.
    """

    class Rewrite(httpx.BaseTransport):
        def __init__(self) -> None:
            self.inner = httpx.HTTPTransport()

        def handle_request(self, request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            for name, change in rewrites.items():
                if name in params:
                    params[name] = change(params[name])
            request.url = request.url.copy_with(params=params)
            return self.inner.handle_request(request)

        def close(self) -> None:
            self.inner.close()

    return lambda: httpx.Client(transport=Rewrite(), timeout=30.0, follow_redirects=False)


def _client_for(version: str) -> Callable[[], httpx.Client] | None:
    if version == "1.2":
        return None  # Silene asks for 1.2 itself
    return _rewriting(version=lambda _v: version)


def _search(url: str, query: str, schema: str = "dc", maximum: int = 1) -> str:
    resp = httpx.get(
        url,
        params={
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": query,
            "maximumRecords": str(maximum),
            "recordSchema": schema,
        },
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.text


def _count(url: str) -> int:
    found = re.search(r"<zs:numberOfRecords>(\d+)<", _search(url, sru.ALL_RECORDS, maximum=0))
    assert found is not None
    return int(found.group(1))


class Register:
    """Withdraws and restores records in the ``public`` database, while the server runs."""

    def __init__(self) -> None:
        self.dir = _path("QUAL_SRU_DIR")
        self.lines = {
            m.group(1): line
            for line in (self.dir / "records" / "public" / "records.xml")
            .read_text("utf-8")
            .splitlines()
            if (m := re.search(r'<controlfield tag="001">([^<]+)<', line))
        }

    def _zebraidx(self, action: str, ids: list[str]) -> None:
        batch = self.dir / "tmp" / "change"
        batch.mkdir(parents=True, exist_ok=True)
        for old in batch.iterdir():
            old.unlink()
        body = "\n".join(self.lines[i] for i in ids)
        (batch / "records.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<collection xmlns="http://www.loc.gov/MARC21/slim">\n{body}\n</collection>\n',
            encoding="utf-8",
        )
        for args in (["-d", "public", action, str(batch)], ["commit"]):
            subprocess.run(
                ["zebraidx", "-c", "zebra.cfg", "-v", "warn", *args],
                cwd=self.dir,
                check=True,
                capture_output=True,
            )

    def withdraw(self, ids: list[str]) -> None:
        self._zebraidx("delete", ids)

    def restore(self, ids: list[str]) -> None:
        self._zebraidx("update", ids)


@pytest.fixture
def register(projection: Projection) -> Iterator[Register]:
    reg = Register()
    assert sorted(reg.lines) == sorted(projection.ids("public"))
    yield reg
    # Whatever a test withdrew is back for the next one.
    if _count(URL) != len(reg.lines):
        reg.restore(sorted(reg.lines))
    assert _count(URL) == len(reg.lines)


# ---------------------------------------------------------------------------
# Silene, in mirror mode, publishing the SRU source
# ---------------------------------------------------------------------------


def _config(status: str = "public") -> AppConfig:
    return published(
        {
            "backend": {"type": "mirror"},
            "security_profile": "qualification",
            "profiles": {
                "qualification": {
                    "allow_empty_query": True,
                    "page_size_max": PAGE_SIZE,
                    "max_depth": 2000,
                }
            },
        },
        scope={"visibility": {"strategy": "verified_public_surface", "evidence": EVIDENCE}},
        fields=FIELDS,
        anonymous_capabilities=["search"],
        status=status,
    )


@dataclass
class Silene:
    store: MirrorStore
    executor: JobExecutor
    source_id: str
    client: TestClient
    client_factory: Callable[[], httpx.Client] | None = None

    def sync(self, fmt: str = "dc", id_index: str | None = None, url: str = URL) -> Job:
        params = {
            "mode": "full",
            "url": url,
            "connector": "sru",
            "record_format": fmt,
            "id_index": id_index,
        }
        job = self.executor.submit("mirror_sync", self.source_id, params)
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def synced(self, fmt: str = "dc", id_index: str | None = None) -> Job:
        job = self.sync(fmt, id_index)
        assert job.state == "activated", (job.state, job.error_code, job.errors)
        return job

    def stored(self) -> dict[str, str]:
        rows = self.store.reader().execute(
            "SELECT d.public_id, d.record_json FROM documents d "
            "JOIN active_generation a ON a.gen_id = d.gen_id AND a.source_id = d.source_id"
        )
        return {str(r[0]): str(r[1]) for r in rows}

    def tombstones(self) -> set[str]:
        return {str(r[0]) for r in self.store.reader().execute("SELECT public_id FROM tombstones")}

    def dump(self) -> str:
        return "\n".join(self.store.reader().iterdump())


@pytest.fixture
def silene(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Silene]:
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    previous = container.config
    cfg = _config()
    cfg.auth = previous.auth
    cfg.storage = previous.storage
    container.config = cfg
    container.policy = QueryPolicyEngine(cfg)
    container.mapper = SchemaMapper(cfg)
    container.rate_limiter = InMemoryRateLimiter(max_requests=10**9, window_seconds=60)
    container.adapter = build_adapter(cfg)
    store = container.mirror_store
    source = container.store.add_import_source(
        label="SRU", kind="sru", url=URL, metadata_prefix="dc"
    )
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


@dataclass
class Crawl:
    client: TestClient
    bodies: list[tuple[str, str]] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    records: dict[str, dict[str, Any]] = field(default_factory=dict)

    def get(self, path: str, params: Any = None, expect: tuple[int, ...] = (200,)) -> Any:
        resp = self.client.get(path, params=params)
        shown = "\n".join(f"{k}: {v}" for k, v in resp.headers.items()) + "\n" + resp.text
        self.bodies.append((str(resp.request.url), shown))
        assert resp.status_code in expect, (path, resp.status_code, resp.text[:300])
        return resp

    def everything(self) -> Crawl:
        for path in ("/v1/livez", "/v1/collections", "/v1/schema"):
            self.get(path)
        page, pages = 1, 1
        while page <= pages:
            body = self.get("/v1/search", {"page": page, "page_size": PAGE_SIZE}).json()
            pages = max(1, math.ceil(int(body["total"]) / PAGE_SIZE))
            self.ids.extend(str(r["id"]) for r in body["results"])
            page += 1
        for rid in self.ids:
            self.records[rid] = self.get(_record_path(rid)).json()
        return self


def _titles() -> dict[str, str | None]:
    """The public records' titles, as the dataset holds them."""
    data = json.loads(_path("QUAL_DATASET").read_text("utf-8"))
    return {str(r["id"]): r.get("title") or None for r in data["records"] if r["public"]}


def _nfc(text: str | None) -> str | None:
    return unicodedata.normalize("NFC", text) if text else None


def _record_path(rid: str) -> str:
    """The record's public path, for the test client.

    The dataset holds hostile identifiers (``%``, ``/``). Starlette's test
    client decodes a path once more than a server does (it unquotes the
    already decoded path), so the identifier is quoted twice here; a real
    client quotes it once.
    """
    return "/v1/records/" + quote(quote(rid, safe=":/"), safe=":/")


def _leaks(canaries: list[str], texts: list[tuple[str, str]]) -> list[str]:
    found: list[str] = []
    for where, text in texts:
        lowered = text.lower()
        found.extend(f"{c} at {where}" for c in canaries if c.lower() in lowered)
        if CANARY_PREFIX.lower() in lowered and not found:
            found.append(f"{CANARY_PREFIX} at {where}")
    return found


# ---------------------------------------------------------------------------
# The tests
# ---------------------------------------------------------------------------


def test_detection_recognises_the_protocol_without_naming_the_software(
    qual_facts: dict[str, Any],
) -> None:
    result = detect(URL)
    best = result.best
    assert best is not None
    assert (best.product, best.detection_class, best.version) == (
        "sru",
        "protocol_recognized",
        "1.2",
    )
    # What detection says names the protocol, never the software behind it.
    said = json.dumps(
        [[c.product, c.detection_class, c.version] for c in result.candidates] + list(result.notes)
    ).lower()
    assert not [name for name in SOFTWARE_NAMES if name in said]
    # A server whose explain describes nothing is not recognised.
    bare = detect(BARE_URL)
    assert bare.best is None or bare.best.product != "sru"
    qual_facts["detection"] = {"product": best.product, "class": best.detection_class}


@pytest.mark.parametrize("version", VERSIONS)
@pytest.mark.parametrize("fmt", FORMATS)
def test_a_full_synchronisation_reads_the_whole_database_and_nothing_else(
    silene: Silene, projection: Projection, version: str, fmt: str, qual_facts: dict[str, Any]
) -> None:
    silene.client_factory = _client_for(version)
    total = _count(URL)
    assert total == len(projection.ids("public"))
    job = silene.synced(fmt)
    assert job.counters.get("read") == total
    assert job.counters.get("invalid", 0) == 0
    stored = silene.stored()
    assert sorted(stored) == sorted(projection.ids("public"))
    assert not set(stored) & set(projection.ids("autre"))
    crawl = Crawl(silene.client).everything()
    assert sorted(crawl.ids) == sorted(projection.ids("public"))
    titles = _titles()
    shown = {rid: _nfc(r.get("title")) for rid, r in crawl.records.items()}
    assert shown == {rid: _nfc(titles[rid]) for rid in shown}
    # Neither another database's canaries nor the unapproved field's,
    # which the server itself does serve (the control below).
    canaries = projection.canaries("autre") + projection.unapproved
    assert _leaks(canaries, crawl.bodies) == []
    assert _leaks(canaries, [("store", silene.dump())]) == []
    qual_facts[f"sync_{version}_{fmt}"] = {
        "numberOfRecords": total,
        "read": job.counters.get("read"),
        "requests_crawled": len(crawl.bodies),
    }


def test_the_server_serves_what_silene_leaves_out(projection: Projection) -> None:
    # The control: the canaries are there to be found at the source.
    answer = _search(URL, sru.ALL_RECORDS, "marcxml", maximum=50)
    answers = answer
    start = 51
    while start <= len(projection.ids("public")):
        answers += _search_from(URL, start)
        start += 50
    assert all(c in answers for c in projection.unapproved)
    other = _search(OTHER_URL, sru.ALL_RECORDS, "marcxml", maximum=50)
    assert sum(c in other for c in projection.canaries("autre")) > 0


def _search_from(url: str, start: int) -> str:
    resp = httpx.get(
        url,
        params={
            "operation": "searchRetrieve",
            "version": "1.2",
            "query": sru.ALL_RECORDS,
            "startRecord": str(start),
            "maximumRecords": "50",
            "recordSchema": "marcxml",
        },
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.text


@pytest.mark.parametrize("id_index", [None, "rec.id"])
def test_a_record_withdrawn_at_the_source_leaves_with_a_tombstone(
    silene: Silene,
    projection: Projection,
    register: Register,
    id_index: str | None,
    qual_facts: dict[str, Any],
) -> None:
    gone = projection.ids("public")[:3]
    silene.synced(id_index=id_index)
    for rid in gone:
        assert silene.client.get(_record_path(rid)).status_code == 200
    register.withdraw(gone)
    assert _count(URL) == len(projection.ids("public")) - len(gone)
    job = silene.synced(id_index=id_index)
    assert job.counters.get("read") == len(projection.ids("public")) - len(gone)
    crawl = Crawl(silene.client).everything()
    assert sorted(crawl.ids) == sorted(set(projection.ids("public")) - set(gone))
    for rid in gone:
        assert crawl.get(_record_path(rid), expect=(404, 410)).status_code in {404, 410}
    # Served before: a tombstone each.
    assert set(gone) <= silene.tombstones()
    register.restore(gone)
    silene.synced(id_index=id_index)
    for rid in gone:
        assert silene.client.get(_record_path(rid)).status_code == 200
    qual_facts[f"withdrawal_{id_index or 'count'}"] = {"withdrawn": len(gone)}


def test_a_record_never_served_leaves_no_trace(
    silene: Silene, projection: Projection, register: Register
) -> None:
    # Synchronised while the publication is closed: nothing was served.
    closed = _config("unpublished")
    closed.auth = container.config.auth
    closed.storage = container.config.storage
    container.config = closed
    silene.synced(id_index="rec.id")
    gone = projection.ids("public")[:2]
    register.withdraw(gone)
    silene.synced(id_index="rec.id")
    assert not set(gone) & set(silene.stored())
    assert silene.tombstones() == set()
    assert not [g for g in gone if g in silene.dump()]


def test_an_identifier_index_that_finds_nothing_withdraws_nothing(
    silene: Silene, projection: Projection, register: Register, qual_facts: dict[str, Any]
) -> None:
    # In SRU 1.1 the exact relation is ``exact``, which this server maps
    # to a search that silently finds nothing: the index is checked on a
    # record the run read, and the run stops.
    silene.client_factory = _client_for("1.1")
    silene.synced(id_index="rec.id")
    gone = projection.ids("public")[:2]
    register.withdraw(gone)
    job = silene.sync(id_index="rec.id")
    assert (job.state, job.error_code) == ("failed", "id_index_unusable")
    assert sorted(silene.stored()) == sorted(projection.ids("public"))
    assert silene.tombstones() == set()
    qual_facts["sru_1_1_exact_index"] = "unusable, detected before any withdrawal"


def test_a_record_in_another_schema_fails_the_run_and_withdraws_nothing(
    silene: Silene, projection: Projection, register: Register
) -> None:
    silene.synced("dc")
    register.withdraw(projection.ids("public")[:1])
    # Asked for Dublin Core, the server answers MARCXML (a misconfigured
    # server, as a proxy rewriting the schema would make it).
    silene.client_factory = _rewriting(recordSchema=lambda _s: "marcxml")
    job = silene.sync("dc")
    assert (job.state, job.error_code) == ("failed", "record_schema_mismatch")
    assert sorted(silene.stored()) == sorted(projection.ids("public"))
    assert silene.tombstones() == set()


def test_a_server_refusing_the_listing_is_level_d_and_withdraws_nothing(
    silene: Silene, projection: Projection, register: Register
) -> None:
    silene.synced("dc")
    register.withdraw(projection.ids("public")[:1])
    # The server answers its own diagnostic to an index it does not know.
    silene.client_factory = _rewriting(
        query=lambda q: q.replace("cql.allRecords", "cql.notAnIndex")
    )
    job = silene.sync("dc")
    assert (job.state, job.error_code) == ("failed", "enumeration_refused")
    assert sorted(silene.stored()) == sorted(projection.ids("public"))
    assert silene.tombstones() == set()


def test_an_unknown_database_is_a_rejected_request(silene: Silene) -> None:
    job = silene.sync(url=URL.rsplit("/", 1)[0] + "/no-such-database")
    assert (job.state, job.error_code) == ("failed", "backend_rejected_request")
