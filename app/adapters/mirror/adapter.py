"""Public reads on the mirror store (decision D-1, SEC-12).

The store holds the public projection already mapped and filtered, so a
document read here *is* the published Record. Every query:

* joins ``active_generation``: a generation half written is never read;
* applies the publication scope as the published collections the record
  carries (``@collection``; none in scope matches nothing: fail closed),
  query parameters reading their public field (``language`` →
  ``languages``);
* matches text through :func:`~app.store.writer.fts_query` (words only,
  quoted, ANDed), ranks with ``bm25(fts, 3.0, 1.0)`` and breaks ties on
  ``(source_id, source_record_id)``;
* binds every value as a parameter; the only SQL built from the request
  is column names taken from a closed list;
* runs in one read transaction (:meth:`MirrorAdapter.snapshot`): the
  count, the page and the facets of one search, an OAI page or a
  GetRecord read the same commit, whatever is activated or purged
  meanwhile (WAL snapshot).
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from app.adapters.base import AliasLayout
from app.connectors.contracts import (
    Capabilities,
    Checkpoint,
    Document,
    FacetCounts,
    HarvestPage,
    HarvestSession,
    SearchPage,
    SyncWindow,
)
from app.connectors.errors import ConnectorError
from app.errors import AppError
from app.publication.models import FILTER_PARAM_FIELDS, FLAG_PARAM_FIELDS
from app.publication.scope import AuthorizedQuery, AuthorizedSuggestion, PublicationScope
from app.store.mirror import MirrorStore
from app.store.writer import COLLECTION_FIELD, fts_query, normalize

MAX_BUCKETS = 100
_ACTIVE = (
    "documents d JOIN active_generation a ON a.gen_id = d.gen_id AND a.source_id = d.source_id"
)
# Ranked by relevance: bm25 is computed in the full-text scan itself. A
# correlated bm25 subquery per row ran one MATCH per hit (seconds for a
# common word on 250 000 records, decision I-14).
_RANKED = (
    "fts JOIN documents d ON d.rowid = fts.rowid "
    "JOIN active_generation a ON a.gen_id = d.gen_id AND a.source_id = d.source_id"
)
_RELEVANCE = "bm25(fts, 3.0, 1.0)"


class _Where:
    """A WHERE clause and its bound parameters, built clause by clause."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.params: list[Any] = []
        # The index of the full-text clause in ``parts``, if any.
        self.match_part: int | None = None

    def values(self, field: str, values: list[Any] | tuple[Any, ...]) -> None:
        norms = [normalize(_text(v)) for v in values]
        if not norms:
            self.parts.append("0")
            return
        marks = ",".join("?" * len(norms))
        self.parts.append(
            "EXISTS (SELECT 1 FROM doc_values v WHERE v.rowid = d.rowid "  # noqa: S608 - only ?
            f"AND v.field = ? AND v.value_norm IN ({marks}))"
        )
        self.params.extend([field, *norms])

    def sql(self) -> str:
        return " AND ".join(self.parts) if self.parts else "1"


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _scope(where: _Where, scope: PublicationScope) -> None:
    """The scope on the store: the published collections, by id (D-1, D-3).

    Visibility and collection predicates were applied before storage
    (I-6): a stored record carries the collections it matched. No
    collection in scope matches nothing (fail closed).
    """
    where.values(COLLECTION_FIELD, scope.collections)


def _field(param: str) -> str:
    """The public field a query parameter reads (``language`` → ``languages``)."""
    return FILTER_PARAM_FIELDS.get(param) or FLAG_PARAM_FIELDS.get(param) or param


class MirrorAdapter:
    """:class:`~app.connectors.contracts.ReadAdapter` over the mirror store."""

    def __init__(
        self,
        store: MirrorStore | Callable[[], MirrorStore],
        *,
        max_buckets_per_facet: int = MAX_BUCKETS,
        guard: Callable[[], None] | None = None,
    ) -> None:
        # A callable opens the store on first use (the container's, with its
        # local-disk check and instance lock), not when the adapter is built.
        self._store_ref = store
        self.max_buckets_per_facet = max(1, int(max_buckets_per_facet))
        # Raises when the store must not serve now (I-15): checked before
        # every public read, so the publication is whole or not served.
        self._guard = guard

    def check_servable(self) -> None:
        if self._guard is not None:
            self._guard()

    @property
    def store(self) -> MirrorStore:
        ref = self._store_ref
        return ref if isinstance(ref, MirrorStore) else ref()

    @property
    def _db(self) -> sqlite3.Connection:
        return self.store.reader()

    @contextlib.contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """This thread's reader inside one read transaction.

        Under WAL, every query of the transaction reads the commit its
        first query saw: an activation or a purge between two of them is
        invisible, so a read never mixes two generations nor finds a row
        it listed gone. Nested calls share the outer transaction.
        """
        db = self._db
        if db.in_transaction:
            yield db
            return
        db.execute("BEGIN")
        try:
            yield db
        except BaseException:
            with contextlib.suppress(sqlite3.Error):
                db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")

    # -- filters -----------------------------------------------------------

    def _where(self, authorized: AuthorizedQuery) -> tuple[_Where, str | None]:
        query = authorized.query
        where = _Where()
        _scope(where, authorized.scope)
        match = fts_query(query.q) if query.q else None
        if query.q and match is None:
            where.parts.append("0")  # punctuation only: nothing matches
        if match is not None:
            where.match_part = len(where.parts)
            where.parts.append("d.rowid IN (SELECT rowid FROM fts WHERE fts MATCH ?)")
            where.params.append(match)
        for name, values in sorted(query.filters.items()):
            where.values(_field(name), values)
        for flag, value in (("has_digital", query.has_digital), ("has_iiif", query.has_iiif)):
            if value is not None:
                where.values(_field(flag), [value])
        # Interval overlap on the record's own [start, end] (as engines do).
        if query.date_to:
            where.parts.append("d.date_start IS NOT NULL AND d.date_start <= ?")
            where.params.append(query.date_to)
        if query.date_from:
            where.parts.append("d.date_end IS NOT NULL AND d.date_end >= ?")
            where.params.append(query.date_from)
        return where, match

    @staticmethod
    def _order(sort: str | None, match: str | None) -> tuple[str, list[Any]]:
        tiebreak = "d.source_id, d.source_record_id"
        if sort and sort != "relevance":
            name, _, direction = sort.rpartition("_")
            if direction not in {"asc", "desc"} or not name:
                raise AppError("forbidden", "Sort is not allowed", {"sort": sort})
            order = "ASC" if direction == "asc" else "DESC"
            # Fixed columns for the normalized keys; any other approved sort
            # reads its smallest normalized value. NULLs always last.
            if name == "title":
                return f"d.sort_title IS NULL, d.sort_title {order}, {tiebreak}", []
            if name == "date":
                column = "d.date_start" if order == "ASC" else "COALESCE(d.date_end, d.date_start)"
                return f"{column} IS NULL, {column} {order}, {tiebreak}", []
            key = (
                "(SELECT MIN(v.value_norm) FROM doc_values v "
                "WHERE v.rowid = d.rowid AND v.field = ?)"
            )
            return f"{key} IS NULL, {key} {order}, {tiebreak}", [name, name]
        if match is not None:
            # Read from _RANKED, where the full-text scan gives bm25.
            return f"{_RELEVANCE}, {tiebreak}", []
        return tiebreak, []

    # -- reads -------------------------------------------------------------

    def search(self, query: AuthorizedQuery) -> SearchPage:
        self.check_servable()
        where, match = self._where(query)
        q = query.query
        order, order_params = self._order(q.sort, match)
        offset = (q.page - 1) * q.page_size
        source, condition = _ACTIVE, where.sql()
        if order.startswith(_RELEVANCE) and where.match_part is not None:
            parts = list(where.parts)
            parts[where.match_part] = "fts MATCH ?"  # same bound parameter
            source, condition = _RANKED, " AND ".join(parts)
        with self.snapshot() as db:
            total = int(
                db.execute(
                    f"SELECT COUNT(*) FROM {_ACTIVE} WHERE {where.sql()}",  # noqa: S608
                    where.params,
                ).fetchone()[0]
            )
            rows = db.execute(
                f"SELECT d.record_json FROM {source} WHERE {condition} "  # noqa: S608
                f"ORDER BY {order} LIMIT ? OFFSET ?",
                [*where.params, *order_params, q.page_size, offset],
            ).fetchall()
            facets = self._facets(where, q.facets) if q.facets else {}
        documents = tuple(json.loads(r[0]) for r in rows)
        return SearchPage(documents=documents, total=total, total_exact=True, facets=facets)

    def _facets(self, where: _Where, names: list[str]) -> FacetCounts:
        out: FacetCounts = {}
        with self.snapshot() as db:
            for name in names:
                field = _field(name)
                rows = db.execute(
                    f"SELECT v.value, COUNT(DISTINCT v.rowid) AS n FROM doc_values v "  # noqa: S608
                    f"WHERE v.field = ? AND v.rowid IN (SELECT d.rowid FROM {_ACTIVE} "
                    f"WHERE {where.sql()}) GROUP BY v.value ORDER BY n DESC, v.value LIMIT ?",
                    [field, *where.params, self.max_buckets_per_facet],
                ).fetchall()
                out[name] = {str(r[0]): int(r[1]) for r in rows}
        return out

    def get_facets(self, query: AuthorizedQuery) -> FacetCounts:
        self.check_servable()
        where, _ = self._where(query)
        return self._facets(where, query.query.facets)

    def get_record(self, record_id: str, scope: PublicationScope) -> Document | None:
        """Out of scope and missing are the same ``None`` (SEC-03)."""
        self.check_servable()
        where = _Where()
        where.parts.append("d.public_id = ?")
        where.params.append(record_id)
        _scope(where, scope)
        rows = self._db.execute(
            f"SELECT d.record_json FROM {_ACTIVE} WHERE {where.sql()} LIMIT 2",  # noqa: S608
            where.params,
        ).fetchall()
        if len(rows) > 1:  # pragma: no cover - the writer quarantines a contested id
            # The store keeps one published record per id (I-15): two mean
            # the invariant broke, and no record is picked silently.
            raise AppError(
                "store_corrupt", "Several published records share this id", status_code=500
            )
        return json.loads(rows[0][0]) if rows else None

    def suggest(self, suggestion: AuthorizedSuggestion) -> list[Document]:
        """Values of the suggestion field starting with the prefix, by frequency.

        One minimal document ``{field: value}`` per distinct value (L2-a).
        """
        self.check_servable()
        prefix = normalize(suggestion.prefix)
        if not prefix:
            return []
        field = suggestion.public_field
        where = _Where()
        _scope(where, suggestion.scope)
        rows = self._db.execute(
            "SELECT v.value, COUNT(DISTINCT v.rowid) AS n FROM doc_values v "  # noqa: S608
            "WHERE v.field = ? AND v.value_norm >= ? AND v.value_norm < ? "
            f"AND v.rowid IN (SELECT d.rowid FROM {_ACTIVE} WHERE {where.sql()}) "
            "GROUP BY v.value ORDER BY n DESC, v.value LIMIT ?",
            [field, prefix, prefix + "\U0010ffff", *where.params, int(suggestion.limit)],
        ).fetchall()
        return [{field: str(r[0])} for r in rows]

    def capabilities(self) -> Capabilities:
        return Capabilities(
            text_search=True,
            lookup=True,
            filters=True,
            facets=True,
            sorts=True,
            suggest=True,
            date_range=True,
            enumeration=True,
            exact_totals=True,
            deletions=True,
            max_depth=None,
            visibility="public_surface",
            evidence=("product=silene-mirror", f"collection_field={COLLECTION_FIELD}"),
        )

    # -- administration (BackendAdapter) -----------------------------------

    def _active(self) -> list[tuple[str, int]]:
        rows = self._db.execute(
            "SELECT a.source_id, g.record_count FROM active_generation a "
            "JOIN generations g USING (gen_id) ORDER BY a.source_id"
        ).fetchall()
        return [(str(r[0]), int(r[1])) for r in rows]

    def detect(self) -> dict[str, Any]:
        return {
            "product": "silene-mirror",
            "version": {"number": sqlite3.sqlite_version},
        }

    def health(self) -> dict[str, Any]:
        active = self._active()
        return {
            "status": "green" if active else "yellow",
            "sources": len(active),
            "records": sum(count for _, count in active),
        }

    def ready(self) -> bool:
        """The store opens, publishes a source and may serve it (no engine call)."""
        try:
            self.check_servable()
            return bool(self._active())
        except (AppError, sqlite3.Error):
            return False

    def list_sources(self) -> list[str]:
        return [source for source, _ in self._active()]

    def scan_fields(self) -> dict[str, Any]:
        """The store holds public records: there is no engine mapping to scan."""
        return {}

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        return {}

    def alias_layout(self, identifier_field: str | None) -> AliasLayout:
        return AliasLayout(indices=())

    def translate_query(self, query: AuthorizedQuery) -> dict[str, Any]:
        """The WHERE clause and its bound values (admin debugging only)."""
        where, match = self._where(query)
        return {"store": "mirror", "where": where.sql(), "params": where.params, "match": match}

    # -- harvest contract: the store is read by its own OAI path (I-15) -----

    def _no_engine_harvest(self) -> ConnectorError:
        return ConnectorError(
            "unsupported", "Silene's own store is harvested through its OAI listing"
        )

    def begin(
        self,
        scope: PublicationScope,
        window: SyncWindow,
        *,
        datestamp_field: str,
        page_size: int,
    ) -> HarvestSession:
        raise self._no_engine_harvest()

    def next(self, session: HarvestSession, checkpoint: Checkpoint | None) -> HarvestPage:
        raise self._no_engine_harvest()

    def datestamp_stats(self, datestamp_field: str, scope: PublicationScope) -> dict[str, Any]:
        raise self._no_engine_harvest()

    def record_datestamp(self, document: Document, datestamp_field: str) -> Any | None:
        raise self._no_engine_harvest()


@dataclass(frozen=True)
class OaiEntry:
    """One line of an OAI list: a published record, or a deletion (I-7)."""

    public_id: str
    datestamp: str
    # ``None`` for a deleted record.
    record: Document | None
    collections: tuple[str, ...]

    @property
    def cursor(self) -> tuple[str, str, int]:
        return (self.datestamp, self.public_id, 0 if self.record is not None else 1)


@dataclass(frozen=True)
class OaiWindow:
    """``[from_inclusive, until_exclusive)`` on the commit datestamp (DP-9)."""

    until_exclusive: str
    from_inclusive: str | None = None
    collection: str | None = None


def _keyset(columns: tuple[str, str], *, inclusive: bool) -> str:
    """``(datestamp, id)`` after the cursor, as a row value an index can range on."""
    op = ">=" if inclusive else ">"
    return f"({columns[0]}, {columns[1]}) {op} (?, ?)"


def _collections(db: sqlite3.Connection, rowids: list[int]) -> dict[int, tuple[str, ...]]:
    """The collections each of ``rowids`` carries, by row."""
    found: dict[int, list[str]] = {rid: [] for rid in rowids}
    if rowids:
        marks = ",".join("?" * len(rowids))
        for rid, value in db.execute(
            f"SELECT rowid, value FROM doc_values WHERE field = ? "  # noqa: S608 - only ?
            f"AND rowid IN ({marks}) ORDER BY rowid, value",
            [COLLECTION_FIELD, *rowids],
        ):
            found[int(rid)].append(str(value))
    return {rid: tuple(values) for rid, values in found.items()}


def oai_entries(
    adapter: MirrorAdapter,
    scope: PublicationScope,
    window: OaiWindow,
    *,
    after: tuple[str, str, int] | None,
    limit: int,
    count: bool = True,
) -> tuple[list[OaiEntry], int | None]:
    """Records and tombstones of ``window``, in ``(datestamp, id)`` order.

    Returns one page after the ``after`` cursor and, with ``count``, the
    size of the whole list (a resumed page carries it in its token: it is
    not counted again). A deletion carries no collection (I-7 keeps the
    identifier and the date only), so it is listed in every list, sets
    included (I-15): a harvester of one set must learn that a record it
    holds is gone.

    Each active generation and the tombstones are read from the cursor on
    (keyset, no OFFSET), at most ``limit`` rows each, and merged; the page,
    its records and the count come from one snapshot.
    """
    limit = max(1, int(limit))
    live = _Where()
    _scope(live, scope)
    if window.collection is not None:
        live.values(COLLECTION_FIELD, [window.collection])
    live.parts.append("d.datestamp < ?")
    live.params.append(window.until_exclusive)
    gone = _Where()
    gone.parts.append("t.deleted_at < ?")
    gone.params.append(window.until_exclusive)
    if window.from_inclusive is not None:
        live.parts.append("d.datestamp >= ?")
        live.params.append(window.from_inclusive)
        gone.parts.append("t.deleted_at >= ?")
        gone.params.append(window.from_inclusive)
    live_after = gone_after = ""
    cursor: list[Any] = []
    if after is not None:
        stamp, public_id, was_gone = after
        cursor = [stamp, public_id]
        # (stamp, id, 0) sorts before (stamp, id, 1): past a record, the
        # deletion of the same id and date is still ahead.
        live_after = " AND " + _keyset(("d.datestamp", "d.public_id"), inclusive=False)
        gone_after = " AND " + _keyset(("t.deleted_at", "t.public_id"), inclusive=not was_gone)
    with adapter.snapshot() as db:
        total: int | None = None
        if count:
            total = int(
                db.execute(
                    f"SELECT (SELECT COUNT(*) FROM {_ACTIVE} WHERE {live.sql()}) "  # noqa: S608
                    f"+ (SELECT COUNT(*) FROM tombstones t WHERE {gone.sql()})",
                    [*live.params, *gone.params],
                ).fetchone()[0]
            )
        # (datestamp, id, gone, rowid, record_json)
        rows: list[tuple[str, str, int, int | None, str | None]] = []
        generations = db.execute(
            "SELECT source_id, gen_id FROM active_generation ORDER BY source_id"
        ).fetchall()
        for source_id, gen_id in generations:
            rows.extend(
                (str(r[0]), str(r[1]), 0, int(r[2]), str(r[3]))
                for r in db.execute(
                    "SELECT d.datestamp, d.public_id, d.rowid, d.record_json "  # noqa: S608
                    f"FROM documents d WHERE d.gen_id = ? AND d.source_id = ? "
                    f"AND {live.sql()}{live_after} "
                    "ORDER BY d.datestamp, d.public_id LIMIT ?",
                    [gen_id, source_id, *live.params, *cursor, limit],
                )
            )
        rows.extend(
            (str(r[0]), str(r[1]), 1, None, None)
            for r in db.execute(
                "SELECT t.deleted_at, t.public_id FROM tombstones t "  # noqa: S608
                f"WHERE {gone.sql()}{gone_after} "
                "ORDER BY t.deleted_at, t.public_id LIMIT ?",
                [*gone.params, *cursor, limit],
            )
        )
        rows.sort(key=lambda row: (row[0], row[1], row[2]))
        page = rows[:limit]
        collections = _collections(db, [row[3] for row in page if row[3] is not None])
    entries = [
        OaiEntry(public_id, stamp, None, ())
        if rid is None or record_json is None
        else OaiEntry(public_id, stamp, json.loads(record_json), collections[rid])
        for stamp, public_id, _, rid, record_json in page
    ]
    return entries, total


def oai_entry(adapter: MirrorAdapter, scope: PublicationScope, public_id: str) -> OaiEntry | None:
    """GetRecord: the published record, else its tombstone, else ``None``."""
    where = _Where()
    where.parts.append("d.public_id = ?")
    where.params.append(public_id)
    _scope(where, scope)
    with adapter.snapshot() as db:
        rows = db.execute(
            f"SELECT d.rowid, d.datestamp, d.record_json FROM {_ACTIVE} "  # noqa: S608
            f"WHERE {where.sql()} LIMIT 2",
            where.params,
        ).fetchall()
        if len(rows) > 1:  # pragma: no cover - the writer quarantines a contested id (I-15)
            raise AppError(
                "store_corrupt", "Several published records share this id", status_code=500
            )
        if rows:
            rid, stamp, record_json = rows[0]
            collections = _collections(db, [int(rid)])[int(rid)]
            return OaiEntry(public_id, str(stamp), json.loads(record_json), collections)
        gone = db.execute(
            "SELECT deleted_at FROM tombstones WHERE public_id = ? "
            "ORDER BY deleted_at DESC LIMIT 1",
            (public_id,),
        ).fetchone()
    return OaiEntry(public_id, str(gone[0]), None, ()) if gone is not None else None


def oai_earliest(adapter: MirrorAdapter) -> str | None:
    row = adapter._db.execute(
        f"SELECT MIN(stamp) FROM (SELECT MIN(d.datestamp) AS stamp FROM {_ACTIVE} "  # noqa: S608
        "UNION ALL SELECT MIN(deleted_at) FROM tombstones)"
    ).fetchone()
    return str(row[0]) if row and row[0] else None
