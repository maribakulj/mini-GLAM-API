"""Lot L3-a: the mirror store Silene owns (decision D-1).

* one SQLite file, 0600 in a 0700 directory, WAL, foreign keys;
* the schema is versioned by ``user_version``: forward migrations, a
  newer schema refused, a failed migration leaves nothing behind;
* generations: invisible until activated, one transaction moves the
  pointer and retires the previous one, whose rows are purged;
* the read path cannot write;
* SQLite >= 3.37 with FTS5, one process per home, no network share;
* ``silene selfcheck --json``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import sys
from pathlib import Path

import pytest

from app.errors import AppError
from app.store import environment, schema
from app.store.environment import InstanceLock, StoreUnavailable, network_share
from app.store.mirror import MirrorStore, now_iso


@pytest.fixture
def store(tmp_path: Path) -> MirrorStore:
    s = MirrorStore(tmp_path / "home" / "data" / "mirror.sqlite3")
    yield s
    s.close()


def _add(store: MirrorStore, gen_id: int, record_id: str, title: str = "t") -> None:
    with store.write() as conn:
        cur = conn.execute(
            "INSERT INTO documents (gen_id, source_id, source_record_id, public_id, "
            "record_json, datestamp) VALUES (?, 's', ?, ?, '{}', ?)",
            (gen_id, record_id, f"pub-{record_id}", now_iso()),
        )
        conn.execute(
            "INSERT INTO fts (rowid, title, text) VALUES (?, ?, '')", (cur.lastrowid, title)
        )
        conn.execute(
            "INSERT INTO doc_values (rowid, field, value, value_norm) VALUES (?, 'type', 'x', 'x')",
            (cur.lastrowid,),
        )


def _visible(store: MirrorStore, source_id: str = "s") -> list[str]:
    rows = store.reader().execute(
        "SELECT d.source_record_id FROM documents d JOIN active_generation a "
        "ON a.gen_id = d.gen_id AND a.source_id = d.source_id WHERE d.source_id = ? "
        "ORDER BY 1",
        (source_id,),
    )
    return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# File, pragmas, schema
# ---------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform.startswith("win"), reason="POSIX modes")
def test_the_file_is_private_and_configured(store: MirrorStore) -> None:
    assert stat.S_IMODE(os.stat(store.path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(store.path.parent).st_mode) == 0o700
    with store.write() as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2  # incremental
    assert schema.schema_version(store.reader()) == schema.SCHEMA_VERSION


def test_reopening_migrates_nothing(store: MirrorStore) -> None:
    store.close()
    again = MirrorStore(store.path)
    try:
        assert schema.migrate(again._writer) == []
    finally:
        again.close()


def test_a_newer_schema_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "mirror.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {schema.SCHEMA_VERSION + 1}")
    conn.close()
    with pytest.raises(StoreUnavailable) as exc:
        MirrorStore(path)
    assert exc.value.details["found"] == schema.SCHEMA_VERSION + 1


def test_a_failed_migration_leaves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TABLE half (x)")
        raise RuntimeError("boom")

    monkeypatch.setattr(schema, "MIGRATIONS", (*schema.MIGRATIONS, broken))
    monkeypatch.setattr(schema, "SCHEMA_VERSION", len(schema.MIGRATIONS))
    conn = sqlite3.connect(":memory:", isolation_level=None)
    with pytest.raises(RuntimeError):
        schema.migrate(conn)
    assert schema.schema_version(conn) == len(schema.MIGRATIONS) - 1
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
    assert "half" not in tables
    assert "documents" in tables  # the earlier migration stays committed


def test_the_read_path_cannot_write(store: MirrorStore) -> None:
    with pytest.raises(sqlite3.OperationalError):
        store.reader().execute("DELETE FROM generations")


# ---------------------------------------------------------------------------
# Generations
# ---------------------------------------------------------------------------


def test_a_generation_is_invisible_until_activated(store: MirrorStore) -> None:
    gen = store.begin_generation("s", policy_revision=1, mapping_fingerprint="m1")
    _add(store, gen, "a")
    _add(store, gen, "b")
    assert _visible(store) == []
    store.mark_ready(gen)
    assert _visible(store) == []
    assert store.activate(gen) is None
    assert _visible(store) == ["a", "b"]
    active = store.active_generation("s")
    assert active is not None and active.state == "active" and active.record_count == 2


def test_activation_retires_and_purges_the_previous_generation(store: MirrorStore) -> None:
    first = store.begin_generation("s", policy_revision=1, mapping_fingerprint="m1")
    _add(store, first, "a")
    store.mark_ready(first)
    store.activate(first)
    second = store.begin_generation("s", policy_revision=2, mapping_fingerprint="m1")
    _add(store, second, "b")
    store.mark_ready(second)
    assert store.activate(second) == first
    assert _visible(store) == ["b"]
    assert store.generation(first).state == "retired"
    reader = store.reader()
    assert (
        reader.execute("SELECT COUNT(*) FROM documents WHERE gen_id = ?", (first,)).fetchone()[0]
        == 0
    )
    assert reader.execute("SELECT COUNT(*) FROM fts").fetchone()[0] == 1
    assert reader.execute("SELECT COUNT(*) FROM doc_values").fetchone()[0] == 1
    # Both identifiers were served once: both may leave a tombstone (I-7).
    served = {r[0] for r in reader.execute("SELECT source_record_id FROM served_ids")}
    assert served == {"a", "b"}


def test_only_a_ready_generation_activates(store: MirrorStore) -> None:
    gen = store.begin_generation("s", policy_revision=1, mapping_fingerprint="m1")
    with pytest.raises(AppError) as exc:
        store.activate(gen)
    assert exc.value.status_code == 409


def test_a_failed_generation_is_purged_and_never_shown(store: MirrorStore) -> None:
    gen = store.begin_generation("s", policy_revision=1, mapping_fingerprint="m1")
    _add(store, gen, "a")
    store.fail(gen)
    assert store.generation(gen).state == "failed"
    assert _visible(store) == []
    assert store.reader().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0
    with pytest.raises(AppError):
        store.mark_ready(gen)


def test_an_interrupted_write_leaves_nothing(store: MirrorStore) -> None:
    gen = store.begin_generation("s", policy_revision=1, mapping_fingerprint="m1")
    with pytest.raises(RuntimeError), store.write() as conn:
        conn.execute(
            "INSERT INTO documents (gen_id, source_id, source_record_id, public_id, "
            "record_json, datestamp) VALUES (?, 's', 'a', 'p', '{}', ?)",
            (gen, now_iso()),
        )
        raise RuntimeError("crash mid-page")
    assert store.reader().execute("SELECT COUNT(*) FROM documents").fetchone()[0] == 0


def test_identifiers_are_unique_per_generation(store: MirrorStore) -> None:
    gen = store.begin_generation("s", policy_revision=1, mapping_fingerprint="m1")
    _add(store, gen, "a")
    with pytest.raises(sqlite3.IntegrityError):
        _add(store, gen, "a")


# ---------------------------------------------------------------------------
# Environment
# ---------------------------------------------------------------------------


def test_old_sqlite_or_no_fts5_is_an_explicit_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(environment, "sqlite_version", lambda: (3, 31, 1))
    with pytest.raises(StoreUnavailable, match=r"3\.37"):
        environment.require_sqlite()
    monkeypatch.setattr(environment, "sqlite_version", lambda: (3, 45, 0))
    monkeypatch.setattr(environment, "fts5_available", lambda: False)
    with pytest.raises(StoreUnavailable, match="FTS5"):
        environment.require_sqlite()


def test_this_sqlite_qualifies() -> None:
    environment.require_sqlite()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="flock")
def test_one_process_per_home(tmp_path: Path) -> None:
    first = InstanceLock(tmp_path / "silene.lock")
    first.acquire()
    first.acquire()  # idempotent
    second = InstanceLock(tmp_path / "silene.lock")
    with pytest.raises(StoreUnavailable, match="Another Silene process"):
        second.acquire()
    first.release()
    second.acquire()
    second.release()


LINUX_MOUNTS = """\
/dev/sda1 / ext4 rw 0 0
server:/export /mnt/nfs nfs4 rw 0 0
//nas/share /mnt/smb cifs rw 0 0
me@host:/x /home/me/remote fuse.sshfs rw 0 0
/dev/sdb1 /mnt/nfs/local ext4 rw 0 0
/dev/sdc1 /mnt/with\\040space ext4 rw 0 0
"""

DARWIN_MOUNTS = """\
/dev/disk1s1 on / (apfs, local, journaled)
//me@nas/share on /Volumes/share (smbfs, nodev, nosuid, mounted by me)
nas:/export on /Volumes/nfs (nfs, nodev)
"""


@pytest.mark.parametrize(
    ("path", "found"),
    [
        ("/srv/silene", None),
        ("/mnt/nfs/silene", "nfs4"),
        ("/mnt/smb", "cifs"),
        ("/home/me/remote/silene", "fuse.sshfs"),
        ("/mnt/nfs/local/silene", None),  # the longest mount point wins
        ("/mnt/nfsx", None),  # a prefix of a name is not a parent
        ("/mnt/with space/x", None),
    ],
)
def test_network_shares_are_recognised_on_linux(path: str, found: str | None) -> None:
    mounts = environment.mount_table("linux", LINUX_MOUNTS)
    assert network_share(Path(path), platform="linux", mounts=mounts) == found


def test_network_shares_are_recognised_on_macos() -> None:
    mounts = environment.mount_table("darwin", DARWIN_MOUNTS)
    assert network_share(Path("/Volumes/share/x"), platform="darwin", mounts=mounts) == "smbfs"
    assert network_share(Path("/Volumes/nfs"), platform="darwin", mounts=mounts) == "nfs"
    assert network_share(Path("/Users/me"), platform="darwin", mounts=mounts) is None


def test_unc_paths_are_network_shares_on_windows() -> None:
    assert network_share(Path("//server/share/silene"), platform="win32") == "remote drive"


def test_a_home_on_a_network_share_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(environment, "network_share", lambda _p: "nfs4")
    with pytest.raises(StoreUnavailable, match="network share"):
        environment.require_local_home(Path("/mnt/nfs"))


def test_selfcheck_cli_reports_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.cli import main

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "data" / "mirror.sqlite3"))
    monkeypatch.setattr(sys, "argv", ["silene", "selfcheck", "--json"])
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True
    assert report["fts5"] is True
    assert report["sqlite_version"] == sqlite3.sqlite_version
    assert report["lock"] == "free"
    assert report["mirror_path"].endswith("mirror.sqlite3")
    held = InstanceLock(tmp_path / "silene.lock")
    held.acquire()
    try:
        monkeypatch.setattr(sys, "argv", ["silene", "selfcheck", "--json"])
        if not sys.platform.startswith("win"):
            assert main() == 1
            assert json.loads(capsys.readouterr().out)["lock"] == "held by another process"
    finally:
        held.release()
