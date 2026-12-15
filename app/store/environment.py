"""Where the mirror store may live, and what it needs (decision D-1).

* SQLite at least 3.37 with FTS5: otherwise an explicit error, never a
  fallback;
* one process per ``SILENE_HOME``: an exclusive instance lock on
  ``silene.lock`` (``fcntl`` on POSIX, ``msvcrt`` on Windows);
* ``SILENE_HOME`` on a network share (NFS, CIFS/SMB, sshfs, AFP) is
  refused: SQLite's locking is not reliable there.

:func:`selfcheck` reports all of it for ``silene selfcheck --json``.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from app.errors import AppError

MIN_SQLITE = (3, 37, 0)
LOCK_FILE = "silene.lock"

# Filesystem types SQLite must not run on.
_NETWORK_FS = {
    "nfs",
    "nfs4",
    "cifs",
    "smb",
    "smb2",
    "smb3",
    "smbfs",
    "sshfs",
    "fuse.sshfs",
    "afpfs",
    "9p",
    "davfs",
    "fuse.davfs2",
    "ncpfs",
}


class StoreUnavailable(AppError):
    """The machine cannot host the mirror store; never silently degraded."""

    def __init__(self, message: str, details: dict[str, object] | None = None) -> None:
        super().__init__("store_unavailable", message, details or {}, status_code=503)


# ---------------------------------------------------------------------------
# SQLite and FTS5
# ---------------------------------------------------------------------------


def sqlite_version() -> tuple[int, ...]:
    return tuple(int(part) for part in sqlite3.sqlite_version.split("."))


def fts5_available() -> bool:
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


def require_sqlite() -> None:
    """SQLite >= 3.37 with FTS5, or :class:`StoreUnavailable`."""
    if sqlite_version() < MIN_SQLITE:
        raise StoreUnavailable(
            f"SQLite {sqlite3.sqlite_version} is too old for the mirror store: 3.37 or later "
            "is required",
            {"sqlite_version": sqlite3.sqlite_version},
        )
    if not fts5_available():
        raise StoreUnavailable(
            "This SQLite has no FTS5: the mirror store needs it",
            {"sqlite_version": sqlite3.sqlite_version},
        )


# ---------------------------------------------------------------------------
# Network shares
# ---------------------------------------------------------------------------


def _linux_mounts() -> str:
    try:
        return Path("/proc/mounts").read_text(encoding="utf-8")
    except OSError:
        return ""


def _darwin_mounts() -> str:
    try:
        result = subprocess.run(
            ["/sbin/mount"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout


def _unescape(mount_point: str) -> str:
    # /proc/mounts escapes space, tab, newline and backslash in octal.
    for code, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
        mount_point = mount_point.replace(code, char)
    return mount_point


def mount_table(platform: str | None = None, text: str | None = None) -> list[tuple[str, str]]:
    """``(mount point, filesystem type)`` pairs for this machine."""
    platform = platform or sys.platform
    if platform.startswith("linux"):
        raw = _linux_mounts() if text is None else text
        pairs = []
        for line in raw.splitlines():
            parts = line.split()
            if len(parts) >= 3:
                pairs.append((_unescape(parts[1]), parts[2].lower()))
        return pairs
    if platform == "darwin":
        raw = _darwin_mounts() if text is None else text
        pairs = []
        for line in raw.splitlines():
            # "//user@server/share on /Volumes/share (smbfs, nodev, ...)"
            if " on " not in line or "(" not in line:
                continue
            head, _, options = line.rpartition(" (")
            mount_point = head.split(" on ", 1)[1]
            pairs.append((mount_point, options.split(",", 1)[0].strip().lower()))
        return pairs
    return []


def _windows_remote(path: Path) -> bool:
    text = str(path)
    if text.startswith("\\\\") or text.startswith("//"):
        return True
    drive = os.path.splitdrive(text)[0]
    if not drive:
        return False
    try:
        import ctypes

        windll = getattr(ctypes, "windll", None)
        if windll is None:
            return False
        drive_remote = 4
        return bool(windll.kernel32.GetDriveTypeW(drive + "\\") == drive_remote)
    except (OSError, AttributeError):
        return False


def network_share(
    path: Path, *, platform: str | None = None, mounts: list[tuple[str, str]] | None = None
) -> str | None:
    """The network filesystem ``path`` lives on, or ``None``."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        return "remote drive" if _windows_remote(path) else None
    table = mount_table(platform) if mounts is None else mounts
    target = os.path.abspath(path)
    best: tuple[int, str] | None = None
    for mount_point, fstype in table:
        prefix = mount_point.rstrip("/") or "/"
        inside = target == prefix or target.startswith(prefix.rstrip("/") + "/")
        if inside and (best is None or len(prefix) > best[0]):
            best = (len(prefix), fstype)
    if best is not None and best[1] in _NETWORK_FS:
        return best[1]
    return None


def require_local_home(home: Path) -> None:
    fstype = network_share(home)
    if fstype is not None:
        raise StoreUnavailable(
            f"SILENE_HOME is on a network share ({fstype}): SQLite cannot lock it reliably. "
            "Put SILENE_HOME on a local disk",
            {"filesystem": fstype},
        )


# ---------------------------------------------------------------------------
# Instance lock
# ---------------------------------------------------------------------------


@dataclass
class InstanceLock:
    """An exclusive, non-blocking lock on ``<home>/silene.lock``.

    Held for the life of the process. Acquiring it twice in one process is
    a no-op; another process (or another handle) gets
    :class:`StoreUnavailable`.
    """

    path: Path
    _handle: IO[Any] | None = None

    @property
    def held(self) -> bool:
        return self._handle is not None

    def acquire(self) -> None:
        if self._handle is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+", encoding="utf-8")  # noqa: SIM115 - held open
        try:
            _lock(handle)
        except OSError as exc:
            handle.close()
            raise StoreUnavailable(
                "Another Silene process already uses this SILENE_HOME",
                {"lock": str(self.path)},
            ) from exc
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._handle = handle

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            _unlock(self._handle)
        finally:
            self._handle.close()
            self._handle = None


def _lock(handle: IO[Any]) -> None:
    if sys.platform.startswith("win"):
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle: IO[Any]) -> None:
    if sys.platform.startswith("win"):
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# Self-check
# ---------------------------------------------------------------------------


def selfcheck(home: Path, mirror_path: Path, state_path: Path) -> dict[str, Any]:
    """What ``silene selfcheck --json`` prints: versions, paths, lock."""
    version_ok = sqlite_version() >= MIN_SQLITE
    fts5 = fts5_available()
    share = network_share(home)
    lock = InstanceLock(home / LOCK_FILE)
    try:
        lock.acquire()
        lock_state = "free"
    except StoreUnavailable:
        lock_state = "held by another process"
    except OSError as exc:
        lock_state = f"unavailable: {exc.strerror or exc}"
    finally:
        lock.release()
    return {
        "ok": version_ok and fts5 and share is None and lock_state == "free",
        "sqlite_version": sqlite3.sqlite_version,
        "sqlite_minimum": ".".join(str(p) for p in MIN_SQLITE),
        "sqlite_ok": version_ok,
        "fts5": fts5,
        "home": str(home),
        "network_share": share,
        "mirror_path": str(mirror_path),
        "state_path": str(state_path),
        "lock": lock_state,
    }
