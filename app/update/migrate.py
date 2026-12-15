"""Migrate with a backup first, restore on failure (decision I-12).

At the first start of a new version (``silene run``/``silene start``, the
container's start) and in ``silene update migrate`` (driven by the server
archive's ``install.sh --upgrade``):

1. nothing to migrate: nothing is written, no backup;
2. a database newer than this Silene: refused (an older version would
   misread it; restore a matching backup or install the newer version);
3. otherwise, with the instance lock held: a backup (refused, before any
   change, when the disk lacks room), then each migration; on failure the
   backup is restored and the error says so.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app import __version__
from app.errors import AppError
from app.update import backup


@dataclass(frozen=True)
class Step:
    """One schema to bring up to date."""

    name: str
    path: Path
    found: Callable[[Path], int]  # schema version in the file
    target: int  # schema version this Silene writes
    apply: Callable[[Path], None]

    def pending(self) -> bool:
        if not self.path.exists():
            return False
        version = self.found(self.path)
        if version > self.target:
            raise AppError(
                "update_schema_newer",
                f"The {self.name} database ({self.path}) has schema version {version}, "
                f"newer than this Silene ({__version__}, schema {self.target}): install "
                "the newer version again, or restore a backup made by this one.",
                {"database": self.name, "found": version, "supported": self.target},
                status_code=409,
            )
        return version < self.target


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def _state_found(path: Path) -> int:
    from app.storage.migrations import current_version

    conn = _connect(path)
    try:
        return current_version(conn)
    finally:
        conn.close()


def _state_apply(path: Path) -> None:
    from app.storage.migrations import migrate

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        migrate(conn)
    finally:
        conn.close()


def _mirror_found(path: Path) -> int:
    from app.store.schema import schema_version

    conn = _connect(path)
    try:
        return schema_version(conn)
    finally:
        conn.close()


def _mirror_apply(path: Path) -> None:
    from app.store.schema import migrate

    conn = _connect(path)
    try:
        conn.execute("PRAGMA busy_timeout = 5000")
        migrate(conn)
    finally:
        conn.close()


def default_steps(layout: backup.Layout) -> list[Step]:
    from app.storage.migrations import MIGRATIONS
    from app.store.schema import SCHEMA_VERSION

    return [
        Step(
            "state",
            layout.state_db,
            _state_found,
            max(m.version for m in MIGRATIONS),
            _state_apply,
        ),
        Step("mirror", layout.mirror_db, _mirror_found, SCHEMA_VERSION, _mirror_apply),
    ]


@dataclass
class Outcome:
    status: str  # "up_to_date" | "migrated"
    backup: str | None = None
    migrated: list[str] = field(default_factory=list)
    pruned: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "backup": self.backup,
            "migrated": self.migrated,
            "pruned": self.pruned,
            "version": __version__,
        }


def migrate_with_backup(
    layout: backup.Layout,
    *,
    steps: list[Step] | None = None,
    label: str | None = None,
    free: Callable[[Path], int] | None = None,
    on_backup: Callable[[Path], None] | None = None,
) -> Outcome:
    """Bring every schema up to date, behind a backup (I-12).

    ``on_backup`` is told the backup's path once it exists, before the
    first migration step: ``update apply`` can then restore it even when
    this process dies without a word (a signal, a crash).
    """
    from app.store.environment import LOCK_FILE, InstanceLock, StoreUnavailable

    steps = steps if steps is not None else default_steps(layout)
    pending = [s for s in steps if s.pending()]
    if not pending:
        return Outcome("up_to_date")

    lock = InstanceLock(layout.home / LOCK_FILE)
    try:
        lock.acquire()
    except StoreUnavailable:
        raise AppError(
            "update_service_running",
            "Silene is running on this data directory: stop the service before migrating.",
            {"home": str(layout.home)},
            status_code=409,
        ) from None
    try:
        archive = backup.create(
            layout,
            label=label or f"pre-update-{__version__}",
            free=free or backup.free_bytes,
            extra={"reason": "pre-update", "target_version": __version__},
        )
        if on_backup is not None:
            on_backup(archive)
        done: list[str] = []
        for step in pending:
            try:
                step.apply(step.path)
            except Exception as exc:
                _restore_after(archive, layout, step, exc)
            done.append(step.name)
        pruned = backup.prune(layout.backups_dir)
    finally:
        lock.release()
    return Outcome("migrated", str(archive), done, [p.name for p in pruned])


def _restore_after(archive: Path, layout: backup.Layout, step: Step, exc: Exception) -> None:
    details: dict[str, object] = {
        "step": step.name,
        "backup": str(archive),
        "cause": type(exc).__name__,
    }
    try:
        # Same process, the backup taken a moment ago: an update's own
        # rollback, no suspension (decisions I-19, I-33); the read guard
        # of I-15 suffices. The instance lock is the caller's.
        from app.update import restore

        restore.restore_now(archive, layout.home, rollback=True, locked=True)
    except Exception as restore_exc:
        details["restore_error"] = type(restore_exc).__name__
        raise AppError(
            "update_restore_failed",
            f"Migrating the {step.name} database failed, and restoring the backup "
            f"{archive} failed too: restore it by hand with `silene update restore "
            f"--backup {archive}` before starting any version.",
            details,
            status_code=500,
        ) from exc
    raise AppError(
        "update_migration_failed",
        f"Migrating the {step.name} database failed ({type(exc).__name__}); the data "
        f"was restored from {archive}. The previous version can be started again.",
        details,
        status_code=500,
    ) from exc
