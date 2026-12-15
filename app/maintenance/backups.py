"""Backups and restores for the API, the Maintenance page and the CLI (OPS-04).

Decisions I-10, I-33 and I-34 (lot L6-c). Thin callers (routes, pages,
``silene backup``) call these functions; the archive format is
:mod:`app.update.backup`, the restore :mod:`app.update.restore`.

* manual backups (``manual-*``) are never deleted by Silene: only by the
  operator (console, API, ``silene backup delete``); their creation is
  refused, before anything is written, when the disk lacks room
  (``backup_insufficient_space``, the computation of I-12);
* :func:`retention` gives the indicators the dashboard (lot L6-d) reads:
  ``conseil`` above :data:`MANUAL_ADVICE_COUNT` manual backups or when
  the free space is below the largest backup, ``incident`` once the
  backup taken before a migration would no longer fit (I-34);
* a restore is prepared while serving and applied at the next start
  (I-33); "restart now" is offered under a known supervisor only.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.errors import AppError
from app.maintenance.restart import control as restart_control
from app.update import backup, restore

MANUAL_ADVICE_COUNT = 10
JOB_KIND = "backup"
JOB_SOURCE = "backups"
UPLOAD_LABEL = "uploaded"


def _home() -> Path:
    from app.runtime_paths import get_home_dir

    return get_home_dir()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def backups_dir(home: Path | None = None) -> Path:
    return (home or _home()) / "backups"


def resolve(name: str, home: Path | None = None) -> Path:
    """The archive ``name`` in the backups directory: a plain name, a real file."""
    if not backup.NAME_RE.fullmatch(name):
        raise AppError(
            "invalid_parameter",
            "Not a backup name (auto-… or manual-…, ending in .silene-backup)",
            {"name": name[:100]},
            status_code=400,
        )
    path = backups_dir(home) / name
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise AppError(
            "backup_not_found", f"No backup named {name}", {"name": name}, status_code=404
        ) from None
    import stat

    if not stat.S_ISREG(info.st_mode):
        raise AppError(
            "backup_not_found", f"No backup named {name}", {"name": name}, status_code=404
        )
    return path


def kind_of(name: str) -> str:
    return "manual" if name.startswith(backup.MANUAL_PREFIX) else "automatic"


def describe(path: Path) -> dict[str, Any]:
    """One backup as listed: its name, size and manifest summary (members not read)."""
    stat = path.stat()
    entry: dict[str, Any] = {
        "name": path.name,
        "kind": kind_of(path.name),
        "pre_restore": path.name.startswith(backup.PRE_RESTORE_PREFIX),
        "size_bytes": stat.st_size,
        "created_at": None,
        "readable": True,
    }
    uploaded = backup.is_uploaded(path)
    entry["uploaded"] = uploaded
    try:
        manifest = backup.read_manifest(path)
    except AppError as exc:
        entry.update(readable=False, error=exc.message)
        return entry
    entry.update(
        {
            "created_at": manifest.get("created_at"),
            "format_version": manifest.get("format_version"),
            "silene_version": manifest.get("silene_version"),
            "label": manifest.get("label"),
            "reason": manifest.get("reason"),
            "mirror_included": manifest.get(
                "mirror_included", backup.MIRROR_MEMBER in manifest["members"]
            ),
            "config_revision": manifest.get("config_revision"),
            "publication": manifest.get("publication"),
            "oai_identity": manifest.get("oai_identity"),
            "secrets_omitted": manifest.get("secrets_omitted") or [],
            # An uploaded archive is never this installation's, whatever
            # its manifest says (OPS-01).
            "uploaded": uploaded,
            "same_installation": not uploaded
            and manifest.get("installation_id")
            == backup.installation_id(path.parent.parent, create=False),
        }
    )
    return entry


def list_backups(home: Path | None = None) -> list[dict[str, Any]]:
    """Every archive in the backups directory, newest first."""
    directory = backups_dir(home)
    try:
        names = os.listdir(directory)
    except FileNotFoundError:
        return []
    entries = []
    for name in names:
        if not backup.NAME_RE.fullmatch(name):
            continue
        with contextlib.suppress(AppError, FileNotFoundError):
            entries.append(describe(resolve(name, home)))
    entries.sort(key=lambda e: (backup.stamp_of(e["name"]), e["name"]), reverse=True)
    return entries


def create_manual(
    *,
    label: str | None = None,
    include_mirror: bool = True,
    free: Callable[[Path], int] = backup.free_bytes,
) -> dict[str, Any]:
    """A manual backup now (refused without room; never deleted by Silene)."""
    layout = backup.Layout.current()
    path = backup.create(
        layout,
        label=(label or "").strip()[:60] or None,
        kind="manual",
        include_mirror=include_mirror,
        free=free,
        extra={"reason": "manual"},
        space_code="backup_insufficient_space",
    )
    return describe(path)


def verify_backup(name: str) -> dict[str, Any]:
    """Every member against its checksum; the archive's summary."""
    path = resolve(name)
    backup.verify(path)
    return {**describe(path), "verified": True, "verified_at": _now()}


def delete_backup(name: str) -> dict[str, Any]:
    """Delete a backup (an operator's action, I-34); not the undo of a pending restore."""
    path = resolve(name)
    pending = restore.state(_home())["pending"]
    if pending and pending.get("pre_restore_backup") == name:
        raise AppError(
            "backup_in_use",
            "This backup is the way back from the restore prepared: cancel the restore, "
            "or apply it, before deleting it",
            {"name": name},
            status_code=409,
        )
    entry = describe(path)
    path.unlink()
    with contextlib.suppress(FileNotFoundError):
        backup.provenance_path(path).unlink()
    return entry


def import_upload(write: Callable[[Path], int], *, label: str | None = None) -> dict[str, Any]:
    """An archive brought from elsewhere: written by ``write``, checked, kept as manual.

    ``write(path)`` writes the bytes to ``path`` and returns their count.
    Nothing is kept unless the whole archive verifies.
    """
    directory = backups_dir()
    backup._private_dir(directory)
    stamp = backup.stamp_now()
    target = directory / backup.archive_name("manual", label or UPLOAD_LABEL, stamp)
    partial = directory / f".upload-{stamp}.part"
    try:
        size = write(partial)
        if size == 0:
            raise AppError("invalid_file", "The file is empty", status_code=400)
        backup.verify(partial)
        # Its provenance first: kept, it is never taken for one made here.
        backup.mark_uploaded(target, uploaded_at=_now())
        os.replace(partial, target)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            partial.unlink()
        if not target.exists():
            with contextlib.suppress(FileNotFoundError):
                backup.provenance_path(target).unlink()
        raise
    return describe(target)


# ---------------------------------------------------------------------------
# Retention and disk space (decision I-34)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Indicator:
    """One maintenance indicator, as the dashboard of L6-d shows it."""

    id: str
    level: str  # "ok" | "conseil" | "incident" | "inconnu"
    measured_at: str
    value: dict[str, Any]
    action: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "level": self.level,
            "measured_at": self.measured_at,
            "value": self.value,
            "action": self.action,
        }


def retention(free: Callable[[Path], int] = backup.free_bytes) -> dict[str, Any]:
    """The rule (automatic: 7 kept; manual: the operator's), the figures and indicators."""
    entries = list_backups()
    manual = [e for e in entries if e["kind"] == "manual"]
    automatic = [e for e in entries if e["kind"] == "automatic"]
    measured = _now()
    layout: backup.Layout | None
    try:
        layout = backup.Layout.current()
    except AppError:
        layout = None
    try:
        available: int | None = free(backups_dir())
    except OSError:
        available = None
    largest = max((e["size_bytes"] for e in entries), default=0)
    needed = backup.required_bytes(layout) if layout is not None else None
    manual_total = sum(e["size_bytes"] for e in manual)
    indicators = [
        Indicator(
            id="backups.manual_count",
            level="conseil" if len(manual) > MANUAL_ADVICE_COUNT else "ok",
            measured_at=measured,
            value={"count": len(manual), "total_bytes": manual_total},
            action="download_then_delete_oldest" if len(manual) > MANUAL_ADVICE_COUNT else None,
        ),
        Indicator(
            id="backups.free_space",
            level="inconnu"
            if available is None
            else ("conseil" if entries and available < largest else "ok"),
            measured_at=measured,
            value={"free_bytes": available, "largest_backup_bytes": largest},
            action="free_disk_space" if available is not None and available < largest else None,
        ),
        Indicator(
            id="backups.pre_migration_space",
            level="inconnu"
            if available is None or needed is None
            else ("incident" if available < needed else "ok"),
            measured_at=measured,
            value={"free_bytes": available, "required_bytes": needed},
            action="free_disk_space"
            if available is not None and needed is not None and available < needed
            else None,
        ),
    ]
    failed = restore.state(_home())["failed"]
    if failed is not None:
        indicators.append(
            Indicator(
                id="restore.abandoned",
                level="incident",
                measured_at=str(failed.get("failed_at") or measured),
                value={"archive": failed.get("archive"), "error": failed.get("error")},
                action="read_the_error_then_acknowledge",
            )
        )
    return {
        "rule": {"automatic_kept": backup.KEEP_AUTOMATIC, "manual": "operator"},
        "manual": {"count": len(manual), "total_bytes": manual_total},
        "automatic": {"count": len(automatic)},
        "free_bytes": available,
        "largest_backup_bytes": largest,
        "pre_migration_required_bytes": needed,
        "indicators": [i.as_dict() for i in indicators],
    }


# ---------------------------------------------------------------------------
# Restores (decision I-33)
# ---------------------------------------------------------------------------


def restart_state() -> dict[str, Any]:
    return restart_control.state()


def restore_state() -> dict[str, Any]:
    return {**restore.state(_home()), "restart": restart_state()}


def prepare_restore(name: str) -> dict[str, Any]:
    """Check, back up the present and stage ``name``; applied at the next start."""
    path = resolve(name)
    record = restore.prepare(path, _home())
    return {"pending": record, "applies": "next_start", "restart": restart_state()}


def cancel_restore() -> dict[str, Any]:
    """Cancel the prepared restore, else clear the incident of an abandoned one."""
    home = _home()
    record = restore.cancel(home)
    if record is not None:
        return {"cancelled": record}
    failed = restore.acknowledge_failure(home)
    if failed is not None:
        return {"acknowledged": failed}
    raise AppError("not_found", "No restore is prepared", status_code=404)


def request_restart() -> Callable[[], None]:
    """Ask for a restart; the caller stops the server once it has answered."""
    return restart_control.request()


def overview() -> dict[str, Any]:
    """The Maintenance zone: backups, retention, restore, restart, credentials."""
    from app.dependencies import container
    from app.maintenance.credentials import missing_credentials

    return {
        "directory": str(backups_dir()),
        "backups": list_backups(),
        "retention": retention(),
        "restore": restore.state(_home()),
        "restart": restart_state(),
        "credentials_missing": missing_credentials(container.config_manager.config),
    }


# ---------------------------------------------------------------------------
# The backup job
# ---------------------------------------------------------------------------


class BackupTask:
    """A manual backup as a job (``POST /admin/v1/backups``, the console)."""

    def __init__(self, params: dict[str, Any]) -> None:
        self.params = params

    def run(self, ctx: Any) -> None:
        entry = create_manual(
            label=self.params.get("label"),
            include_mirror=bool(self.params.get("include_mirror", True)),
        )
        ctx.progress(checkpoint=entry["name"], counters={"bytes": int(entry["size_bytes"])})

    def validate(self, ctx: Any) -> None:
        """Nothing to validate: the archive was verified as it was written."""

    def activate(self, ctx: Any) -> None:
        """Nothing to activate: the archive is in the backups directory."""

    def abandon(self, ctx: Any) -> None:
        """Nothing half-written survives :func:`backup.create`."""


def submit_backup(*, label: str | None, include_mirror: bool) -> Any:
    """Queue a manual backup; the job's checkpoint names the archive once written."""
    from app.dependencies import container

    return container.jobs.submit(
        JOB_KIND,
        JOB_SOURCE,
        {"label": (label or "").strip()[:60] or None, "include_mirror": include_mirror},
    )
