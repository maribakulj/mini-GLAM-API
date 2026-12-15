"""The mirror store: one SQLite file Silene owns (decision D-1).

* ``SILENE_HOME/data/mirror.sqlite3``, mode 0600 in a 0700 directory;
  ``journal_mode=WAL``, ``auto_vacuum=INCREMENTAL``, ``foreign_keys=ON``;
* one write connection (the job executor's, I-4), serialised by a lock;
  public reads open per-thread connections in ``mode=ro`` with
  ``query_only``: the read path cannot write;
* generations: a new one is ``building`` until marked ``ready``; activation
  is one transaction that moves ``active_generation`` and retires the
  previous one, whose rows are then purged in batches. Every read joins
  the pointer, so a generation half written is never visible.
"""

from __future__ import annotations

import contextlib
import os
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from app.errors import AppError
from app.store.environment import require_sqlite
from app.store.schema import migrate

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

GenerationState = Literal["building", "ready", "active", "retired", "failed"]
PURGE_BATCH = 2_000


# Quarantine rows kept per generation (MAP-04).
QUARANTINE_CAP = 10_000

# The reserved value field holding a document's collections.
COLLECTION_FIELD = "@collection"


def now_iso() -> str:
    """UTC, millisecond precision, sortable as text."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Generation:
    gen_id: int
    source_id: str
    state: GenerationState
    policy_revision: int
    fingerprint: str
    created_at: str
    activated_at: str | None
    record_count: int
    projection: str = "{}"
    visibility_checked_at: str | None = None


def _private_file(path: Path) -> None:
    """Create the directory 0700 and the database file 0600, before SQLite."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path.parent, 0o700)
    if not path.exists():
        fd = os.open(
            path, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | _O_BINARY, 0o600
        )
        os.close(fd)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o600)


def published_clause(alias: str, published: frozenset[str] | None) -> tuple[str, list[str]]:
    """SQL that document ``alias`` is in one of ``published`` (``None``: always true)."""
    if published is None:
        return "1", []
    if not published:
        return "0", []
    marks = ", ".join("?" for _ in published)
    return (
        f"EXISTS (SELECT 1 FROM doc_values v WHERE v.rowid = {alias}.rowid "  # noqa: S608
        f"AND v.field = '{COLLECTION_FIELD}' AND v.value IN ({marks}))",
        sorted(published),
    )


class MirrorStore:
    """The store's file, its write connection and its read connections."""

    def __init__(self, path: Path) -> None:
        require_sqlite()
        self.path = path
        _private_file(path)
        self._write_lock = threading.RLock()
        self._writer = self._connect_writer()
        self._local = threading.local()
        self._readers: list[sqlite3.Connection] = []
        self._readers_lock = threading.Lock()
        self.closed = False
        # Start of the write transaction in progress (DP-9 watermark).
        self.transaction_time: str | None = None
        # Whether the publication is open: what becomes visible while it is
        # is served, and only what was served may leave a tombstone (I-7).
        # Closed until told otherwise (:meth:`sync_serving`): fail closed.
        self.serving = False
        # The published collections (decision I-37): the store keeps every
        # collection of a source, only these are served, and only what is
        # served may leave a tombstone. ``None``: every collection.
        self.published: frozenset[str] | None = None

    # -- connections -------------------------------------------------------

    def _connect_writer(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        if conn.execute("PRAGMA auto_vacuum").fetchone()[0] != 2:
            # Only effective before the first table exists.
            conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        migrate(conn)
        for suffix in ("-wal", "-shm"):
            with contextlib.suppress(OSError):
                os.chmod(f"{self.path}{suffix}", 0o600)
        return conn

    @contextlib.contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One write transaction on the single write connection."""
        if self.closed:
            raise AppError("store_unavailable", "The mirror store is closed", status_code=503)
        with self._write_lock:
            self._writer.execute("BEGIN IMMEDIATE")
            self.transaction_time = now_iso()
            try:
                yield self._writer
                self._writer.execute("COMMIT")
            except BaseException:
                if self._writer.in_transaction:
                    self._writer.execute("ROLLBACK")
                raise
            finally:
                # Only once committed (or rolled back): until then an OAI
                # list must stay below this transaction (DP-9).
                self.transaction_time = None

    def low_watermark(self) -> str | None:
        """Start time of the write transaction in progress, if any (DP-9).

        Records written by a transaction are dated with its start time
        (:attr:`transaction_time`); an OAI list frozen below the watermark
        therefore only sees committed records.
        """
        return self.transaction_time

    def reader(self) -> sqlite3.Connection:
        """This thread's read-only connection (``mode=ro``, ``query_only``)."""
        if self.closed:
            raise AppError("store_unavailable", "The mirror store is closed", status_code=503)
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            uri = f"{self.path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, isolation_level=None, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = 1")
            conn.execute("PRAGMA busy_timeout = 5000")
            self._local.conn = conn
            with self._readers_lock:
                self._readers.append(conn)
        return conn

    def close(self) -> None:
        self.closed = True
        with self._readers_lock:
            for conn in self._readers:
                with contextlib.suppress(sqlite3.Error):
                    conn.close()
            self._readers.clear()
        with self._write_lock, contextlib.suppress(sqlite3.Error):
            self._writer.close()

    # -- generations -------------------------------------------------------

    @staticmethod
    def _generation(row: sqlite3.Row) -> Generation:
        return Generation(
            gen_id=int(row["gen_id"]),
            source_id=str(row["source_id"]),
            state=row["state"],
            policy_revision=int(row["policy_revision"]),
            fingerprint=str(row["fingerprint"]),
            created_at=str(row["created_at"]),
            activated_at=row["activated_at"],
            record_count=int(row["record_count"]),
            projection=str(row["projection"]),
            visibility_checked_at=row["visibility_checked_at"],
        )

    def generation(self, gen_id: int) -> Generation:
        row = (
            self.reader()
            .execute("SELECT * FROM generations WHERE gen_id = ?", (gen_id,))
            .fetchone()
        )
        if row is None:
            raise AppError("not_found", f"No generation {gen_id}", status_code=404)
        return self._generation(row)

    def active_generation(self, source_id: str) -> Generation | None:
        row = (
            self.reader()
            .execute(
                "SELECT g.* FROM active_generation a JOIN generations g USING (gen_id) "
                "WHERE a.source_id = ?",
                (source_id,),
            )
            .fetchone()
        )
        return self._generation(row) if row is not None else None

    def begin_generation(
        self,
        source_id: str,
        *,
        policy_revision: int,
        fingerprint: str,
        projection: str = "{}",
        visibility_checked_at: str | None = None,
    ) -> int:
        """A new ``building`` generation; invisible until activated.

        ``fingerprint`` and ``projection`` say which publication built it
        (I-15); ``visibility_checked_at`` when visibility was last checked
        at the source (I-6), ``None`` for a file snapshot.
        """
        with self.write() as conn:
            cursor = conn.execute(
                "INSERT INTO generations (source_id, state, policy_revision, fingerprint, "
                "projection, visibility_checked_at, created_at) "
                "VALUES (?, 'building', ?, ?, ?, ?, ?)",
                (
                    source_id,
                    policy_revision,
                    fingerprint,
                    projection,
                    visibility_checked_at,
                    now_iso(),
                ),
            )
            return int(cursor.lastrowid or 0)

    def active_generations(self) -> list[Generation]:
        rows = self.reader().execute(
            "SELECT g.* FROM active_generation a JOIN generations g USING (gen_id) "
            "ORDER BY a.source_id"
        )
        return [self._generation(r) for r in rows]

    def _transition(self, gen_id: int, allowed: set[str], target: GenerationState) -> None:
        with self.write() as conn:
            row = conn.execute("SELECT state FROM generations WHERE gen_id = ?", (gen_id,))
            found = row.fetchone()
            if found is None:
                raise AppError("not_found", f"No generation {gen_id}", status_code=404)
            if found["state"] not in allowed:
                raise AppError(
                    "conflict",
                    f"Generation {gen_id} is {found['state']}, not {' or '.join(sorted(allowed))}",
                    status_code=409,
                )
            count = conn.execute(
                "SELECT COUNT(*) FROM documents WHERE gen_id = ?", (gen_id,)
            ).fetchone()[0]
            conn.execute(
                "UPDATE generations SET state = ?, record_count = ? WHERE gen_id = ?",
                (target, int(count), gen_id),
            )

    def mark_ready(self, gen_id: int) -> None:
        """Fully written and validated: may now be activated."""
        self._transition(gen_id, {"building"}, "ready")

    def fail(self, gen_id: int) -> None:
        """Abandoned: never activated; its rows are purged."""
        self._transition(gen_id, {"building", "ready"}, "failed")
        self.purge(gen_id)

    def activate(self, gen_id: int) -> int | None:
        """Make ``gen_id`` the visible generation of its source, atomically.

        One transaction moves the pointer, retires the previous generation
        and records the identifiers now served (I-7). Returns the retired
        generation, whose rows are purged right after (already invisible).
        """
        with self.write() as conn:
            row = conn.execute(
                "SELECT source_id, state FROM generations WHERE gen_id = ?", (gen_id,)
            ).fetchone()
            if row is None:
                raise AppError("not_found", f"No generation {gen_id}", status_code=404)
            if row["state"] != "ready":
                raise AppError(
                    "conflict",
                    f"Generation {gen_id} is {row['state']}: only a ready generation activates",
                    status_code=409,
                )
            source_id = str(row["source_id"])
            self._quarantine_contested(conn, gen_id, source_id)
            previous = conn.execute(
                "SELECT gen_id FROM active_generation WHERE source_id = ?", (source_id,)
            ).fetchone()
            conn.execute(
                "INSERT INTO active_generation (source_id, gen_id) VALUES (?, ?) "
                "ON CONFLICT (source_id) DO UPDATE SET gen_id = excluded.gen_id",
                (source_id, gen_id),
            )
            conn.execute(
                "UPDATE generations SET state = 'active', activated_at = ? WHERE gen_id = ?",
                (self.transaction_time, gen_id),
            )
            self._date_revealed(conn, gen_id, previous["gen_id"] if previous else None)
            # Served before, absent now (or under another identifier, or in
            # no published collection): deleted (I-7, I-37). Only what was
            # served may leave a tombstone; an earlier tombstone keeps its date.
            shown, shown_params = self._published_clause("d")
            conn.execute(
                "INSERT INTO tombstones (public_id, source_id, source_record_id, deleted_at) "  # noqa: S608
                "SELECT s.public_id, s.source_id, s.source_record_id, ? FROM served_ids s "
                "WHERE s.source_id = ? AND NOT EXISTS (SELECT 1 FROM documents d "
                f"WHERE d.gen_id = ? AND d.public_id = s.public_id AND {shown}) "
                "ON CONFLICT (public_id) DO NOTHING",
                (self.transaction_time, source_id, gen_id, *shown_params),
            )
            # What is visible again is no longer deleted.
            conn.execute(
                "DELETE FROM tombstones WHERE public_id IN "  # noqa: S608
                f"(SELECT d.public_id FROM documents d WHERE d.gen_id = ? AND {shown})",
                (gen_id, *shown_params),
            )
            if self.serving:
                self._record_served(conn, gen_id, self.published)
            retired = int(previous["gen_id"]) if previous is not None else None
            if retired is not None:
                conn.execute(
                    "UPDATE generations SET state = 'retired' WHERE gen_id = ?", (retired,)
                )
        if retired is not None:
            self.purge(retired)
        return retired

    def _date_revealed(self, conn: sqlite3.Connection, gen_id: int, previous: int | None) -> None:
        """Date what ``gen_id`` reveals, at its activation (DP-9).

        The writer kept the datestamp of a record whose public content was
        the one published when it was written; any other waits undated. A
        kept datestamp holds only if the previous generation still shows it:
        a datestamp moves on with every change of content, so the same one
        means the same content. Anything else (new, changed, or changed in
        place while ``gen_id`` was built) is dated now: a datestamp never
        goes back.
        """
        conn.execute(
            "UPDATE documents SET datestamp = ? WHERE gen_id = ? AND (datestamp = '' "
            "OR NOT EXISTS (SELECT 1 FROM documents o WHERE o.gen_id = ? "
            "AND o.source_id = documents.source_id "
            "AND o.source_record_id = documents.source_record_id "
            "AND o.datestamp = documents.datestamp))",
            (self.transaction_time, gen_id, previous if previous is not None else -1),
        )

    def _published_clause(self, alias: str) -> tuple[str, list[str]]:
        """SQL that a document ``alias`` is in a published collection (I-37)."""
        return published_clause(alias, self.published)

    @staticmethod
    def _record_served(
        conn: sqlite3.Connection, gen_id: int | None, published: frozenset[str] | None
    ) -> None:
        """Note as served the published documents of ``gen_id``, or of every active one."""
        shown, params = published_clause("d", published)
        conn.execute(
            "INSERT INTO served_ids (source_id, public_id, source_record_id) "  # noqa: S608
            "SELECT d.source_id, d.public_id, d.source_record_id FROM documents d "
            "WHERE d.gen_id IN (SELECT gen_id FROM active_generation "
            f"WHERE ?1 IS NULL OR gen_id = ?1) AND {shown} "
            "ON CONFLICT (source_id, public_id) DO UPDATE "
            "SET source_record_id = excluded.source_record_id",
            (gen_id, *params),
        )

    def sync_serving(self, serving: bool, published: Iterable[str] | None = None) -> None:
        """Tell the store whether the publication is open, and what it shows (I-7, I-37).

        Opening it marks as served everything visible now; while it is
        closed, what is written or revealed is not served, and leaves no
        tombstone if it goes before the publication opens. ``published``
        names the published collections (``None``: all of them). While
        the publication is open, a served record that leaves them is
        deleted (a tombstone, I-7: a change of visibility is a deletion),
        and one that comes back into them is no longer. Opening it also
        deletes what was served before and no published collection shows
        now, whatever closed it meanwhile.
        """
        wanted = frozenset(published) if published is not None else None
        with self._write_lock:
            if serving == self.serving and wanted == self.published:
                return
            if serving:
                with self.write() as conn:
                    # Whatever happened while it was closed (a restart, a
                    # suspension, an unpublication): ``served_ids`` says
                    # what was served, so a collection unticked meanwhile
                    # still leaves its tombstones (I-7, I-37).
                    self._withdraw_unpublished(conn, wanted)
                    self._record_served(conn, None, wanted)
                    shown, params = published_clause("d", wanted)
                    conn.execute(
                        "DELETE FROM tombstones WHERE public_id IN "  # noqa: S608
                        "(SELECT d.public_id FROM documents d JOIN active_generation a "
                        f"ON a.gen_id = d.gen_id WHERE {shown})",
                        params,
                    )
            self.serving = serving
            self.published = wanted

    def _withdraw_unpublished(
        self, conn: sqlite3.Connection, published: frozenset[str] | None
    ) -> None:
        """A tombstone for each served record no published collection shows any more."""
        shown, params = published_clause("d", published)
        conn.execute(
            "INSERT INTO tombstones (public_id, source_id, source_record_id, deleted_at) "  # noqa: S608
            "SELECT s.public_id, s.source_id, s.source_record_id, ? FROM served_ids s "
            "JOIN active_generation a ON a.source_id = s.source_id "
            "WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.gen_id = a.gen_id "
            f"AND d.public_id = s.public_id AND {shown}) "
            "ON CONFLICT (public_id) DO NOTHING",
            (self.transaction_time, *params),
        )

    def _quarantine_contested(self, conn: sqlite3.Connection, gen_id: int, source_id: str) -> None:
        """Move out of ``gen_id`` the ids another source already publishes.

        Two sources may build the same ``public_id`` at once; the first to
        be published keeps it, the other's record goes to quarantine at its
        activation (I-15), so a public id has one record at most.
        """
        contested = conn.execute(
            "SELECT d.rowid, d.source_record_id FROM documents d WHERE d.gen_id = ? AND EXISTS "
            "(SELECT 1 FROM active_generation a JOIN documents o ON o.gen_id = a.gen_id "
            "WHERE a.source_id != ? AND o.public_id = d.public_id)",
            (gen_id, source_id),
        ).fetchall()
        if not contested:
            return
        rows = [(int(r["rowid"]),) for r in contested]
        conn.executemany("DELETE FROM fts WHERE rowid = ?", rows)
        conn.executemany("DELETE FROM documents WHERE rowid = ?", rows)
        held = conn.execute("SELECT COUNT(*) FROM quarantine WHERE gen_id = ?", (gen_id,))
        room = max(0, QUARANTINE_CAP - int(held.fetchone()[0]))
        conn.executemany(
            "INSERT INTO quarantine (gen_id, source_id, source_record_id, code, field_path, at) "
            "VALUES (?, ?, ?, 'public_id_collision', 'id', ?)",
            [
                (gen_id, source_id, str(r["source_record_id"]), self.transaction_time)
                for r in contested[:room]
            ],
        )
        conn.execute(
            "UPDATE generations SET record_count = record_count - ? WHERE gen_id = ?",
            (len(contested), gen_id),
        )

    def retire_source(self, source_id: str) -> list[int]:
        """Withdraw everything ``source_id`` published: its source is deleted.

        One transaction leaves a tombstone for every identifier the source
        served (I-7), forgets them and retires all its generations, built
        or being built; their rows are purged right after. Returns the
        retired generations.
        """
        with self.write() as conn:
            conn.execute(
                "INSERT INTO tombstones (public_id, source_id, source_record_id, deleted_at) "
                "SELECT public_id, source_id, source_record_id, ? FROM served_ids "
                "WHERE source_id = ? ON CONFLICT (public_id) DO NOTHING",
                (self.transaction_time, source_id),
            )
            conn.execute("DELETE FROM served_ids WHERE source_id = ?", (source_id,))
            conn.execute("DELETE FROM active_generation WHERE source_id = ?", (source_id,))
            retired = [
                int(r[0])
                for r in conn.execute(
                    "SELECT gen_id FROM generations WHERE source_id = ? "
                    "AND state IN ('building', 'ready', 'active')",
                    (source_id,),
                )
            ]
            conn.executemany(
                "UPDATE generations SET state = 'retired' WHERE gen_id = ?",
                [(g,) for g in retired],
            )
        for gen_id in retired:
            self.purge(gen_id)
        return retired

    def retire_all(self) -> dict[str, int]:
        """Delete the copy: every source's records, in one transaction (spec V1 §13.4).

        As :meth:`retire_source` for every source at once: a tombstone for
        each identifier already served, and for it alone (I-7: a record
        never served leaves no trace); the served list forgotten; every
        generation built or being built retired, then purged. The
        tombstones stay, so that harvesters learn of the deletions.
        """
        with self.write() as conn:
            before = int(conn.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0])
            conn.execute(
                "INSERT INTO tombstones (public_id, source_id, source_record_id, deleted_at) "
                "SELECT public_id, source_id, source_record_id, ? FROM served_ids "
                # ``WHERE true``: else SQLite reads ``ON`` as a join's.
                "WHERE true ON CONFLICT (public_id) DO NOTHING",
                (self.transaction_time,),
            )
            after = int(conn.execute("SELECT COUNT(*) FROM tombstones").fetchone()[0])
            conn.execute("DELETE FROM served_ids")
            conn.execute("DELETE FROM active_generation")
            retired = [
                int(r[0])
                for r in conn.execute(
                    "SELECT gen_id FROM generations WHERE state IN ('building', 'ready', 'active')"
                )
            ]
            conn.executemany(
                "UPDATE generations SET state = 'retired' WHERE gen_id = ?",
                [(g,) for g in retired],
            )
        records = sum(self.purge(gen_id) for gen_id in retired)
        return {"generations": len(retired), "records": records, "tombstones": after - before}

    def purge(self, gen_id: int, batch: int = PURGE_BATCH) -> int:
        """Delete a retired or failed generation's rows, in batches."""
        state = self.generation(gen_id).state
        if state not in {"retired", "failed"}:
            raise AppError(
                "conflict", f"Generation {gen_id} is {state}: not purged", status_code=409
            )
        removed = 0
        while True:
            with self.write() as conn:
                rows = [
                    int(r[0])
                    for r in conn.execute(
                        "SELECT rowid FROM documents WHERE gen_id = ? LIMIT ?", (gen_id, batch)
                    )
                ]
                if not rows:
                    conn.execute("DELETE FROM quarantine WHERE gen_id = ?", (gen_id,))
                    conn.execute("DELETE FROM checkpoints WHERE gen_id = ?", (gen_id,))
                    break
                marks = ",".join("?" * len(rows))
                conn.execute(f"DELETE FROM fts WHERE rowid IN ({marks})", rows)  # noqa: S608
                conn.execute(f"DELETE FROM documents WHERE rowid IN ({marks})", rows)  # noqa: S608
                removed += len(rows)
        with contextlib.suppress(sqlite3.Error), self._write_lock:
            self._writer.execute("PRAGMA incremental_vacuum")
        return removed
