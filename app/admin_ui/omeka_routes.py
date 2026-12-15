"""Routes of the simple Omeka S assistant (lot L4-d).

Thin: each route checks the session (and the CSRF token of a POST), calls
:mod:`app.admin_ui.omeka_wizard` off the event loop, and renders. A refusal
is an :class:`~app.errors.AppError` turned into a plain-language message
in the operator's language; an unexpected failure is logged without the
values it carries and shown as a generic message. Nothing is logged that
could hold what a record says.

* ``GET  /admin/ui/setup/omeka``: the address;
* ``POST /admin/ui/setup/omeka/detect``: detection, then the next step;
* ``POST /admin/ui/setup/omeka/connect``: set-up, then information to show;
* ``GET|POST /admin/ui/setup/omeka/{id}/fields``: proposal and choice;
* ``GET|POST /admin/ui/setup/omeka/{id}/copy``: the copy (refreshing page);
* ``GET|POST /admin/ui/setup/omeka/{id}/publish``: access and publication.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui import omeka_wizard as wizard
from app.admin_ui.routes import _enforce_csrf, _form, _log_failure, _render, _require_login
from app.dependencies import container
from app.errors import AppError
from app.i18n import EN, resolve_lang, translator
from app.logging import get_logger
from app.network.links import public_origin
from app.user_errors import error_text

logger = get_logger("silene.admin_ui.omeka")

router = APIRouter(prefix="/admin/ui/setup/omeka", tags=["admin-ui"])

PREFIX = "/admin/ui/setup/omeka"
T = TypeVar("T")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _t(request: Request) -> Callable[[str], str]:
    return translator(resolve_lang(request))


def _label(t: Callable[[str], str]) -> Callable[[str], str]:
    """The operator's name of a public field (the field itself if none)."""

    def label(name: str) -> str:
        key = f"omeka.field.{name}"
        return t(key) if key in EN else name

    return label


def _product_label(product: str) -> str:
    from app.connectors.registry import load_registry

    entry = load_registry().get(product)
    return entry.label if entry is not None else product


def _tested_lines(product: str) -> str:
    """The version lines the registry qualified ``product`` on (``4.1, 4.2``)."""
    from app.connectors.registry import load_registry

    entry = load_registry().get(product)
    lines = sorted({v.line for v in entry.qualification.tested_versions}) if entry else []
    return ", ".join(lines) or "?"


def plain_message(request: Request, exc: AppError) -> str:
    """An :class:`AppError` in plain words, in the operator's language."""
    t = _t(request)
    if exc.code == "publication_in_service" and exc.details.get("status") == "suspended":
        return t("omeka.error.publication_suspended")
    if exc.code == "not_omeka_s":
        found, product = exc.details.get("found"), exc.details.get("product")
        if found == "unsupported" and product == wizard.PRODUCT:
            version = str(exc.details.get("version") or "?")
            return (
                t("omeka.error.not_omeka_s.unsupported")
                .replace("{version}", version)
                .replace("{tested}", _tested_lines(product))
            )
        if isinstance(product, str) and product != wizard.PRODUCT:
            return t("omeka.error.not_omeka_s.other").replace("{product}", _product_label(product))
        if found == "auth_required":
            return t("omeka.error.not_omeka_s.auth_required")
    field = exc.details.get("field")
    for key in (f"omeka.error.{exc.code}.{field}", f"omeka.error.{exc.code}"):
        if key in EN:
            return t(key)
    # Never the English message in this simple-mode assistant (I-35).
    return error_text(exc.code, t, exc.details)


def _status(exc: AppError) -> int:
    return 502 if exc.status_code == 500 else exc.status_code


async def _attempt(event: str, fn: Callable[..., T], *args: Any) -> T | AppError:
    """``fn(*args)`` off the event loop; a refusal or failure as an AppError."""
    try:
        return await run_in_threadpool(fn, *args)
    except AppError as exc:
        logger.info(f"{event}_refused", code=exc.code)
        return exc
    except Exception as exc:  # never a stack trace on a page
        _log_failure(f"{event}_failed", exc)
        return AppError(
            "internal_error", "Unexpected error while setting up the site", status_code=500
        )


def _page(
    request: Request,
    template: str,
    step: str,
    *,
    error: AppError | None = None,
    status_code: int = 200,
    **context: Any,
) -> HTMLResponse:
    t = _t(request)
    return _render(
        f"setup/omeka/{template}",
        request,
        status_code=_status(error) if error is not None else status_code,
        step=step,
        prefix=PREFIX,
        label=_label(t),
        error=plain_message(request, error) if error is not None else None,
        **context,
    )


async def _checked(request: Request) -> Response | None:
    """The login redirect or CSRF refusal of a POST; ``None`` when both pass."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _enforce_csrf(request)


# ---------------------------------------------------------------------------
# Step 1: address and detection
# ---------------------------------------------------------------------------


def _address_page(
    request: Request,
    *,
    address: str = "",
    detected: wizard.Detected | None = None,
    error: AppError | None = None,
) -> HTMLResponse:
    live = container.config_manager.config
    refusal = suspended = None
    if wizard.engine_publication(live):
        refusal = plain_message(
            request,
            AppError("publication_in_service", "in service", status_code=409),
        )
    elif live.publication.status == "suspended":
        suspended = plain_message(
            request,
            AppError("publication_in_service", "", {"status": "suspended"}, status_code=409),
        )
    return _page(
        request,
        "address.html",
        "address",
        error=error,
        refusal=refusal,
        suspended=suspended,
        address=address,
        detected=detected,
        resume=wizard.resumable(live),
    )


@router.get("", response_class=HTMLResponse)
def address_page(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return _address_page(request)


@router.post("/detect", response_class=HTMLResponse)
async def detect(request: Request) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    address = (await _form(request)).get("address", "").strip()
    found = await _attempt("omeka_detect", wizard.detect_omeka, address)
    if isinstance(found, AppError):
        # An invalid address may hold a password: it is not shown back.
        shown = "" if found.code == "invalid_parameter" else address
        return _address_page(request, address=shown, error=found)
    logger.info("omeka_detected", detection_class=found.detection_class)
    return _address_page(request, address=found.url, detected=found)


def _connect(address: str) -> Any:
    return wizard.connect(wizard.detect_omeka(address))


@router.post("/connect", response_class=HTMLResponse)
async def connect(request: Request) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    address = (await _form(request)).get("address", "").strip()
    src = await _attempt("omeka_connect", _connect, address)
    if isinstance(src, AppError):
        shown = "" if src.code == "invalid_parameter" else address
        return _address_page(request, address=shown, error=src)
    logger.info("omeka_connected", source_id=src.id)
    return RedirectResponse(f"{PREFIX}/{src.id}/fields", status_code=303)


# ---------------------------------------------------------------------------
# Step 2: information to show
# ---------------------------------------------------------------------------


def _preview(source_id: int) -> tuple[Any, wizard.Preview]:
    src = wizard.wizard_source(source_id)
    return src, wizard.preview(src)


async def _fields_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("omeka_preview", _preview, source_id)
    if isinstance(found, AppError):
        return _page(
            request, "fields.html", "fields", error=error or found, source_id=source_id, src=None
        )
    src, preview = found
    return _page(
        request,
        "fields.html",
        "fields",
        error=error,
        status_code=400 if error is not None else 200,
        source_id=source_id,
        src=src,
        preview=preview,
    )


@router.get("/{source_id}/fields", response_class=HTMLResponse)
async def fields_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _fields_page(request, source_id)


def _choose(source_id: int, shown: list[str]) -> list[str] | wizard.ChoiceRefused:
    try:
        return wizard.choose(wizard.wizard_source(source_id), shown)
    except wizard.ChoiceRefused as refused:
        return refused


@router.post("/{source_id}/fields", response_class=HTMLResponse)
async def fields_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    # Checkboxes: every value of ``show`` counts.
    raw = (await request.body()).decode("utf-8", errors="replace")
    shown = [v.strip() for v in parse_qs(raw).get("show", []) if v.strip()]
    result = await _attempt("omeka_choose", _choose, source_id, shown)
    if isinstance(result, wizard.ChoiceRefused):
        # The proposal just read, shown again: the site is not read again.
        logger.info("omeka_choose_refused", code=result.error.code)
        return _page(
            request,
            "fields.html",
            "fields",
            error=result.error,
            source_id=source_id,
            preview=result.preview,
        )
    if isinstance(result, AppError):
        if result.code == "invalid_parameter":
            # Refused before the site was read: the proposal is read once.
            return await _fields_page(request, source_id, error=result)
        # The site could not be read (or the source is unusable): no second
        # try on this request, a link back to the step instead.
        return _page(
            request, "fields.html", "fields", error=result, source_id=source_id, retry=True
        )
    logger.info("omeka_fields_chosen", source_id=source_id, fields=len(shown))
    return RedirectResponse(f"{PREFIX}/{source_id}/copy", status_code=303)


# ---------------------------------------------------------------------------
# Step 3: the copy
# ---------------------------------------------------------------------------


def _copy_state(source_id: int) -> tuple[Any, wizard.CopyState]:
    src = wizard.wizard_source(source_id)
    return src, wizard.follow_copy(src)


async def _copy_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("omeka_copy_state", _copy_state, source_id)
    if isinstance(found, AppError):
        return _page(request, "copy.html", "copy", error=found, source_id=source_id, state=None)
    _src, state = found
    failure = None
    if state.phase == "failed":
        failure = plain_message(
            request, AppError(state.error_code or "cancelled", "", status_code=409)
        )
    elif state.phase == "unactivated" and state.error_code:
        failure = plain_message(request, AppError(state.error_code, "", status_code=409))
    return _page(
        request,
        "copy.html",
        "copy",
        error=error,
        source_id=source_id,
        state=state,
        failure=failure,
    )


@router.get("/{source_id}/copy", response_class=HTMLResponse)
async def copy_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _copy_page(request, source_id)


def _copy_again(source_id: int) -> None:
    wizard.copy_again(wizard.wizard_source(source_id))


@router.post("/{source_id}/copy", response_class=HTMLResponse)
async def copy_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    result = await _attempt("omeka_copy", _copy_again, source_id)
    if isinstance(result, AppError):
        return await _copy_page(request, source_id, error=result)
    logger.info("omeka_copy_queued", source_id=source_id)
    return RedirectResponse(f"{PREFIX}/{source_id}/copy", status_code=303)


# ---------------------------------------------------------------------------
# Step 4: publication
# ---------------------------------------------------------------------------


def _summary(source_id: int) -> dict[str, Any]:
    src = wizard.wizard_source(source_id)
    live = container.config_manager.config
    wizard.refuse_suspended(live)
    ready = wizard.store_matches(src)
    return {
        "src": src,
        "ready": ready,
        "count": wizard.published_count(src) if ready else 0,
        "shown": [n for n in live.publication.uses("display") if n not in wizard.STRUCTURAL],
        "access": live.publication.status if wizard.serving(live) else "private",
        "choices": wizard.ACCESS_CHOICES,
    }


async def _publish_page(
    request: Request,
    source_id: int,
    *,
    error: AppError | None = None,
    found: dict[str, Any] | AppError | None = None,
) -> HTMLResponse:
    if found is None:
        found = await _attempt("omeka_publish_summary", _summary, source_id)
    if isinstance(found, AppError):
        return _page(
            request,
            "publish.html",
            "publish",
            error=found,
            source_id=source_id,
            dashboard=found.code == "publication_in_service",
        )
    return _page(request, "publish.html", "publish", error=error, source_id=source_id, **found)


@router.get("/{source_id}/publish", response_class=HTMLResponse)
async def publish_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    found = await _attempt("omeka_publish_summary", _summary, source_id)
    if not isinstance(found, AppError) and not found["ready"]:
        # Nothing to publish before the copy matches the choice.
        return RedirectResponse(f"{PREFIX}/{source_id}/copy", status_code=303)
    return await _publish_page(request, source_id, found=found)


def _publish(source_id: int, access: str) -> tuple[str, str | None]:
    src = wizard.wizard_source(source_id)
    config = wizard.publish(src, access)
    return config.publication.status, wizard.first_public_id(src)


@router.post("/{source_id}/publish", response_class=HTMLResponse)
async def publish_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    access = (await _form(request)).get("access", "").strip()
    result = await _attempt("omeka_publish", _publish, source_id, access)
    if isinstance(result, AppError):
        return await _publish_page(request, source_id, error=result)
    status, public_id = result
    logger.warning("omeka_published", source_id=source_id, status=status)
    # The declared public address, never the Host of this request (§4.2).
    base = public_origin(request, container.config.network)
    return _page(
        request,
        "published.html",
        "publish",
        status=status,
        record_url=f"{base}/v1/records/{public_id}" if public_id else None,
        search_url=f"{base}/v1/search?q=",
    )
