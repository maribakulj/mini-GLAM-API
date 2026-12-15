"""Writing published records to the mirror store (decision D-1).

:class:`MirrorWriter` is the :class:`~app.connectors.contracts.OwnedIndexWriter`
of the store. It receives the **public projection**: each upsert is
``{"source_record_id": ..., "record": <public Record>, "collections": [...]}``,
already mapped and filtered by the publication (SEC-04). It never sees a
source record, and it indexes only what :class:`IndexSpec` approves.

* a batch is one transaction: rows, index entries, tombstones and the
  checkpoint commit together;
* a record is dated with the transaction's start time (DP-9);
* an invalid record or a ``public_id`` already held by another record goes
  to quarantine (identifier, code, field path; never the content), capped
  at :data:`QUARANTINE_CAP` rows per generation (MAP-04);
* a deletion on the active generation, or a record that now publishes
  another identifier, leaves a tombstone only for an identifier served
  while the publication was open (I-7 anti-leak guard);
* in a generation being built, a record keeps the datestamp of the same
  public content published when it is written, and anything else waits
  for its activation to be dated (:meth:`MirrorStore.activate`, DP-9).
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.connectors.contracts import ApplyResult, ChangeBatch, Document, Generation
from app.errors import AppError
from app.store.mirror import COLLECTION_FIELD, QUARANTINE_CAP, MirrorStore

__all__ = ["COLLECTION_FIELD", "IndexSpec", "MirrorWriter", "fts_query", "normalize"]
_ID_MAX = 512


def normalize(value: str) -> str:
    """Casefold, NFKD without combining marks: what sorts and matches compare."""
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).strip()


@dataclass(frozen=True)
class IndexSpec:
    """Which public fields the store indexes, from the publication matrix.

    ``search``: full text (``title`` goes to the weighted ``title``
    column, the rest to ``text``); ``values``: exact values for filters,
    facets, suggestions and sorts. A field in neither is only displayed.
    """

    search: tuple[str, ...] = ("title",)
    values: tuple[str, ...] = ()


@dataclass
class Counters:
    accepted: int = 0
    rejected: int = 0
    deleted: int = 0
    quarantined: list[tuple[str, str, str | None]] = field(default_factory=list)


def _lookup(record: Mapping[str, Any], path: str) -> Any:
    node: Any = record
    for part in path.split("."):
        if not isinstance(node, Mapping):
            return None
        node = node.get(part)
    return node


def _strings(value: Any) -> list[str]:
    """Indexable strings of a public value (lists flattened, labels read)."""
    if value is None:
        return []
    if isinstance(value, bool):
        return ["true" if value else "false"]
    if isinstance(value, (str, int, float)):
        text = str(value).strip()
        return [text] if text else []
    if isinstance(value, Mapping):
        for key in ("label", "display", "value"):
            if isinstance(value.get(key), str):
                return _strings(value[key])
        return []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(_strings(item))
        return out
    return []


def _date_bound(record: Mapping[str, Any], key: str) -> str | None:
    value = _lookup(record, f"date.{key}")
    return str(value) if isinstance(value, (str, int)) and str(value).strip() else None


# The datestamp of a record not yet visible: set at activation (DP-9).
PENDING_DATESTAMP = ""


class MirrorWriter:
    """The store's :class:`~app.connectors.contracts.OwnedIndexWriter`."""

    def __init__(self, store: MirrorStore, spec: IndexSpec) -> None:
        self.store = store
        self.spec = spec

    # -- one record --------------------------------------------------------

    def _problem(self, doc: Document) -> tuple[str, str, str | None] | None:
        source_record_id = doc.get("source_record_id")
        if not isinstance(source_record_id, str) or not source_record_id.strip():
            return ("", "missing_source_id", "source_record_id")
        record = doc.get("record")
        if not isinstance(record, Mapping):
            return (source_record_id, "invalid_record", "record")
        public_id = record.get("id")
        if not isinstance(public_id, str) or not public_id.strip() or len(public_id) > _ID_MAX:
            return (source_record_id, "invalid_record", "id")
        if not isinstance(record.get("type"), str) or not record["type"]:
            return (source_record_id, "invalid_record", "type")
        return None

    @staticmethod
    def _unchanged_since(
        conn: sqlite3.Connection, gen_id: int | None, source: str, doc: Document
    ) -> str | None:
        """The datestamp of the same public content in ``gen_id``, if unchanged.

        A record keeps its datestamp until its public content (the record
        and the collections it belongs to) changes: an overlapping
        incremental or a daily full re-check does not make OAI harvesters
        download it again (DP-9, I-7).
        """
        if gen_id is None:
            return None
        row = conn.execute(
            "SELECT rowid, record_json, datestamp FROM documents "
            "WHERE gen_id = ? AND source_id = ? AND source_record_id = ?",
            (gen_id, source, doc["source_record_id"]),
        ).fetchone()
        if row is None or row[1] != json.dumps(doc["record"], ensure_ascii=False, sort_keys=True):
            return None
        stored = {
            str(r[0])
            for r in conn.execute(
                "SELECT value FROM doc_values WHERE rowid = ? AND field = ?",
                (row[0], COLLECTION_FIELD),
            )
        }
        if stored != set(_strings(doc.get("collections"))):
            return None
        return str(row[2])

    def _insert(self, conn: sqlite3.Connection, gen: Generation, doc: Document, stamp: str) -> int:
        record: Mapping[str, Any] = doc["record"]
        title = " ".join(_strings(record.get("title")))
        text = " ".join(
            " ".join(_strings(_lookup(record, name)))
            for name in self.spec.search
            if name != "title"
        )
        sort_title = normalize(title) if title else None
        cursor = conn.execute(
            "INSERT INTO documents (gen_id, source_id, source_record_id, public_id, "
            "record_json, datestamp, source_version, sort_title, date_start, date_end) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                gen.number,
                gen.source,
                doc["source_record_id"],
                record["id"],
                json.dumps(record, ensure_ascii=False, sort_keys=True),
                stamp,
                doc.get("source_version"),
                sort_title,
                _date_bound(record, "start"),
                _date_bound(record, "end"),
            ),
        )
        rowid = int(cursor.lastrowid or 0)
        conn.execute(
            "INSERT INTO fts (rowid, title, text) VALUES (?, ?, ?)",
            (rowid, title if "title" in self.spec.search else "", text),
        )
        values: list[tuple[int, str, str, str]] = []
        for name in self.spec.values:
            for value in dict.fromkeys(_strings(_lookup(record, name))):
                values.append((rowid, name, value, normalize(value)))
        for collection in dict.fromkeys(_strings(doc.get("collections"))):
            values.append((rowid, COLLECTION_FIELD, collection, normalize(collection)))
        conn.executemany(
            "INSERT INTO doc_values (rowid, field, value, value_norm) VALUES (?, ?, ?, ?)",
            values,
        )
        return rowid

    @staticmethod
    def _remove(conn: sqlite3.Connection, gen: Generation, source_record_id: str) -> str | None:
        row = conn.execute(
            "SELECT rowid, public_id FROM documents WHERE gen_id = ? AND source_id = ? "
            "AND source_record_id = ?",
            (gen.number, gen.source, source_record_id),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM fts WHERE rowid = ?", (row["rowid"],))
        conn.execute("DELETE FROM documents WHERE rowid = ?", (row["rowid"],))
        return str(row["public_id"])

    # -- the contract ------------------------------------------------------

    def apply(
        self,
        generation: Generation,
        changes: ChangeBatch,
        *,
        checkpoint: str | None = None,
        counters: Mapping[str, int] | None = None,
    ) -> ApplyResult:
        """One page: upserts, deletions and the checkpoint, in one transaction."""
        state = self.store.generation(generation.number)
        if state.source_id != generation.source or state.state not in {"building", "active"}:
            raise AppError(
                "conflict",
                f"Generation {generation.number} of {generation.source} is not writable",
                status_code=409,
            )
        in_place = state.state == "active"
        # What a record is compared with to keep its datestamp: its own row
        # in place, the active generation's while a new one is built (the
        # activation checks it still holds).
        reference = generation.number if in_place else None
        if not in_place:
            active = self.store.active_generation(generation.source)
            reference = active.gen_id if active is not None else None
        result = Counters()
        with self.store.write() as conn:
            stamp = self.store.transaction_time or ""
            # In a generation being built, new or changed content is dated
            # when the activation reveals it (PENDING_DATESTAMP, DP-9).
            new_stamp = stamp if in_place else PENDING_DATESTAMP
            for doc in changes.upserts:
                problem = self._problem(doc)
                if problem is None:
                    # Another record already holds this id, in this generation
                    # or published by another source: quarantine, never
                    # overwrite (D-1, I-15); the record's own row is kept.
                    holder = conn.execute(
                        "SELECT 1 FROM documents WHERE gen_id = ? AND public_id = ? "
                        "AND source_record_id != ? UNION ALL "
                        "SELECT 1 FROM active_generation a JOIN documents o "
                        "ON o.gen_id = a.gen_id WHERE a.source_id != ? AND o.public_id = ? "
                        "LIMIT 1",
                        (
                            generation.number,
                            doc["record"]["id"],
                            doc["source_record_id"],
                            generation.source,
                            doc["record"]["id"],
                        ),
                    ).fetchone()
                    if holder is not None:
                        problem = (doc["source_record_id"], "public_id_collision", "id")
                if problem is not None:
                    result.rejected += 1
                    result.quarantined.append(problem)
                    continue
                kept = self._unchanged_since(conn, reference, generation.source, doc)
                before = self._remove(conn, generation, doc["source_record_id"])
                self._insert(conn, generation, doc, kept or new_stamp)
                result.accepted += 1
                if in_place:
                    public_id = doc["record"]["id"]
                    if before is not None and before != public_id:
                        # The record publishes another identifier: the old one
                        # is gone (I-7).
                        self._tombstone(conn, generation, before, stamp)
                    self._revealed(
                        conn,
                        generation,
                        doc["source_record_id"],
                        public_id,
                        doc.get("collections") or [],
                        stamp,
                    )
            for source_record_id in changes.deletions:
                public_id = self._remove(conn, generation, source_record_id)
                if public_id is None:
                    continue
                result.deleted += 1
                if in_place:
                    self._tombstone(conn, generation, public_id, stamp)
            self._quarantine(conn, generation, result.quarantined, stamp)
            if checkpoint is not None:
                conn.execute(
                    "INSERT INTO checkpoints (source_id, gen_id, checkpoint, counters, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT (source_id, gen_id) DO UPDATE SET "
                    "checkpoint = excluded.checkpoint, counters = excluded.counters, "
                    "updated_at = excluded.updated_at",
                    (
                        generation.source,
                        generation.number,
                        checkpoint,
                        json.dumps(dict(counters or {}), sort_keys=True),
                        stamp,
                    ),
                )
        return ApplyResult(result.accepted, result.rejected, result.deleted)

    def _revealed(
        self,
        conn: sqlite3.Connection,
        gen: Generation,
        source_record_id: str,
        public_id: str,
        collections: list[str],
        stamp: str,
    ) -> None:
        """On the active generation: served if the publication is open and shows it.

        A record in no published collection (decision I-37) is not served;
        if it was, it is deleted (I-7: a change of visibility is a deletion).
        """
        published = self.store.published
        if published is not None and not published.intersection(collections):
            # Only if it was served; an earlier tombstone keeps its date.
            conn.execute(
                "INSERT INTO tombstones (public_id, source_id, source_record_id, deleted_at) "
                "SELECT public_id, source_id, source_record_id, ? FROM served_ids "
                "WHERE source_id = ? AND public_id = ? ON CONFLICT (public_id) DO NOTHING",
                (stamp, gen.source, public_id),
            )
            return
        if self.store.serving:
            conn.execute(
                "INSERT INTO served_ids (source_id, public_id, source_record_id) "
                "VALUES (?, ?, ?) ON CONFLICT (source_id, public_id) DO UPDATE "
                "SET source_record_id = excluded.source_record_id",
                (gen.source, public_id, source_record_id),
            )
        conn.execute("DELETE FROM tombstones WHERE public_id = ?", (public_id,))

    @staticmethod
    def _tombstone(conn: sqlite3.Connection, gen: Generation, public_id: str, stamp: str) -> None:
        # Only an identifier served while the publication was open may leave
        # a trace (I-7).
        conn.execute(
            "INSERT INTO tombstones (public_id, source_id, source_record_id, deleted_at) "
            "SELECT public_id, source_id, source_record_id, ? FROM served_ids "
            "WHERE source_id = ? AND public_id = ? "
            "ON CONFLICT (public_id) DO UPDATE SET deleted_at = excluded.deleted_at, "
            "source_id = excluded.source_id, source_record_id = excluded.source_record_id",
            (stamp, gen.source, public_id),
        )

    @staticmethod
    def _quarantine(
        conn: sqlite3.Connection,
        gen: Generation,
        problems: Iterable[tuple[str, str, str | None]],
        stamp: str,
    ) -> None:
        problems = list(problems)
        if not problems:
            return
        held = conn.execute(
            "SELECT COUNT(*) FROM quarantine WHERE gen_id = ?", (gen.number,)
        ).fetchone()[0]
        room = max(0, QUARANTINE_CAP - int(held))
        conn.executemany(
            "INSERT INTO quarantine (gen_id, source_id, source_record_id, code, field_path, at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (gen.number, gen.source, rid[:_ID_MAX], code, path, stamp)
                for rid, code, path in problems[:room]
            ],
        )

    def activate(self, generation: Generation) -> None:
        """Validate and show ``generation``, retiring the previous one."""
        if self.store.generation(generation.number).state == "building":
            self.store.mark_ready(generation.number)
        self.store.activate(generation.number)


_WORD = re.compile(r"\w+")
MAX_TERMS = 32


def fts_query(q: str) -> str | None:
    """SEC-12: words only, each a quoted FTS5 string, ANDed; no operator.

    ``None`` when ``q`` holds no word (nothing to match on).
    """
    words = _WORD.findall(q)[:MAX_TERMS]
    if not words:
        return None
    return " ".join('"' + word.replace('"', '""') + '"' for word in words)
