"""The "History" page of the expert console (OPS-01; decisions I-31, I-32).

Thin: each route checks the session (and the CSRF token of a POST), calls
:mod:`app.publication.history` and renders.

* ``GET  /admin/ui/config/history``: revisions kept, seed state;
* ``POST /admin/ui/config/history/{n}/rollback``: a new revision with the
  content of ``n``; a widening asks for a confirmation of the pair
  (active, target) on the page first;
* ``POST /admin/ui/config/history/import``: the declared seed, likewise.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui.routes import _enforce_csrf, _error, _form, _render, _require_login_key_id
from app.errors import AppError
from app.i18n import EN, resolve_lang, translator
from app.logging import get_logger
from app.publication import history
from app.user_errors import UiError

logger = get_logger("silene.admin_ui.history")

router = APIRouter(prefix="/admin/ui/config/history", tags=["admin-ui"])


def _t(request: Request) -> Callable[[str], str]:
    return translator(resolve_lang(request))


def _message(request: Request, exc: AppError) -> str | UiError:
    """The page's own text for ``exc``, else the error catalogue's (decision I-35)."""
    key = f"history.error.{exc.code}"
    return _t(request)(key) if key in EN else _error(request, exc)


def _page(
    request: Request,
    *,
    message: str | None = None,
    error: str | UiError | None = None,
    confirm: dict[str, Any] | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    try:
        state = history.history_state()
    except AppError as exc:
        return _render(
            "history.html",
            request,
            status_code=exc.status_code,
            state=None,
            error=_message(request, exc),
        )
    return _render(
        "history.html",
        request,
        status_code=status_code,
        state=state,
        message=message,
        error=error,
        confirm=confirm,
    )


@router.get("", response_class=HTMLResponse)
def history_page(request: Request) -> Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    return _page(request)


async def _change(request: Request, action: str, target: int | None = None) -> Response:
    key_id = _require_login_key_id(request)
    if not isinstance(key_id, str):
        return key_id
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    form = await _form(request)
    confirm = None
    if form.get("confirm_active") and form.get("confirm_target"):
        try:
            confirm = history.Confirmation(
                active=int(form["confirm_active"]), target=form["confirm_target"][:64]
            )
        except ValueError:
            return _page(request, error=_t(request)("history.error.invalid"), status_code=400)
    reason = (form.get("reason") or "").strip()[:500] or None
    try:
        if action == "rollback" and target is not None:
            result = await run_in_threadpool(
                history.rollback, target, confirm=confirm, key_id=key_id, reason=reason
            )
        else:
            result = await run_in_threadpool(
                history.import_file, confirm=confirm, key_id=key_id, reason=reason
            )
    except AppError as exc:
        logger.info("config_history_refused", action=action, code=exc.code)
        if exc.code in {"rollback_widens", "import_widens"}:
            pending = {
                "action": action,
                "target": target,
                "active": exc.details.get("active"),
                "pair_target": exc.details.get("target"),
                "axes": exc.details.get("axes", []),
                "reason": reason or "",
            }
            return _page(request, confirm=pending, status_code=409)
        return _page(request, error=_message(request, exc), status_code=exc.status_code)
    revision = result["revision"]
    number = revision.get("revision") if isinstance(revision, dict) else None
    t = _t(request)
    text = t("history.applied").format(revision=number)
    kept_fields = result.get("installation_kept")
    for kept in kept_fields if isinstance(kept_fields, list) else []:
        text += " " + t("history.state_path_kept").format(kept=kept["kept"], named=kept["named"])
    return _page(request, message=text)


@router.post("/{revision}/rollback", response_class=HTMLResponse)
async def rollback_submit(request: Request, revision: int) -> Response:
    return await _change(request, "rollback", revision)


@router.post("/import", response_class=HTMLResponse)
async def import_submit(request: Request) -> Response:
    return await _change(request, "import")
