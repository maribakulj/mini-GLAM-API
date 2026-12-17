"""The dashboard page and its level C acknowledgement (spec V1 §13.1, lot L6-d).

Thin: :mod:`app.dashboard.service` measures, builds and decides.

* ``GET  /admin/ui``: the seven zones;
* ``POST /admin/ui/support-level/acknowledge``: the expert acknowledgement
  of the level C measured on the source (decision I-2), with its reason
  and an explicit confirmation;
* ``POST /admin/ui/support-level/withdraw``: withdraw it;
* ``POST /admin/ui/source/confirm-internal``: "it is our internal server",
  a revision with ``backend.address_scope: internal`` (decision I-60).

The suspend, resume, "check the source now" and update-check forms post
to the routes of :mod:`app.admin_ui.routes`, which come back here.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui.auth import get_ui_key_id
from app.admin_ui.routes import _enforce_csrf, _error, _form, _render, _require_login
from app.dashboard import service
from app.dashboard.text import say, show_date, when
from app.errors import AppError
from app.i18n import resolve_lang, translator
from app.logging import get_logger
from app.user_errors import UiError

logger = get_logger("silene.admin_ui.dashboard")

router = APIRouter(prefix="/admin/ui", tags=["admin-ui"])

_NOTICES = {
    "level_c": "dashboard.level_c.done",
    "level_c_withdrawn": "dashboard.level_c.withdrawn",
    "internal_confirmed": "dashboard.confirm_internal.done",
}


def _page(
    request: Request,
    *,
    notice: str | None = None,
    error: str | UiError | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    board = service.current()
    return _render(
        "dashboard.html",
        request,
        status_code=status_code,
        board=board,
        say=say,
        when=when,
        show_date=show_date,
        notice=notice,
        error=error,
    )


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request) -> Response:
    """The seven zones, measured now (the source checked, never written)."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    done = _NOTICES.get(request.query_params.get("done", ""))
    notice = translator(resolve_lang(request))(done) if done else None
    return _page(request, notice=notice)


async def _refused(request: Request, exc: AppError) -> HTMLResponse:
    logger.warning("level_c_acknowledgement_refused", code=exc.code)
    return await run_in_threadpool(
        _page, request, error=_error(request, exc), status_code=exc.status_code
    )


@router.post("/support-level/acknowledge", response_class=HTMLResponse)
async def acknowledge(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    form = await _form(request)
    key_id = get_ui_key_id(request)
    if form.get("confirm") != "yes":
        t = translator(resolve_lang(request))
        return await run_in_threadpool(
            _page, request, error=t("dashboard.level_c.unconfirmed"), status_code=400
        )
    try:
        await run_in_threadpool(service.acknowledge_level_c, form.get("reason", ""), key_id=key_id)
    except AppError as exc:
        return await _refused(request, exc)
    logger.warning("level_c_acknowledged", key_id=key_id)
    return RedirectResponse("/admin/ui?done=level_c", status_code=303)


@router.post("/support-level/withdraw", response_class=HTMLResponse)
async def withdraw(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    key_id = get_ui_key_id(request)
    try:
        await run_in_threadpool(service.withdraw_level_c, key_id=key_id)
    except AppError as exc:
        return await _refused(request, exc)
    logger.warning("level_c_acknowledgement_withdrawn", key_id=key_id)
    return RedirectResponse("/admin/ui?done=level_c_withdrawn", status_code=303)


@router.post("/source/confirm-internal", response_class=HTMLResponse)
async def confirm_internal(request: Request) -> Response:
    """The source's qualified name is the institution's server (decision I-60)."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    key_id = get_ui_key_id(request)
    try:
        await run_in_threadpool(service.confirm_internal, key_id=key_id)
    except AppError as exc:
        logger.warning("source_internal_confirmation_refused", code=exc.code)
        return await run_in_threadpool(
            _page, request, error=_error(request, exc), status_code=exc.status_code
        )
    logger.warning("source_internal_confirmed", key_id=key_id)
    return RedirectResponse("/admin/ui?done=internal_confirmed", status_code=303)
