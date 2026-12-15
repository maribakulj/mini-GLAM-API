"""Lot L3 review: reads on Silene's own store (D-1, I-7, I-15).

* every read (a search's count, page and facets; an OAI page; GetRecord)
  runs in one read transaction: an activation or a purge between its
  queries never mixes two generations, nor answers 500;
* an OAI header names the published sets of its record (``setSpec``);
* resumed OAI pages carry ``completeListSize`` in the token instead of
  counting again, and page on a ``(datestamp, id)`` cursor; a cursor that
  does not fit the list is a ``badResumptionToken``;
* ``503 store_busy`` carries ``Retry-After``.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from app.adapters.mirror.adapter import MirrorAdapter, OaiWindow, oai_entries, oai_entry
from app.connectors.contracts import ChangeBatch, Generation
from app.schemas.query import NormalizedQuery
from app.store.mirror import MirrorStore
from app.store.writer import IndexSpec, MirrorWriter
from tests._publication import authorized, open_scope
from tests.security import test_v1_l3_serving as serving
from tests.security.test_v1_l3_serving import (
    _OAI,
    FAR,
    _delete,
    _doc,
    _headers,
    _oai,
    _oai_error,
    _stored,
    _sync,
)

# The serving tests' fixtures: the OAI endpoint on a store in mirror mode.
mirror_mode = serving.mirror_mode
oai_mirror = serving.oai_mirror

SPEC = IndexSpec(search=("title",), values=("type",))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[MirrorStore]:
    s = MirrorStore(tmp_path / "mirror.sqlite3")
    s.sync_serving(True)
    yield s
    s.close()


def _publish(store: MirrorStore, *docs: dict[str, Any], source: str = "s") -> None:
    writer = MirrorWriter(store, SPEC)
    gen = Generation(source, store.begin_generation(source, policy_revision=1, fingerprint="m"))
    writer.apply(gen, ChangeBatch(upserts=docs))
    writer.activate(gen)


def _typed(rid: str, title: str, kind: str, collections: tuple[str, ...] = ("main",)) -> Any:
    record = {"id": f"pub-{rid}", "type": kind, "title": title}
    return {"source_record_id": rid, "record": record, "collections": list(collections)}


class _Rows(list[Any]):
    def fetchone(self) -> Any:
        return self[0] if self else None

    def fetchall(self) -> list[Any]:
        return list(self)


class _Interleaved:
    """The reader connection, with a write slipped in after its ``nth`` SELECT."""

    def __init__(self, conn: sqlite3.Connection, nth: int, write: Callable[[], None]) -> None:
        self._conn = conn
        self._nth = nth
        self._write = write
        self.selects = 0

    @property
    def in_transaction(self) -> bool:
        return self._conn.in_transaction

    def execute(self, sql: str, params: Any = ()) -> Any:
        cursor = self._conn.execute(sql, params)
        if not sql.lstrip().upper().startswith(("SELECT", "WITH")):
            return cursor
        # Read to the end: the statement is done before the write.
        rows = _Rows(cursor.fetchall())
        self.selects += 1
        if self.selects == self._nth:
            # On another thread, as a job writes: the store's own lookups
            # use the thread's reader, which this read holds.
            errors: list[BaseException] = []

            def run() -> None:
                try:
                    self._write()
                except BaseException as exc:  # pragma: no cover - reported below
                    errors.append(exc)

            worker = threading.Thread(target=run)
            worker.start()
            worker.join()
            assert not errors, errors
        return rows


def _interleave(
    monkeypatch: pytest.MonkeyPatch, store: MirrorStore, nth: int, write: Callable[[], None]
) -> _Interleaved:
    wrapped = _Interleaved(store.reader(), nth, write)
    monkeypatch.setattr(MirrorAdapter, "_db", property(lambda self: wrapped))
    return wrapped


# ---------------------------------------------------------------------------
# One snapshot per read
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("nth", [1, 2, 3])
def test_a_search_reads_one_generation(
    store: MirrorStore, monkeypatch: pytest.MonkeyPatch, nth: int
) -> None:
    _publish(store, _typed("1", "Roman un", "book"), _typed("2", "Roman deux", "book"))
    adapter = MirrorAdapter(store)
    spy = _interleave(
        monkeypatch, store, nth, lambda: _publish(store, _typed("3", "Roman trois", "map"))
    )
    page = adapter.search(authorized(NormalizedQuery(q="roman", facets=["type"])))
    assert spy.selects >= nth  # the activation did run during the read
    assert page.total == len(page.documents) == 2
    assert sorted(d["id"] for d in page.documents) == ["pub-1", "pub-2"]
    assert page.facets["type"] == {"book": 2}


@pytest.mark.parametrize("nth", [1, 2, 3, 4])
def test_an_oai_page_reads_one_generation(
    store: MirrorStore, monkeypatch: pytest.MonkeyPatch, nth: int
) -> None:
    _publish(store, _doc("1"), _doc("2"), _doc("3"))
    adapter = MirrorAdapter(store)
    _interleave(monkeypatch, store, nth, lambda: _publish(store, _doc("7"), _doc("8")))
    found, total = oai_entries(
        adapter, open_scope(), OaiWindow(until_exclusive=FAR), after=None, limit=10
    )
    assert [e.public_id for e in found] == ["pub-1", "pub-2", "pub-3"]
    assert total == 3
    assert all(e.record is not None and e.collections == ("main",) for e in found)


@pytest.mark.parametrize("nth", [1, 2])
def test_get_record_reads_one_generation(
    store: MirrorStore, monkeypatch: pytest.MonkeyPatch, nth: int
) -> None:
    _publish(store, _doc("1", ("main", "maps")))
    adapter = MirrorAdapter(store)
    # The same record republished: a new row, the old one purged.
    _interleave(monkeypatch, store, nth, lambda: _publish(store, _doc("1", ("main", "maps"))))
    found = oai_entry(adapter, open_scope(), "pub-1")
    assert found is not None and found.record is not None
    assert found.collections == ("main", "maps")


def test_a_read_leaves_no_transaction_open(store: MirrorStore) -> None:
    _publish(store, _typed("1", "Roman un", "book"))
    adapter = MirrorAdapter(store)
    adapter.search(authorized(NormalizedQuery(q="roman", facets=["type"])))
    oai_entries(adapter, open_scope(), OaiWindow(until_exclusive=FAR), after=None, limit=10)
    oai_entry(adapter, open_scope(), "pub-1")
    assert not store.reader().in_transaction


# ---------------------------------------------------------------------------
# Keyset paging across sources and deletions
# ---------------------------------------------------------------------------


def test_oai_pages_one_by_one_list_everything_once(store: MirrorStore) -> None:
    import time

    _publish(store, _doc("1"), _doc("2"), _doc("3"), source="s")
    _publish(store, _doc("4"), _doc("5"), source="t")
    time.sleep(0.002)
    _publish(store, _doc("1"), _doc("3"), source="s")  # pub-2 deleted
    _publish(store, _doc("6"), _doc("4"), source="t")  # pub-5 deleted, pub-6 new
    adapter = MirrorAdapter(store)
    window = OaiWindow(until_exclusive=FAR)
    whole, total = oai_entries(adapter, open_scope(), window, after=None, limit=100)
    assert total == len(whole) == 6
    paged: list[Any] = []
    after = None
    while True:
        page, _ = oai_entries(adapter, open_scope(), window, after=after, limit=1, count=False)
        if not page:
            break
        paged += page
        after = page[-1].cursor
    assert paged == whole
    assert [(e.public_id, e.record is None) for e in whole if e.record is None] == [
        ("pub-2", True),
        ("pub-5", True),
    ]


def test_a_resumed_page_does_not_count_again(store: MirrorStore) -> None:
    _publish(store, _doc("1"), _doc("2"))
    adapter = MirrorAdapter(store)
    window = OaiWindow(until_exclusive=FAR)
    first, total = oai_entries(adapter, open_scope(), window, after=None, limit=1)
    assert total == 2
    rest, none = oai_entries(
        adapter, open_scope(), window, after=first[-1].cursor, limit=1, count=False
    )
    assert none is None and [e.public_id for e in rest] == ["pub-2"]


# ---------------------------------------------------------------------------
# The OAI-PMH endpoint
# ---------------------------------------------------------------------------


def _set_specs(root: Any, verb: str) -> list[list[str]]:
    listing = root.find(f"{_OAI}{verb}")
    assert listing is not None, _oai_error(root)
    return [
        [s.text or "" for s in header.findall(f"{_OAI}setSpec")]
        for header in listing.iter(f"{_OAI}header")
    ]


def test_oai_headers_name_the_published_sets(oai_mirror: MirrorStore) -> None:
    from fastapi.testclient import TestClient

    from app.dependencies import container
    from app.main import app
    from tests._xsd import xsd_errors

    collections = container.config_manager.config.publication.scope.collections
    collections.append(type(collections[0])(id="maps", label="Maps"))
    one = _stored("1", "Un")
    one["collections"] = ["maps", "main", "unpublished"]
    _sync(oai_mirror, one, _stored("2", "Deux"))
    _delete(oai_mirror, "2")
    root = _oai("verb=ListRecords&metadataPrefix=oai_dc")
    assert _headers(root, "ListRecords") == [("pub-1", None), ("pub-2", "deleted")]
    # In the published sets' order; nothing unpublished; a deletion
    # carries no collection (I-7), so no set.
    assert _set_specs(root, "ListRecords") == [["main", "maps"], []]
    in_set = _oai("verb=ListIdentifiers&metadataPrefix=oai_dc&set=maps")
    assert _set_specs(in_set, "ListIdentifiers") == [["main", "maps"], []]
    record = _oai("verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-1")
    assert _set_specs(record, "GetRecord") == [["main", "maps"]]
    client = TestClient(app)
    for query in (
        "verb=ListRecords&metadataPrefix=oai_dc",
        "verb=ListIdentifiers&metadataPrefix=oai_dc&set=maps",
        "verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-1",
        "verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:pub-2",
    ):
        response = client.get(f"/v1/oai?{query}")
        assert response.status_code == 200
        assert xsd_errors(response.text) == [], query


def test_resumed_oai_pages_carry_the_list_size(
    oai_mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import oai_provider

    monkeypatch.setattr(oai_provider, "DEFAULT_PAGE_SIZE", 1)
    calls: list[bool] = []
    real = oai_provider.oai_entries

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs["count"])
        return real(*args, **kwargs)

    monkeypatch.setattr(oai_provider, "oai_entries", spy)
    _sync(oai_mirror, _stored("1", "Un"), _stored("2", "Deux"), _stored("3", "Trois"))
    root = _oai("verb=ListIdentifiers&metadataPrefix=oai_dc")
    sizes: list[str | None] = []
    seen = _headers(root, "ListIdentifiers")
    while True:
        token = root.find(f"{_OAI}ListIdentifiers").find(f"{_OAI}resumptionToken")
        if token is None:
            break
        sizes.append(token.get("completeListSize"))
        if not token.text:
            break
        root = _oai(f"verb=ListIdentifiers&resumptionToken={token.text}")
        seen += _headers(root, "ListIdentifiers")
    assert [rid for rid, _ in seen] == ["pub-1", "pub-2", "pub-3"]
    assert sizes == ["3", "3", "3"]
    # Counted on the first page only.
    assert calls == [True, False, False]


def _signed(**changes: Any) -> str:
    """A token signed by this repository for ListIdentifiers, with ``changes``."""
    import base64
    import json
    from datetime import datetime, timedelta, timezone

    from app import oai_provider

    now = datetime.now(timezone.utc)
    payload = {
        "v": "ListIdentifiers",
        "m": "oai_dc",
        "a": ["2026-01-01T00:00:00.000Z", "pub-1", 0],
        # The list bound follows the clock: a fixed instant put every record
        # synced after it out of the list (the test broke on 2026-12-15).
        "b": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "f": None,
        "u": None,
        "o": 1,
        "e": int(now.timestamp()) + 3600,
        "c": oai_provider._list_context(),
        "s": None,
        "n": 3,
        **changes,
    }
    payload = {k: v for k, v in payload.items() if v is not ...}
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"v1.{body}.{oai_provider._Token._sign(body)}"


@pytest.mark.parametrize(
    "changes",
    [
        {"a": ["2026-01-01T00:00:00.000Z", "pub-1", "x"]},
        {"a": ["2026-01-01T00:00:00.000Z", "pub-1", 2]},
        {"a": ["2026-01-01T00:00:00.000Z", 5, 0]},
        {"a": ["2026-01-01T00:00:00.000Z", "pub-1"]},
        {"n": -1},
        {"n": "3"},
        {"n": ...},
    ],
)
def test_a_signed_token_that_does_not_fit_is_refused(
    oai_mirror: MirrorStore, changes: dict[str, Any]
) -> None:
    _sync(oai_mirror, _stored("1", "Un"), _stored("2", "Deux"))
    good = _oai(f"verb=ListIdentifiers&resumptionToken={_signed()}")
    assert _oai_error(good) is None
    bad = _oai(f"verb=ListIdentifiers&resumptionToken={_signed(**changes)}")
    assert _oai_error(bad) == "badResumptionToken"


def test_a_busy_store_answers_503_with_retry_after(
    oai_mirror: MirrorStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    import functools

    from fastapi.testclient import TestClient

    from app import oai_provider
    from app.errors import AppError
    from app.main import app

    _sync(oai_mirror, _stored("1", "Un"))
    oai_mirror.transaction_time = "2000-01-01T00:00:00.000Z"
    try:
        with pytest.raises(AppError) as exc:
            oai_provider._wait_for_commits(oai_mirror, "2026-12-15T10:00:01Z", timeout=0.01)
        assert exc.value.code == "store_busy"
        assert int(exc.value.headers["Retry-After"]) >= 1
        monkeypatch.setattr(
            oai_provider,
            "_wait_for_commits",
            functools.partial(oai_provider._wait_for_commits, timeout=0.01),
        )
        resp = TestClient(app).get("/v1/oai?verb=ListIdentifiers&metadataPrefix=oai_dc")
        assert resp.status_code == 503
        # The store's own delay, not the generic outage one.
        assert resp.headers["Retry-After"] == exc.value.headers["Retry-After"]
    finally:
        oai_mirror.transaction_time = None
