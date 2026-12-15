"""The Maintenance page: backups and restores (OPS-04; I-10, I-33, I-34; lot L6-c).

Thin: each route checks the session (and the CSRF token of a POST),
calls :mod:`app.maintenance.backups` and renders.

* ``GET  /admin/ui/maintenance``: backups, retention advice, restore state;
* ``POST /admin/ui/maintenance/backups``: a manual backup (a job);
* ``GET  /admin/ui/maintenance/backups/{name}/download``: the archive;
* ``POST /admin/ui/maintenance/backups/{name}/verify``;
* ``POST /admin/ui/maintenance/backups/{name}/delete``: asks first;
* ``POST /admin/ui/maintenance/backups/{name}/restore``: asks first, then
  prepares the restore, applied at the next start;
* ``POST /admin/ui/maintenance/restore/cancel``: cancels it (or clears
  the incident of an abandoned one);
* ``POST /admin/ui/maintenance/restart``: only under a known supervisor.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui.routes import _enforce_csrf, _error, _form, _render, _require_login_key_id
from app.errors import AppError
from app.i18n import EN, resolve_lang, translator
from app.logging import get_logger
from app.maintenance import backups
from app.user_errors import UiError

logger = get_logger("silene.admin_ui.maintenance")

router = APIRouter(prefix="/admin/ui/maintenance", tags=["admin-ui"])


def _t(request: Request) -> Callable[[str], str]:
    return translator(resolve_lang(request))


def _message(request: Request, exc: AppError) -> str | UiError:
    """The page's own text for ``exc``, else the error catalogue's (decision I-35)."""
    key = f"maintenance.error.{exc.code}"
    return _t(request)(key) if key in EN else _error(request, exc)


def _page(
    request: Request,
    *,
    message: str | None = None,
    error: str | UiError | None = None,
    confirm: dict[str, Any] | None = None,
    restarting: bool = False,
    status_code: int = 200,
    background: BackgroundTasks | None = None,
) -> HTMLResponse:
    try:
        state = backups.overview()
    except AppError as exc:
        state, error = None, error or _message(request, exc)
    response = _render(
        "maintenance.html",
        request,
        status_code=status_code,
        state=state,
        message=message,
        error=error,
        confirm=confirm,
        restarting=restarting,
    )
    if background is not None:
        response.background = background
    return response


@router.get("", response_class=HTMLResponse)
def maintenance_page(request: Request) -> Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    return _page(request)


async def _guard(request: Request) -> str | Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    return key_id


@router.post("/backups", response_class=HTMLResponse)
async def create_backup(request: Request) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    form = await _form(request)
    label = (form.get("label") or "").strip()[:60] or None
    include_mirror = form.get("include_mirror") == "yes"
    try:
        job = await run_in_threadpool(
            backups.submit_backup, label=label, include_mirror=include_mirror
        )
    except AppError as exc:
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    logger.info("backup_requested", key_id=key_id, job_id=job.id)
    return _page(request, message=_t(request)("maintenance.created").format(job=job.id))


@router.get("/backups/{name}/download")
def download_backup(request: Request, name: str) -> Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    try:
        path = backups.resolve(name)
    except AppError as exc:
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    logger.info("backup_downloaded", key_id=key_id, backup=name)
    return FileResponse(path, media_type="application/zip", filename=path.name)


@router.post("/backups/{name}/verify", response_class=HTMLResponse)
async def verify_backup(request: Request, name: str) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    try:
        await run_in_threadpool(backups.verify_backup, name)
    except AppError as exc:
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    return _page(request, message=_t(request)("maintenance.verified").format(name=name))


@router.post("/backups/{name}/delete", response_class=HTMLResponse)
async def delete_backup(request: Request, name: str) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    form = await _form(request)
    if form.get("confirm") != "yes":
        return _page(request, confirm={"action": "delete", "name": name})
    try:
        await run_in_threadpool(backups.delete_backup, name)
    except AppError as exc:
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    logger.info("backup_deleted", key_id=key_id, backup=name)
    return _page(request, message=_t(request)("maintenance.deleted").format(name=name))


@router.post("/backups/{name}/restore", response_class=HTMLResponse)
async def restore_backup(request: Request, name: str) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    form = await _form(request)
    if form.get("confirm") != "yes":
        try:
            entry = backups.describe(backups.resolve(name))
        except AppError as exc:
            return _page(request, error=_message(request, exc), status_code=exc.status_code)
        return _page(request, confirm={"action": "restore", "name": name, "backup": entry})
    try:
        await run_in_threadpool(backups.prepare_restore, name)
    except AppError as exc:
        logger.info("restore_refused", key_id=key_id, code=exc.code)
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    logger.warning("restore_prepared", key_id=key_id, backup=name)
    return _page(request, message=_t(request)("maintenance.restore.prepared").format(name=name))


@router.post("/restore/cancel", response_class=HTMLResponse)
async def cancel_restore(request: Request) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    try:
        result = await run_in_threadpool(backups.cancel_restore)
    except AppError as exc:
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    key = "maintenance.restore.cancelled" if "cancelled" in result else "maintenance.failed.cleared"
    return _page(request, message=_t(request)(key))


@router.post("/restart", response_class=HTMLResponse)
async def restart(request: Request) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    try:
        stop = backups.request_restart()
    except AppError as exc:
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    logger.warning("restart_from_console", key_id=key_id)
    tasks = BackgroundTasks()
    tasks.add_task(stop)
    return _page(request, restarting=True, status_code=202, background=tasks)
