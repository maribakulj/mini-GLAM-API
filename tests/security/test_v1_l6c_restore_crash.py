"""Lot L6-c: the restore switch survives a crash at each of its steps (I-33).

A restore prepared from the console is switched in by the next start, in
one journalled step: the databases, the configuration revisions, the
pointer and the secrets the restored revisions cannot use. A real
process is killed (SIGKILL, no clean-up of any kind) before each write
primitive and named step of the switch; the next start then finds either
the switch committed (it only cleans up) or not (it undoes it, then tries
once more). Interrupted twice, the restore is abandoned: the previous
state is kept, whole, and an incident says so.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from app.config.manager import ConfigManager
from app.config.revisions import RevisionNote, RevisionStore
from app.update import backup, restore
from tests._publication import PUBLIC_SURFACE

REPO = Path(__file__).resolve().parents[2]

# The child applies the prepared restore of ``home`` as a start does, and
# is killed before its N-th write primitive or named step (0: never).
_CHILD = r"""
import os, signal, sys
from pathlib import Path

from app.config import revisions
from app.update import restore

home, kill_at = Path(sys.argv[1]), int(sys.argv[2])
calls = 0


def stop(what):
    global calls
    calls += 1
    if calls == kill_at:
        sys.stdout.write(what + "\n")
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGKILL)


class Os:
    def __getattr__(self, name):
        real = getattr(os, name)
        if name == "open":
            def opened(path, flags, *args):
                if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                    stop("open " + str(path))
                return real(path, flags, *args)
            return opened
        if name in ("write", "fsync", "replace", "rename", "mkdir", "unlink", "rmdir"):
            def step(*args, **kwargs):
                stop(name)
                return real(*args, **kwargs)
            return step
        return real


restore.os = Os()
revisions.os = Os()
remove = restore._remove_path


def removing(path):
    stop("remove " + path.name)
    remove(path)


restore._remove_path = removing
restore._checkpoint = lambda name: stop("checkpoint " + name)
outcome = restore.apply_at_start(home)
print("done " + (outcome.status if outcome else "none"))
"""


def _run(home: Path, kill_at: int) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env["SILENE_HOME"] = str(home)
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, str(home), str(kill_at)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout.strip() + done.stderr[-2000:]


def _note(reason: str) -> RevisionNote:
    return RevisionNote(reason=reason, origin="change")


def _mark(db: Path, value: str) -> None:
    conn = sqlite3.connect(db)
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS crash_mark (v TEXT)")
        conn.execute("DELETE FROM crash_mark")
        conn.execute("INSERT INTO crash_mark VALUES (?)", (value,))
        conn.commit()
    finally:
        conn.close()


def _read_mark(db: Path) -> str:
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return str(conn.execute("SELECT v FROM crash_mark").fetchone()[0])
    finally:
        conn.close()


def _config(username: str, language: str) -> dict[str, Any]:
    return {
        "default_language": language,
        "backend": {"auth": {"mode": "basic", "username": username}},
        "publication": {**PUBLIC_SURFACE, "revision": 3},
    }


@pytest.fixture
def prepared(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home: backed up at revision 2 ("old"), then revision 3 ("new"), a restore prepared."""
    home = tmp_path / "base"
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.delenv("SILENE_STATE_DB_PATH", raising=False)
    monkeypatch.delenv("SILENE_MIRROR_DB_PATH", raising=False)
    store = RevisionStore(home)
    store.commit(_config("first", "en"), {"password_file": "first"}, expected=None, note=_note("1"))
    store.commit(_config("old", "fr"), {"password_file": "old-secret"}, expected=1, note=_note("2"))
    layout = backup.Layout.of(home)
    layout.state_db.parent.mkdir(parents=True, exist_ok=True)
    _mark(layout.state_db, "old")
    _mark(layout.mirror_db, "old-mirror")
    archive = backup.create(layout, label="crash", kind="manual")
    later = _config("new", "en")
    later["publication"]["revision"] = 9
    store.commit(later, {"password_file": "new-secret"}, expected=2, note=_note("3"))
    _mark(layout.state_db, "new")
    _mark(layout.mirror_db, "new-mirror")
    restore.prepare(archive, home)
    return home


def _state(home: Path) -> tuple[str, str, str, str]:
    """(state mark, mirror mark, user, secret) of what a start serves, each checked whole."""
    store = RevisionStore(home)
    active = store.active_number()
    assert active is not None
    store.read(active)  # the manifest's digest matches the file
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("SILENE_HOME", str(home))
        mp.delenv("SILENE_STATE_DB_PATH", raising=False)
        mp.delenv("SILENE_MIRROR_DB_PATH", raising=False)
        auth = ConfigManager(home).config.backend.auth
        layout = backup.Layout.of(home)
    return (
        _read_mark(layout.state_db),
        _read_mark(layout.mirror_db),
        str(auth.username),
        str(auth.resolve_password()),
    )


RESTORED = ("old", "old-mirror", "old", "old-secret")
PREVIOUS = ("new", "new-mirror", "new", "new-secret")


def _assert_restored(home: Path) -> None:
    assert _state(home) == RESTORED
    store = RevisionStore(home)
    active = store.active_number()
    # Revision 4: past both the archive's (2) and the replaced one (3).
    assert active == 4 and store.numbers() == [1, 2, 4]
    pub = store.load_data(4)["publication"]
    assert pub["status"] == "suspended" and pub["resume_status"] == "public"
    assert pub["revision"] == 10  # past the replaced publication (9), I-32
    paths = restore.Paths(home)
    assert not paths.pending.exists() and not paths.journal.exists()
    assert not paths.failed.exists()
    assert json.loads(paths.last.read_text())["status"] == "restored"
    # The secret only the replaced revision cited went with it, aside.
    assert not store.secret_path("backend_password.3").exists()
    (replaced,) = [p for p in paths.root.iterdir() if p.name.startswith("replaced-")]
    assert (replaced / "secrets" / "backend_password.3").read_text() == "new-secret"
    leftovers = [p.name for p in paths.root.iterdir() if p.name.startswith(("staged-", ".st"))]
    assert leftovers == []


def _assert_previous(home: Path) -> None:
    assert _state(home) == PREVIOUS
    store = RevisionStore(home)
    assert store.active_number() == 3 and store.numbers() == [1, 2, 3]
    paths = restore.Paths(home)
    assert not paths.pending.exists() and not paths.journal.exists()
    failed = json.loads(paths.failed.read_text())
    assert failed["attempts"] == 2 and failed["archive"].startswith("manual-")
    assert not [p for p in paths.root.iterdir() if p.name.startswith(("staged-", "replaced-"))]


def test_a_kill_at_each_step_of_the_switch_ends_restored(prepared: Path, tmp_path: Path) -> None:
    """Killed once anywhere, the next start finishes the restore, whole."""

    def attempt(kill_at: int) -> tuple[int, int, str, Path]:
        home = tmp_path / f"kill-{kill_at}"
        shutil.copytree(prepared, home, symlinks=True)
        code, out = _run(home, kill_at)
        return kill_at, code, out, home

    steps: list[str] = []
    finished = False
    first, batch = 1, 8
    with concurrent.futures.ThreadPoolExecutor(max_workers=batch) as pool:
        while not finished:
            assert first < 600, "the switch never completed"
            for _kill_at, code, out, home in pool.map(attempt, range(first, first + batch)):
                if code == 0:
                    assert out.splitlines()[0] == "done restored", out
                    _assert_restored(home)
                    finished = True
                    break
                assert code == -signal.SIGKILL, out
                steps.append(out.splitlines()[0])
                # The next start: no kill.
                again, text = _run(home, 0)
                assert again == 0, text
                assert text.splitlines()[0] in {"done restored", "done none"}, text
                _assert_restored(home)
            first += batch
    named = {s.removeprefix("checkpoint ") for s in steps if s.startswith("checkpoint")}
    assert named == {"journal", "revision", "out", "in", "pointer", "committed", "done"}
    assert any(s == "replace" for s in steps) and any(s.startswith("remove ") for s in steps)


@pytest.mark.parametrize(
    ("first", "second"),
    [("journal", "journal"), ("out", "in"), ("in", "pointer"), ("pointer", "revision")],
)
def test_two_interrupted_switches_keep_the_previous_state(
    prepared: Path, first: str, second: str
) -> None:
    """Killed in both attempts, the third start abandons: the previous state, an incident."""
    for step in (first, second):
        code, out = _run_named(prepared, step)
        assert code == -signal.SIGKILL, out
    code, out = _run(prepared, 0)
    assert code == 0 and out.splitlines()[0] == "done abandoned", out
    _assert_previous(prepared)
    # The pre-restore backup is still there, for a restore by hand.
    assert list((prepared / "backups").glob("auto-pre-restore-*.silene-backup"))


def _run_named(home: Path, step: str) -> tuple[int, str]:
    """A start killed at the first checkpoint ``step`` of its switch."""
    script = _CHILD.replace(
        'restore._checkpoint = lambda name: stop("checkpoint " + name)',
        "def named(name):\n"
        f"    if name == {step!r}:\n"
        "        sys.stdout.write('checkpoint ' + name + '\\n'); sys.stdout.flush()\n"
        "        os.kill(os.getpid(), signal.SIGKILL)\n"
        "restore._checkpoint = named",
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env["SILENE_HOME"] = str(home)
    done = subprocess.run(
        [sys.executable, "-c", script, str(home), "0"],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout.strip() + done.stderr[-2000:]


def test_a_persistent_failure_keeps_the_previous_state_in_process(
    prepared: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A step that always fails (a full disk): undone twice, abandoned, nothing lost."""

    def fail(step: str) -> None:
        if step == "out":
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(restore, "_checkpoint", fail)
    outcome = restore.apply_at_start(prepared)
    assert outcome is not None and outcome.status == "abandoned"
    assert outcome.error is not None and "No space left" in outcome.error
    _assert_previous(prepared)


def test_a_start_finds_nothing_to_do_without_a_prepared_restore(tmp_path: Path) -> None:
    assert restore.apply_at_start(tmp_path) is None
    assert not (tmp_path / "restore").exists()
