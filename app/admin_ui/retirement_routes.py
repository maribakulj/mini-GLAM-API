"""The « Retirer Silene » page (spec V1 §13.4, INS-09, TST-22; decision I-38, lot L6-g).

Thin: each route checks the session (and the CSRF token of a POST),
calls :mod:`app.maintenance.retirement` or :mod:`app.maintenance.erasure`
and renders. Every action but resuming the synchronisations asks first.

* ``GET  /admin/ui/retire``: the impact, each action and where it stands,
  the data directory, and erasing (desktop app) or the server commands;
* ``POST /admin/ui/retire/{action}``: ``unpublish``, ``revoke-keys``,
  ``stop-jobs``, ``resume-jobs``, ``delete-mirror``;
* ``GET  /admin/ui/retire/export-config``: the settings without secrets;
* ``POST /admin/ui/retire/backup``: a backup (a job, L6-c);
* ``POST /admin/ui/retire/erase``: the desktop app only, with the typed
  word; the launcher then stops, erases and exits.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui.routes import _enforce_csrf, _error, _form, _render, _require_login_key_id
from app.errors import AppError
from app.i18n import resolve_lang, translator
from app.logging import get_logger
from app.maintenance import backups, erasure, retirement
from app.user_errors import UiError

logger = get_logger("silene.admin_ui.retirement")

router = APIRouter(prefix="/admin/ui/retire", tags=["admin-ui"])

# Action -> (service function, whether it asks first).
_ACTIONS: dict[str, tuple[Callable[..., dict[str, Any]], bool]] = {
    "unpublish": (retirement.unpublish, True),
    "revoke-keys": (retirement.revoke_partner_keys, True),
    "stop-jobs": (retirement.stop_jobs, True),
    "resume-jobs": (retirement.resume_jobs, False),
    "delete-mirror": (retirement.delete_mirror, True),
}


def _t(request: Request) -> Callable[[str], str]:
    return translator(resolve_lang(request))


def _page(
    request: Request,
    *,
    message: str | None = None,
    error: str | UiError | None = None,
    confirm: str | None = None,
    erasing: bool = False,
    status_code: int = 200,
    background: BackgroundTasks | None = None,
) -> HTMLResponse:
    try:
        state: dict[str, Any] | None = retirement.overview()
    except AppError as exc:
        state, error = None, error or _error(request, exc)
    response = _render(
        "retire.html",
        request,
        status_code=status_code,
        state=state,
        message=message,
        error=error,
        confirm=confirm,
        erasing=erasing,
        erase_word=erasure.CONFIRMATIONS.get(resolve_lang(request), erasure.CONFIRMATIONS["en"]),
    )
    if background is not None:
        response.background = background
    return response


async def _guard(request: Request) -> str | Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    return key_id


@router.get("", response_class=HTMLResponse)
def retire_page(request: Request) -> Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    return _page(request)


@router.get("/export-config")
def export_config(request: Request) -> Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    logger.info("config_exported", key_id=key_id)
    return PlainTextResponse(
        retirement.export_config(),
        media_type="application/yaml; charset=utf-8",
        headers={"content-disposition": "attachment; filename=silene-config.yaml"},
    )


@router.post("/backup", response_class=HTMLResponse)
async def create_backup(request: Request) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    try:
        job = await run_in_threadpool(backups.submit_backup, label="retire", include_mirror=True)
    except AppError as exc:
        return _page(request, error=_error(request, exc), status_code=exc.status_code)
    logger.info("backup_requested", key_id=key_id, job_id=job.id)
    return _page(request, message=_t(request)("retire.export.backup.started").format(job=job.id))


@router.post("/erase", response_class=HTMLResponse)
async def erase(request: Request) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    form = await _form(request)
    try:
        stop = await run_in_threadpool(erasure.request, form.get("confirmation") or "")
    except AppError as exc:
        logger.info("erase_refused", key_id=key_id, code=exc.code)
        return _page(request, error=_error(request, exc), status_code=exc.status_code)
    logger.warning("erase_from_console", key_id=key_id)
    tasks = BackgroundTasks()
    tasks.add_task(stop)
    return _page(request, erasing=True, status_code=202, background=tasks)


@router.post("/{action}", response_class=HTMLResponse)
async def act(request: Request, action: str) -> Response:
    key_id = await _guard(request)
    if not isinstance(key_id, str):
        return key_id
    if action not in _ACTIONS:
        return _page(request, error=_t(request)("retire.unknown"), status_code=404)
    run, asks = _ACTIONS[action]
    form = await _form(request)
    if asks and form.get("confirm") != "yes":
        return _page(request, confirm=action)
    try:
        await run_in_threadpool(run, key_id=key_id)
    except AppError as exc:
        logger.info("retire_refused", key_id=key_id, action=action, code=exc.code)
        return _page(request, error=_error(request, exc), status_code=exc.status_code)
    logger.warning("retire_action", key_id=key_id, action=action)
    return _page(request, message=_t(request)(f"retire.done.{action.replace('-', '_')}"))
