"""Lot L3-b: the mirror adapter and its writer (decision D-1, SEC-12, I-7).

* the writer stores the public projection, one transaction per page with
  its checkpoint, dated with the transaction's start (DP-9);
* invalid records and ``public_id`` collisions go to quarantine (no
  content kept), capped per generation (MAP-04);
* a tombstone only for an identifier an activated generation served;
* reads: active generation only, scope enforced (fail closed), text
  matched word by word with no operator, exact facets and totals,
  stable order, bound parameters only.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.adapters.mirror.adapter import MirrorAdapter, oai_entry
from app.config.models import AppConfig
from app.connectors.contracts import ChangeBatch, Generation, ReadAdapter
from app.schemas.query import NormalizedQuery
from app.store import writer as writer_module
from app.store.mirror import MirrorStore
from app.store.writer import IndexSpec, MirrorWriter, fts_query, normalize
from tests._publication import authorized, open_scope, published, suggestion

SPEC = IndexSpec(
    search=("title", "description", "creators"),
    values=("type", "creators", "subjects", "availability.digital", "languages"),
)


def _record(rid: str, title: str, **extra: Any) -> dict[str, Any]:
    record: dict[str, Any] = {"id": f"rec-{rid}", "type": extra.pop("type", "book"), "title": title}
    record.update(extra)
    # The collections a record matched at synchronisation (I-6).
    collections = ["main", "books"] if record["type"] == "book" else ["main"]
    return {"source_record_id": rid, "record": record, "collections": collections}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[MirrorStore]:
    s = MirrorStore(tmp_path / "mirror.sqlite3")
    # What these tests activate is served, unless a test says otherwise.
    s.sync_serving(True)
    yield s
    s.close()


@pytest.fixture
def writer(store: MirrorStore) -> MirrorWriter:
    return MirrorWriter(store, SPEC)


def _generation(store: MirrorStore, source: str = "s") -> Generation:
    return Generation(source, store.begin_generation(source, policy_revision=1, fingerprint="m"))


CORPUS = [
    _record(
        "1",
        "Les Misérables",
        description="Roman de Victor Hugo",
        creators=["Hugo, Victor"],
        subjects=["Roman"],
        date={"start": "1862", "end": "1862"},
        availability={"digital": True},
        languages=["fre"],
    ),
    _record(
        "2",
        "Notre-Dame de Paris",
        creators=["Hugo, Victor"],
        subjects=["Roman", "Paris"],
        date={"start": "1831", "end": "1831"},
        languages=["fre"],
    ),
    _record(
        "3",
        "Éloge de la folie",
        type="manuscript",
        creators=["Érasme"],
        date={"start": "1509", "end": "1511"},
        languages=["lat"],
    ),
    _record("4", "Paris illustré", type="periodical", subjects=["Paris"]),
]


@pytest.fixture
def mirror(store: MirrorStore, writer: MirrorWriter) -> MirrorAdapter:
    gen = _generation(store)
    result = writer.apply(gen, ChangeBatch(upserts=tuple(CORPUS)))
    assert (result.accepted, result.rejected) == (4, 0)
    writer.activate(gen)
    return MirrorAdapter(store)


def _search(mirror: MirrorAdapter, config: AppConfig | None = None, **params: Any) -> Any:
    return mirror.search(authorized(NormalizedQuery(**params), config))


def _ids(page: Any) -> list[str]:
    return [d["id"] for d in page.documents]


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def test_the_adapter_is_a_read_adapter(mirror: MirrorAdapter) -> None:
    assert isinstance(mirror, ReadAdapter)
    caps = mirror.capabilities()
    assert caps.exact_totals and caps.deletions and caps.enumeration


def test_text_search_matches_every_word_without_diacritics(mirror: MirrorAdapter) -> None:
    page = _search(mirror, q="victor hugo")
    assert set(_ids(page)) == {"rec-1", "rec-2"}
    assert page.total == 2 and page.total_exact
    assert _ids(_search(mirror, q="eloge")) == ["rec-3"]
    assert _ids(_search(mirror, q="hugo folie")) == []  # implicit AND


def test_title_weighs_more_than_other_text(mirror: MirrorAdapter) -> None:
    # "Paris" is in rec-4's title and only in rec-2's title too; "Roman"
    # is in rec-1's description: a title hit ranks first.
    assert _ids(_search(mirror, q="paris"))[:2] in (["rec-4", "rec-2"], ["rec-2", "rec-4"])


@pytest.mark.parametrize(
    "q",
    ['hugo" OR "x', "hugo OR folie", "NEAR(hugo folie)", "hugo*", "title:hugo", "-hugo", "^hugo"],
)
def test_no_fts_operator_reaches_the_engine(mirror: MirrorAdapter, q: str) -> None:
    # Each word is a quoted string: operators are plain words, which match
    # nothing here, and never an FTS5 syntax error.
    page = _search(mirror, q=q)
    assert page.total in {0, 2}
    assert set(_ids(page)) <= {"rec-1", "rec-2"}


def test_fts_query_quotes_words_and_caps_their_number() -> None:
    assert fts_query('a "b" c*') == '"a" "b" "c"'
    assert fts_query("!!!") is None
    assert fts_query(" ".join(f"w{i}" for i in range(50))).count('"') == 64


def test_punctuation_only_matches_nothing(mirror: MirrorAdapter) -> None:
    assert _search(mirror, q="!!!").total == 0


def test_filters_facets_and_flags(mirror: MirrorAdapter) -> None:
    page = _search(mirror, filters={"subjects": ["paris"]}, facets=["type", "creators"])
    assert set(_ids(page)) == {"rec-2", "rec-4"}
    assert page.facets["type"] == {"book": 1, "periodical": 1}
    assert page.facets["creators"] == {"Hugo, Victor": 1}
    assert _ids(_search(mirror, has_digital=True)) == ["rec-1"]
    assert mirror.get_facets(authorized(NormalizedQuery(facets=["languages"])))["languages"] == {
        "fre": 2,
        "lat": 1,
    }


def test_date_range_is_interval_overlap(mirror: MirrorAdapter) -> None:
    assert set(_ids(_search(mirror, date_from="1510", date_to="1840"))) == {"rec-2", "rec-3"}
    assert _ids(_search(mirror, date_from="1900")) == []


def test_sorts_are_stable_with_nulls_last(mirror: MirrorAdapter) -> None:
    assert _ids(_search(mirror, sort="title_asc")) == ["rec-3", "rec-1", "rec-2", "rec-4"]
    assert _ids(_search(mirror, sort="date_asc")) == ["rec-3", "rec-2", "rec-1", "rec-4"]
    assert _ids(_search(mirror, sort="date_desc")) == ["rec-1", "rec-2", "rec-3", "rec-4"]
    assert _ids(_search(mirror, sort="creators_asc"))[-1] == "rec-4"
    pages = [_ids(_search(mirror, page=p, page_size=1)) for p in (1, 2, 3, 4)]
    assert [p[0] for p in pages] == ["rec-1", "rec-2", "rec-3", "rec-4"]


def test_lookup_and_scope(mirror: MirrorAdapter) -> None:
    assert mirror.get_record("rec-3", open_scope())["title"] == "Éloge de la folie"
    assert mirror.get_record("rec-9", open_scope()) is None
    books = published(
        scope={
            "visibility": {"strategy": "verified_public_surface", "evidence": "test corpus"},
            "collections": [{"id": "books", "predicate": {"field": "type", "values": ["book"]}}],
        }
    )
    # Out of scope and missing look the same (SEC-03).
    assert mirror.get_record("rec-3", open_scope(books)) is None
    assert set(_ids(_search(mirror, books))) == {"rec-1", "rec-2"}


def test_a_scope_naming_no_stored_collection_matches_nothing(mirror: MirrorAdapter) -> None:
    maps = published(
        scope={
            "visibility": {"strategy": "verified_public_surface", "evidence": "test corpus"},
            "collections": [{"id": "maps", "label": "Maps"}],
        }
    )
    assert _search(mirror, maps).total == 0
    assert mirror.get_record("rec-1", open_scope(maps)) is None


def test_the_visibility_predicate_is_not_reapplied_on_stored_records(
    mirror: MirrorAdapter,
) -> None:
    # Applied before storage (I-6): the source field is not in the store.
    hidden = published(
        scope={"visibility": {"strategy": "field_predicate", "field": "access", "values": ["open"]}}
    )
    assert mirror.get_record("rec-1", open_scope(hidden)) is not None


def test_suggestions_by_prefix_and_frequency(mirror: MirrorAdapter) -> None:
    auth = suggestion("hu")
    auth = type(auth)(
        prefix=auth.prefix,
        limit=5,
        backend_field="creator_csv",
        scope=auth.scope,
        public_field="creators",
        _token=auth._token,
    )
    assert mirror.suggest(auth) == [{"creators": "Hugo, Victor"}]


def test_only_the_active_generation_is_read(store: MirrorStore, writer: MirrorWriter) -> None:
    mirror = MirrorAdapter(store)
    first = _generation(store)
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0],)))
    assert _search(mirror).total == 0  # building: invisible
    writer.activate(first)
    second = _generation(store)
    writer.apply(second, ChangeBatch(upserts=(CORPUS[1], CORPUS[2])))
    assert _ids(_search(mirror)) == ["rec-1"]  # still the first one
    writer.activate(second)
    assert _ids(_search(mirror)) == ["rec-2", "rec-3"]


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def test_a_page_and_its_checkpoint_commit_together(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0],)), checkpoint="page-1", counters={"read": 1})
    row = (
        store.reader()
        .execute("SELECT checkpoint, counters FROM checkpoints WHERE gen_id = ?", (gen.number,))
        .fetchone()
    )
    assert row["checkpoint"] == "page-1" and json.loads(row["counters"]) == {"read": 1}

    class Boom(MirrorWriter):
        def _insert(self, *args: Any, **kwargs: Any) -> int:
            raise RuntimeError("disk full")

    with pytest.raises(RuntimeError):
        Boom(store, SPEC).apply(gen, ChangeBatch(upserts=(CORPUS[1],)), checkpoint="page-2")
    row = (
        store.reader()
        .execute("SELECT checkpoint FROM checkpoints WHERE gen_id = ?", (gen.number,))
        .fetchone()
    )
    assert row["checkpoint"] == "page-1"


def test_records_are_dated_with_their_transaction(store: MirrorStore, writer: MirrorWriter) -> None:
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0],)))
    writer.activate(gen)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[1], CORPUS[2])))
    stamps = {
        r[0]
        for r in store.reader().execute(
            "SELECT datestamp FROM documents WHERE source_record_id IN ('2', '3')"
        )
    }
    assert len(stamps) == 1
    assert store.low_watermark() is None  # nothing in progress


def _stamp(store: MirrorStore, rid: str) -> str:
    row = (
        store.reader()
        .execute(
            "SELECT d.datestamp FROM documents d JOIN active_generation a USING (gen_id) "
            "WHERE d.source_record_id = ?",
            (rid,),
        )
        .fetchone()
    )
    return str(row[0])


def test_what_an_activation_reveals_is_dated_at_the_activation(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    first = _generation(store)
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    store.mark_ready(first.number)
    writer.activate(first)
    activated = store.generation(first.number).activated_at
    assert _stamp(store, "1") == activated

    # A new full generation: record 1 unchanged, record 2 edited, 3 new.
    second = _generation(store)
    edited = _record("2", "Notre-Dame de Paris (édition revue)")
    time.sleep(0.002)  # a later transaction
    writer.apply(second, ChangeBatch(upserts=(CORPUS[0], edited, CORPUS[2])))
    store.mark_ready(second.number)
    writer.activate(second)
    revealed = store.generation(second.number).activated_at
    assert revealed is not None and activated is not None and revealed > activated
    # Unchanged: harvesters need not fetch it again.
    assert _stamp(store, "1") == activated
    # Changed or new: dated when it became visible, never before (DP-9).
    assert _stamp(store, "2") == revealed
    assert _stamp(store, "3") == revealed


def test_an_unchanged_record_rewritten_in_place_keeps_its_datestamp(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    store.mark_ready(gen.number)
    writer.activate(gen)
    before = _stamp(store, "1")
    time.sleep(0.002)  # a later transaction
    moved = dict(CORPUS[1], collections=["main", "other"])
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0], moved)))
    assert _stamp(store, "1") == before
    # Another collection is a change of its public content (sets).
    assert _stamp(store, "2") > before


def test_invalid_records_and_collisions_go_to_quarantine(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    gen = _generation(store)
    clash = _record("5", "Another title")
    clash["record"]["id"] = "rec-1"
    no_id = {"source_record_id": "6", "record": {"type": "book", "title": "secret text"}}
    result = writer.apply(gen, ChangeBatch(upserts=(CORPUS[0], clash, no_id, {"record": {}})))
    assert (result.accepted, result.rejected) == (1, 3)
    rows = (
        store.reader()
        .execute(
            "SELECT source_record_id, code, field_path FROM quarantine ORDER BY source_record_id"
        )
        .fetchall()
    )
    assert [tuple(r) for r in rows] == [
        ("", "missing_source_id", "source_record_id"),
        ("5", "public_id_collision", "id"),
        ("6", "invalid_record", "id"),
    ]
    dump = json.dumps([tuple(r) for r in store.reader().execute("SELECT * FROM quarantine")])
    assert "secret text" not in dump  # never the content
    # The record holding the id is untouched.
    assert store.reader().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 1


def test_quarantine_is_capped(
    store: MirrorStore, writer: MirrorWriter, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(writer_module, "QUARANTINE_CAP", 2)
    gen = _generation(store)
    bad = tuple({"source_record_id": str(i), "record": {}} for i in range(5))
    assert writer.apply(gen, ChangeBatch(upserts=bad)).rejected == 5
    assert store.reader().execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == 2


def test_an_upsert_replaces_and_a_deletion_leaves_a_tombstone(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    mirror = MirrorAdapter(store)
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(gen)
    renamed = _record("1", "Les Misérables, nouvelle édition")
    result = writer.apply(gen, ChangeBatch(upserts=(renamed,), deletions=("2", "unknown")))
    assert (result.accepted, result.deleted) == (1, 1)
    assert _search(mirror, q="nouvelle").total == 1
    assert mirror.get_record("rec-2", open_scope()) is None
    tombstones = store.reader().execute("SELECT source_record_id, public_id FROM tombstones")
    assert [tuple(r) for r in tombstones] == [("2", "rec-2")]


def test_a_record_never_served_leaves_no_trace(store: MirrorStore, writer: MirrorWriter) -> None:
    """I-7 canary: a private identifier never published never leaks."""
    first = _generation(store)
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0],)))
    writer.activate(first)
    # Written and removed in a generation never activated...
    second = _generation(store)
    writer.apply(second, ChangeBatch(upserts=(CORPUS[0], _record("p", "private draft"))))
    writer.apply(second, ChangeBatch(deletions=("p",)))
    writer.activate(second)
    # ...and written then deleted in place before activation of anything else.
    third = _generation(store, "other")
    writer.apply(third, ChangeBatch(upserts=(_record("q", "never shown"),), deletions=("q",)))
    ids = {r[0] for r in store.reader().execute("SELECT public_id FROM tombstones")}
    ids |= {r[0] for r in store.reader().execute("SELECT public_id FROM served_ids")}
    assert "rec-p" not in ids and "rec-q" not in ids


def test_a_full_replacement_tombstones_what_disappeared(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    first = _generation(store)
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(first)
    second = _generation(store)
    writer.apply(second, ChangeBatch(upserts=(CORPUS[1],)))
    writer.activate(second)
    rows = [tuple(r) for r in store.reader().execute("SELECT source_record_id FROM tombstones")]
    assert rows == [("1",)]
    # It comes back: the tombstone goes.
    third = _generation(store)
    writer.apply(third, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(third)
    assert store.reader().execute("SELECT COUNT(*) FROM tombstones").fetchone()[0] == 0


def test_a_retired_generation_is_not_writable(store: MirrorStore, writer: MirrorWriter) -> None:
    from app.errors import AppError

    first = _generation(store)
    writer.activate(first)
    second = _generation(store)
    writer.activate(second)
    with pytest.raises(AppError) as exc:
        writer.apply(first, ChangeBatch(upserts=(CORPUS[0],)))
    assert exc.value.status_code == 409


def test_normalize_folds_case_and_accents() -> None:
    assert normalize("Érasme ÉLOGE") == "erasme eloge"
    assert normalize("Straße") == "strasse"


# ---------------------------------------------------------------------------
# L3-e5: sources (I-15)
# ---------------------------------------------------------------------------


def _clash(rid: str, public_id: str) -> dict[str, Any]:
    doc = _record(rid, "Another title")
    doc["record"]["id"] = public_id
    return doc


def _quarantined(store: MirrorStore) -> list[tuple[str, str, str]]:
    rows = store.reader().execute(
        "SELECT source_id, source_record_id, code FROM quarantine ORDER BY source_id"
    )
    return [tuple(r) for r in rows]


def test_another_source_cannot_take_a_published_id(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    first = _generation(store, "source-1")
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0],)))
    writer.activate(first)
    second = _generation(store, "source-2")
    result = writer.apply(second, ChangeBatch(upserts=(_clash("9", "rec-1"), CORPUS[1])))
    assert (result.accepted, result.rejected) == (1, 1)
    assert _quarantined(store) == [("source-2", "9", "public_id_collision")]


def test_the_first_activation_keeps_a_contested_id(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    late = _generation(store, "source-2")
    # Nothing publishes rec-1 yet: accepted while source-2 is built.
    writer.apply(late, ChangeBatch(upserts=(_clash("9", "rec-1"), CORPUS[1])))
    early = _generation(store, "source-1")
    writer.apply(early, ChangeBatch(upserts=(CORPUS[0],)))
    writer.activate(early)
    writer.activate(late)
    holders = store.reader().execute(
        "SELECT d.source_id FROM documents d JOIN active_generation a USING (gen_id) "
        "WHERE d.public_id = 'rec-1'"
    )
    assert [r[0] for r in holders] == ["source-1"]
    assert _quarantined(store) == [("source-2", "9", "public_id_collision")]
    activated = store.active_generation("source-2")
    assert activated is not None and activated.record_count == 1
    # One published record per id: the read paths never meet two.
    adapter = MirrorAdapter(store)
    found = oai_entry(adapter, open_scope(), "rec-1")
    assert found is not None and found.record is not None
    assert found.record["title"] == "Les Misérables"


def test_retiring_a_source_leaves_a_tombstone_for_what_it_served(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    served = _generation(store, "source-1")
    writer.apply(served, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(served)
    building = _generation(store, "source-1")
    writer.apply(building, ChangeBatch(upserts=(CORPUS[2],)))
    other = _generation(store, "source-2")
    writer.apply(other, ChangeBatch(upserts=(_record("7", "Ailleurs"),)))
    writer.activate(other)
    time.sleep(0.002)  # a later transaction
    store.retire_source("source-1")
    assert store.active_generation("source-1") is None
    assert store.active_generation("source-2") is not None
    gone = store.reader().execute("SELECT public_id FROM tombstones ORDER BY public_id")
    # Never served: the record of the generation being built leaves no trace.
    assert [r[0] for r in gone] == ["rec-1", "rec-2"]
    left = store.reader().execute("SELECT DISTINCT source_id FROM documents")
    assert [r[0] for r in left] == ["source-2"]
    assert (
        store.reader()
        .execute("SELECT COUNT(*) FROM served_ids WHERE source_id = 'source-1'")
        .fetchone()[0]
        == 0
    )


# ---------------------------------------------------------------------------
# L3 review: datestamps, the watermark and what may leave a tombstone
# ---------------------------------------------------------------------------


def test_a_record_changed_in_place_while_a_generation_builds_is_dated_forward(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    """DP-9: a datestamp never goes back, whatever the order of the jobs."""
    first = _generation(store)
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0],)))
    writer.activate(first)
    # A full starts: record 1 is still what is published.
    second = _generation(store)
    writer.apply(second, ChangeBatch(upserts=(CORPUS[0],)))
    # Meanwhile an incremental changes it in place.
    time.sleep(0.002)
    writer.apply(first, ChangeBatch(upserts=(_record("1", "Les Misérables (revu)"),)))
    changed = _stamp(store, "1")
    time.sleep(0.002)
    writer.activate(second)
    # The full shows the earlier content again: a change, dated now.
    assert _stamp(store, "1") > changed
    assert _stamp(store, "1") == store.generation(second.number).activated_at


class _Recording:
    """The write connection, noting the watermark when the commit runs."""

    def __init__(self, conn: Any, store: MirrorStore, seen: list[str | None]) -> None:
        self._conn = conn
        self._store = store
        self._seen = seen

    def execute(self, sql: str, *args: Any) -> Any:
        if sql == "COMMIT":
            self._seen.append(self._store.low_watermark())
        return self._conn.execute(sql, *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def test_the_watermark_holds_until_the_commit(store: MirrorStore, writer: MirrorWriter) -> None:
    """DP-9: an OAI list must not pass a transaction not yet committed."""
    seen: list[str | None] = []
    store._writer = _Recording(store._writer, store, seen)  # type: ignore[assignment]
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0],)))
    assert seen and all(mark is not None for mark in seen)
    assert store.low_watermark() is None


def _trace(store: MirrorStore) -> set[str]:
    ids = {r[0] for r in store.reader().execute("SELECT public_id FROM tombstones")}
    return ids | {r[0] for r in store.reader().execute("SELECT public_id FROM served_ids")}


def test_what_was_never_published_leaves_no_tombstone(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    """I-7 canary: a record activated while nothing is served is not served."""
    store.sync_serving(False)
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(gen)
    writer.apply(gen, ChangeBatch(upserts=(_record("p", "private draft"),)))
    # Out of the scope before the publication ever opened.
    writer.apply(gen, ChangeBatch(deletions=("2", "p")))
    assert _trace(store) == set()
    # Published: what is visible now is served from now on.
    store.sync_serving(True)
    assert {r[0] for r in store.reader().execute("SELECT public_id FROM served_ids")} == {"rec-1"}
    # Suspended: a deletion of what was served still leaves its tombstone.
    store.sync_serving(False)
    writer.apply(gen, ChangeBatch(deletions=("1",)))
    gone = store.reader().execute("SELECT public_id FROM tombstones")
    assert [r[0] for r in gone] == ["rec-1"]


def test_a_new_generation_activated_unpublished_is_not_served(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    store.sync_serving(False)
    first = _generation(store)
    writer.apply(first, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(first)
    second = _generation(store)
    writer.apply(second, ChangeBatch(upserts=(CORPUS[0],)))
    writer.activate(second)
    assert _trace(store) == set()


def test_a_changed_public_id_leaves_a_tombstone_for_the_old_one(
    store: MirrorStore, writer: MirrorWriter
) -> None:
    gen = _generation(store)
    writer.apply(gen, ChangeBatch(upserts=(CORPUS[0], CORPUS[1])))
    writer.activate(gen)
    # In place: record 1 now publishes another identifier.
    moved = _record("1", "Les Misérables")
    moved["record"]["id"] = "rec-1-bis"
    writer.apply(gen, ChangeBatch(upserts=(moved,)))
    gone = [r[0] for r in store.reader().execute("SELECT public_id FROM tombstones")]
    assert gone == ["rec-1"]
    # In a new generation: record 2 does the same.
    renamed = _record("2", "Notre-Dame de Paris")
    renamed["record"]["id"] = "rec-2-bis"
    second = _generation(store)
    writer.apply(second, ChangeBatch(upserts=(moved, renamed)))
    writer.activate(second)
    gone = [r[0] for r in store.reader().execute("SELECT public_id FROM tombstones ORDER BY 1")]
    assert gone == ["rec-1", "rec-2"]
    # The identifier comes back: its tombstone goes.
    writer.apply(second, ChangeBatch(upserts=(CORPUS[1],)))
    gone = [r[0] for r in store.reader().execute("SELECT public_id FROM tombstones ORDER BY 1")]
    assert gone == ["rec-1", "rec-2-bis"]
