"""Backups, restores and restart over the admin API (OPS-04; I-10, I-33, I-34).

Thin: :mod:`app.maintenance.backups` decides.

* ``GET    /admin/v1/backups``: backups, retention advice, restore and
  restart state, credentials to re-enter;
* ``POST   /admin/v1/backups``: a manual backup, as a job (``202``);
* ``POST   /admin/v1/backups/upload``: an archive brought from elsewhere
  (the request body), kept as a manual backup once it verifies;
* ``GET    /admin/v1/backups/{name}``: one backup;
* ``GET    /admin/v1/backups/{name}/download``: the archive;
* ``POST   /admin/v1/backups/{name}/verify``: every member checked;
* ``DELETE /admin/v1/backups/{name}``: delete it (I-34);
* ``GET    /admin/v1/restore``: the prepared restore, an abandoned one, the last;
* ``POST   /admin/v1/restore``: prepare a restore, applied at the next start;
* ``DELETE /admin/v1/restore``: cancel it (or clear an abandoned one's incident);
* ``POST   /admin/v1/restart``: restart now, under a known supervisor only.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.auth.dependencies import require_admin_key
from app.errors import AppError
from app.maintenance import backups
from app.update import backup

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

router = APIRouter(prefix="/admin/v1", tags=["admin", "backups"])
_ADMIN = [Depends(require_admin_key)]


class BackupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, max_length=60)
    include_mirror: bool = True


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    backup: str = Field(min_length=1, max_length=200)


@router.get("/backups", dependencies=_ADMIN)
def list_backups() -> dict[str, Any]:
    return backups.overview()


@router.post("/backups", dependencies=_ADMIN, status_code=202)
def create_backup(payload: BackupRequest | None = None) -> dict[str, Any]:
    request = payload or BackupRequest()
    job = backups.submit_backup(label=request.label, include_mirror=request.include_mirror)
    return {"job_id": job.id, "state": job.state}


@router.post("/backups/upload", dependencies=_ADMIN, status_code=201)
async def upload_backup(
    request: Request, label: str | None = Query(default=None, max_length=60)
) -> dict[str, Any]:
    room = backup.free_bytes(backups.backups_dir()) - backup.MARGIN_BYTES
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > room:
        raise _too_large(room)
    chunks = request.stream()

    async def write_all(target: Path) -> int:
        size = 0
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
        with os.fdopen(fd, "wb") as out:
            async for chunk in chunks:
                size += len(chunk)
                if size > room:
                    raise _too_large(room)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        return size

    written: dict[str, int] = {}
    directory = backups.backups_dir()
    backup._private_dir(directory)
    partial = directory / f".upload-{backup.stamp_now()}.part"
    try:
        written["size"] = await write_all(partial)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise

    def keep(target: Path) -> int:
        os.replace(partial, target)
        return written["size"]

    try:
        return await run_in_threadpool(backups.import_upload, keep, label=label)
    finally:
        partial.unlink(missing_ok=True)


def _too_large(room: int) -> AppError:
    return AppError(
        "backup_insufficient_space",
        "Not enough free disk space for this archive",
        {"available_bytes": max(room, 0)},
        status_code=507,
    )


@router.get("/backups/{name}", dependencies=_ADMIN)
def get_backup(name: str) -> dict[str, Any]:
    return backups.describe(backups.resolve(name))


@router.get("/backups/{name}/download", dependencies=_ADMIN)
def download_backup(name: str) -> FileResponse:
    path = backups.resolve(name)
    return FileResponse(path, media_type="application/zip", filename=path.name)


@router.post("/backups/{name}/verify", dependencies=_ADMIN)
def verify_backup(name: str) -> dict[str, Any]:
    return backups.verify_backup(name)


@router.delete("/backups/{name}", dependencies=_ADMIN)
def delete_backup(name: str) -> dict[str, Any]:
    return {"deleted": backups.delete_backup(name)}


@router.get("/restore", dependencies=_ADMIN)
def restore_state() -> dict[str, Any]:
    return backups.restore_state()


@router.post("/restore", dependencies=_ADMIN, status_code=202)
def prepare_restore(payload: RestoreRequest) -> dict[str, Any]:
    return backups.prepare_restore(payload.backup)


@router.delete("/restore", dependencies=_ADMIN)
def cancel_restore() -> dict[str, Any]:
    return backups.cancel_restore()


@router.post("/restart", dependencies=_ADMIN, status_code=202)
def restart(tasks: BackgroundTasks) -> JSONResponse:
    stop = backups.request_restart()
    # Stopped once this answer is sent: the server drains, then exits.
    tasks.add_task(stop)
    return JSONResponse(
        {"restarting": True, "supervisor": backups.restart_state()["supervisor"]},
        status_code=202,
        background=tasks,
    )
