"""Screen 0: the system and space check (spec V1 §5.2, INS-07).

What the welcome screen shows before anything is read: where Silene
keeps its data, the free space against what a first copy needs, whether
that folder is private and writable, whether the local engine (SQLite
with FTS5, on a local disk, decision D-1) is usable, the port and the
version. The preconditions hold when every blocking check passes; the
welcome screen does not go on otherwise.
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

# Free space a first copy needs at least: the store, its journal and a
# backup before an update (INS-07). A volume the source announces is
# checked again before the copy (see :func:`required_bytes`).
MIN_FREE_BYTES = 256 * 1024 * 1024
# Bytes per record a copy takes in the store, generously (FTS5 included).
BYTES_PER_RECORD = 8 * 1024


@dataclass(frozen=True)
class Check:
    """One line of the report: ``key`` names its text (``assistant.system.<key>``)."""

    key: str
    ok: bool
    blocking: bool
    value: str | None = None


@dataclass(frozen=True)
class SystemReport:
    home: str
    free_bytes: int | None
    required_bytes: int
    port: int | None
    version: str
    checks: tuple[Check, ...]

    @property
    def ready(self) -> bool:
        return all(c.ok for c in self.checks if c.blocking)


def required_bytes(records: int | None = None) -> int:
    """Space a copy of ``records`` records needs (the minimum if unknown)."""
    if records is None:
        return MIN_FREE_BYTES
    return max(MIN_FREE_BYTES, records * BYTES_PER_RECORD * 2)


def _writable(home: Path) -> bool:
    try:
        home.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=home, prefix=".write-check-"):
            pass
    except OSError:
        return False
    return True


def _private(home: Path) -> bool:
    if os.name == "nt":  # pragma: no cover - ACLs, not mode bits
        return True
    try:
        mode = stat.S_IMODE(home.stat().st_mode)
    except OSError:
        return False
    return mode & 0o077 == 0


def _engine() -> bool:
    from app.store.environment import MIN_SQLITE, fts5_available, sqlite_version

    try:
        return sqlite_version() >= MIN_SQLITE and fts5_available()
    except Exception:
        return False


def _local_disk(home: Path) -> bool:
    from app.store.environment import network_share

    try:
        return network_share(home) is None
    except Exception:
        return False


def check(port: int | None, *, records: int | None = None) -> SystemReport:
    """The report of screen 0, measured now."""
    from app import __version__
    from app.runtime_paths import get_home_dir

    home = get_home_dir()
    writable = _writable(home)
    try:
        free: int | None = shutil.disk_usage(home).free
    except OSError:
        free = None
    needed = required_bytes(records)
    checks = (
        Check("writable", writable, True),
        Check("space", free is not None and free >= needed, True),
        Check("engine", _engine(), True),
        Check("local_disk", _local_disk(home), True),
        # Advice only: the folder of a desktop install is the user's own.
        Check("private", _private(home), False),
    )
    return SystemReport(
        home=str(home),
        free_bytes=free,
        required_bytes=needed,
        port=port,
        version=__version__,
        checks=checks,
    )
