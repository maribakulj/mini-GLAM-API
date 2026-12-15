"""The mirror store's schema, versioned by ``PRAGMA user_version`` (D-1).

Migrations run forward only, each in one transaction. A file whose
version is newer than this code is refused explicitly: an older Silene
never reads, let alone writes, a schema it does not know.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from app.store.environment import StoreUnavailable


def _run_script(conn: sqlite3.Connection, script: str) -> None:
    """Run ``script`` inside the caller's transaction.

    ``executescript`` would commit it first: a migration must be atomic.
    """
    pending = ""
    for line in script.splitlines(keepends=True):
        if line.strip().startswith("--"):
            continue
        pending += line
        if sqlite3.complete_statement(pending):
            conn.execute(pending)
            pending = ""
    if pending.strip():
        raise ValueError("incomplete statement in a migration script")


def _v1(conn: sqlite3.Connection) -> None:
    _run_script(
        conn,
        """
        CREATE TABLE generations (
            gen_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT NOT NULL,
            state TEXT NOT NULL
                CHECK (state IN ('building', 'ready', 'active', 'retired', 'failed')),
            policy_revision INTEGER NOT NULL,
            -- SHA-256 of the projection the generation was built with (I-15),
            -- and that projection, to tell a local rebuild from a resync.
            fingerprint TEXT NOT NULL,
            projection TEXT NOT NULL DEFAULT '{}',
            -- Start of the full job that last checked visibility at the
            -- source (I-6, I-15); NULL for a file snapshot.
            visibility_checked_at TEXT,
            created_at TEXT NOT NULL,
            activated_at TEXT,
            record_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX generations_source ON generations(source_id, state);

        -- The pointer every read joins: a generation is visible only here.
        CREATE TABLE active_generation (
            source_id TEXT PRIMARY KEY,
            gen_id INTEGER NOT NULL REFERENCES generations(gen_id)
        );

        CREATE TABLE documents (
            rowid INTEGER PRIMARY KEY,
            gen_id INTEGER NOT NULL REFERENCES generations(gen_id),
            source_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL,
            public_id TEXT NOT NULL,
            record_json TEXT NOT NULL,
            datestamp TEXT NOT NULL,
            source_version TEXT,
            sort_title TEXT,
            date_start TEXT,
            date_end TEXT,
            UNIQUE (gen_id, source_id, source_record_id),
            UNIQUE (gen_id, public_id)
        );
        -- OAI lists page by (datestamp, public_id): a range, never a sort.
        CREATE INDEX documents_datestamp ON documents(gen_id, datestamp, public_id);
        CREATE INDEX documents_sort_title ON documents(gen_id, sort_title);

        -- Only the fields approved for filter, facet or suggest; the
        -- collection is the reserved field '@collection'.
        CREATE TABLE doc_values (
            rowid INTEGER NOT NULL REFERENCES documents(rowid) ON DELETE CASCADE,
            field TEXT NOT NULL,
            value TEXT NOT NULL,
            value_norm TEXT NOT NULL
        );
        CREATE INDEX doc_values_lookup ON doc_values(field, value_norm, rowid);
        CREATE INDEX doc_values_row ON doc_values(rowid);

        -- An ordinary FTS5 table keyed by documents.rowid.
        CREATE VIRTUAL TABLE fts USING fts5(
            title, text, tokenize = 'unicode61 remove_diacritics 2'
        );

        -- Out of any generation, kept without limit (I-7): one per public
        -- identifier, whichever source and record last served it.
        CREATE TABLE tombstones (
            public_id TEXT PRIMARY KEY,
            source_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL,
            deleted_at TEXT NOT NULL
        );
        CREATE INDEX tombstones_deleted ON tombstones(deleted_at, public_id);

        -- Every public_id a source served while the publication was open:
        -- only these may leave a tombstone (I-7 anti-leak guard).
        CREATE TABLE served_ids (
            source_id TEXT NOT NULL,
            public_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL,
            PRIMARY KEY (source_id, public_id)
        );

        -- With the data, in the same file: never ahead of it, never behind.
        CREATE TABLE checkpoints (
            source_id TEXT NOT NULL,
            gen_id INTEGER NOT NULL REFERENCES generations(gen_id),
            checkpoint TEXT NOT NULL,
            counters TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (source_id, gen_id)
        );

        -- The identifier, the error code and the field path; never the record.
        CREATE TABLE quarantine (
            gen_id INTEGER NOT NULL REFERENCES generations(gen_id),
            source_id TEXT NOT NULL,
            source_record_id TEXT NOT NULL,
            code TEXT NOT NULL,
            field_path TEXT,
            at TEXT NOT NULL
        );
        CREATE INDEX quarantine_gen ON quarantine(gen_id);
        """,
    )


MIGRATIONS: tuple[Callable[[sqlite3.Connection], None], ...] = (_v1,)
SCHEMA_VERSION = len(MIGRATIONS)


def schema_version(conn: sqlite3.Connection) -> int:
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


def migrate(conn: sqlite3.Connection) -> list[int]:
    """Apply the missing migrations; refuse a newer schema. Returns those applied."""
    current = schema_version(conn)
    if current > SCHEMA_VERSION:
        raise StoreUnavailable(
            f"The mirror store has schema version {current}, newer than this Silene "
            f"({SCHEMA_VERSION}): update Silene or restore a matching backup",
            {"found": current, "supported": SCHEMA_VERSION},
        )
    applied: list[int] = []
    for version in range(current + 1, SCHEMA_VERSION + 1):
        conn.execute("BEGIN IMMEDIATE")
        try:
            MIGRATIONS[version - 1](conn)
            conn.execute(f"PRAGMA user_version = {int(version)}")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        applied.append(version)
    return applied
