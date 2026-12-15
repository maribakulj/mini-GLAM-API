"""Publication suspended after a manual restore (decision I-19, OPS-04).

A restore asked for by the operator (``silene update restore``) puts back
a state whose distance from the present nobody sees: a configuration
that predates an emergency unpublication, records a later full
synchronisation had withdrawn. So it always leaves the publication
suspended, whatever the mode and the age of the backup:

1. after a successful restore, the CLI writes
   ``SILENE_HOME/data/restore_pending.json`` (0600: archive, date of the
   backup, date of the restore). The restore itself (:func:`backup.restore`)
   stays an operation on files, run with the service stopped;
2. at the next start, before the scheduler and before any request is
   served, :func:`apply_pending` suspends a serving publication with the
   reason ``restored_from_backup: <archive>``, then deletes the marker.
   If the suspension fails, the start is refused and the marker stays.

Exempt: the automatic rollback of an update (``--rollback``, passed by
:mod:`app.update.install` for the backup it took minutes earlier with the
service stopped) and the restore that :mod:`app.update.migrate` does
within the same process after a failed migration. The read guard of
I-15 covers those.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.errors import AppError

MARKER_FILE = "restore_pending.json"
REASON_PREFIX = "restored_from_backup"


def marker_path(home: Path) -> Path:
    return home / "data" / MARKER_FILE


def write(home: Path, *, archive: Path, backup_created_at: str | None) -> Path:
    """Record that the publication must be suspended at the next start."""
    from app.runtime_paths import write_private_file

    path = marker_path(home)
    payload = {
        "archive": archive.name,
        "backup_created_at": backup_created_at,
        "restored_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    staging = path.with_name(path.name + ".tmp")
    write_private_file(staging, json.dumps(payload, indent=2))
    staging.replace(path)
    return path


def read(home: Path) -> dict[str, Any] | None:
    """The pending marker, or ``None``. An unreadable one still counts."""
    path = marker_path(home)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        return {"archive": "unknown"}
    return data


def reason(marker: dict[str, Any]) -> str:
    archive = str(marker.get("archive") or "unknown")
    return f"{REASON_PREFIX}: {archive}"


def apply_pending(
    home: Path,
    *,
    serving: Callable[[], bool],
    suspend: Callable[[str], object],
) -> str | None:
    """Suspend a serving publication if a manual restore is pending.

    Returns the suspension reason when a marker was handled (``None``
    without one). Raises :class:`AppError` ``restore_suspension_failed``
    when the suspension fails: the marker is kept, and the caller must
    not serve.
    """
    marker = read(home)
    if marker is None:
        return None
    why = reason(marker)
    if serving():
        try:
            suspend(why)
        except Exception as exc:
            raise AppError(
                "restore_suspension_failed",
                "A backup was restored by hand, and suspending the publication before "
                f"serving failed ({type(exc).__name__}). Silene does not start: fix the "
                f"cause (configuration file writable?) and start again; "
                f"{marker_path(home)} is kept until the suspension succeeds.",
                {"marker": str(marker_path(home))},
                status_code=500,
            ) from exc
    with contextlib.suppress(FileNotFoundError):
        marker_path(home).unlink()
    return why
