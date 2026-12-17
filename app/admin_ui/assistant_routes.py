"""Routes of the simple assistant: the seven screens (spec V1 §5.2; decisions I-36, I-37).

Thin: each route checks the session (and the CSRF token of a POST), calls
:mod:`app.admin_ui.assistant` off the event loop, and renders. A refusal
is an :class:`~app.errors.AppError` said in the operator's language (the
``errors.<code>`` catalogue, I-35); an unexpected failure is logged
without the values it carries and said with a generic text. Nothing is
logged that could hold what a record says.

* ``GET  /admin/ui/setup`` (in :mod:`app.admin_ui.routes`): screen 0;
* ``POST /admin/ui/setup/welcome``: where Silene runs, once the system check passes;
* ``GET  /admin/ui/setup/connect``: screen 1, an address or a file;
* ``POST /admin/ui/setup/connect/detect|source|file|withdraw``;
* ``GET  /admin/ui/setup/support-sheet`` (and ``.txt``): INS-13;
* ``GET|POST /admin/ui/setup/sources/{id}/collections``: screen 2;
* ``GET|POST /admin/ui/setup/sources/{id}/records`` and ``/copy``: screen 3;
* ``GET|POST /admin/ui/setup/sources/{id}/publication``: screen 4;
* ``GET|POST /admin/ui/setup/sources/{id}/verification`` (``/accept``): screen 5;
* ``GET|POST /admin/ui/setup/sources/{id}/service``: screen 6.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui.assistant import (
    collections as listing,
    copy as copying,
    detect,
    flow,
    golive,
    publication as access,
    records,
    sheet,
    source,
    state as states,
    upload,
    verification as checks,
)
from app.admin_ui.auth import get_ui_key_id, verify_csrf
from app.admin_ui.routes import _enforce_csrf, _form, _log_failure, _render, _require_login
from app.dependencies import container
from app.errors import AppError
from app.i18n import EN, resolve_lang, translator
from app.logging import get_logger
from app.network.egress import AddressScope, scope_of
from app.network.links import public_origin
from app.user_errors import error_text

logger = get_logger("silene.admin_ui.assistant")

router = APIRouter(prefix="/admin/ui/setup", tags=["admin-ui"])

PREFIX = flow.PREFIX
T = TypeVar("T")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _t(request: Request) -> Callable[[str], str]:
    return translator(resolve_lang(request))


def field_label(t: Callable[[str], str]) -> Callable[[str], str]:
    """The operator's name of a public field (the field itself if none)."""

    def label(name: str) -> str:
        key = f"assistant.field.{name}"
        return t(key) if key in EN else name

    return label


def plain_message(request: Request, exc: AppError) -> str:
    """An :class:`AppError` in plain words, in the operator's language (I-35)."""
    t = _t(request)
    if exc.code == "publication_in_service" and exc.details.get("status") == "suspended":
        return t("assistant.error.suspended")
    if exc.code == "publication_in_service" and exc.details.get("screen") == "records":
        return t("assistant.error.records_in_service")
    if exc.code == "verification_required":
        return t(f"assistant.service.reason.{exc.details.get('reason') or 'not_verified'}")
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
        return AppError("internal_error", "Unexpected error in the assistant", status_code=500)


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
        f"setup/assistant/{template}",
        request,
        status_code=_status(error) if error is not None else status_code,
        step=step,
        screens=flow.SCREENS,
        prefix=PREFIX,
        label=field_label(t),
        error=plain_message(request, error) if error is not None else None,
        **context,
    )


async def _checked(request: Request) -> Response | None:
    """The login redirect or CSRF refusal of a POST; ``None`` when both pass."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _enforce_csrf(request)


def _port(request: Request) -> int | None:
    server = request.scope.get("server")
    return int(server[1]) if server and server[1] is not None else None


def _bound(source_id: int) -> tuple[Any, states.AssistantState]:
    """The assistant's source and its state (a state of another source is reset)."""
    src = source.assistant_source(source_id)
    state = states.load()
    if state.source_id != src.id:
        states.forget_source(state)
        state.source_id = src.id
        states.save(state)
    return src, state


def _back(source_id: int, screen: str) -> str:
    return flow.source_path(source_id, screen)


# ---------------------------------------------------------------------------
# Screen 0: where Silene runs (the page itself is GET /admin/ui/setup)
# ---------------------------------------------------------------------------


def welcome_context(request: Request) -> dict[str, Any]:
    """What the welcome page adds to the setup home page."""
    state = states.load()
    return {
        "welcome": flow.welcome(_port(request), state),
        "deployments": states.DEPLOYMENTS,
        "step": "welcome",
        "screens": flow.SCREENS,
        "prefix": PREFIX,
    }


def _choose_deployment(value: str, port: int | None) -> None:
    state = states.load()
    flow.choose_deployment(state, value, port)
    states.save(state)


@router.post("/welcome", response_class=HTMLResponse)
async def welcome_submit(request: Request) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    from app.admin_ui.routes import _render_setup_landing

    value = (await _form(request)).get("deployment", "").strip()
    result = await _attempt("assistant_welcome", _choose_deployment, value, _port(request))
    if isinstance(result, AppError):
        return _render_setup_landing(
            request, error=plain_message(request, result), status_code=_status(result)
        )
    logger.info("assistant_deployment_chosen", deployment=value)
    return RedirectResponse(f"{PREFIX}/connect", status_code=303)


# ---------------------------------------------------------------------------
# Screen 1: the source
# ---------------------------------------------------------------------------


def _connect_context() -> dict[str, Any]:
    live = container.config_manager.config
    state = states.load()
    src = source.resumable(live)
    resume_path = None
    if src is not None:
        try:
            resume_path = flow.source_path(src.id, flow.next_screen(src, state))
        except AppError:
            resume_path = flow.source_path(src.id, "collections")
    return {
        "engine": source.engine_publication(live),
        "suspended": live.publication.status == "suspended",
        "unpublished": live.publication.status == "unpublished",
        "resume": src,
        "resume_path": resume_path,
        "file_formats": tuple(source.FILE_KINDS),
    }


async def _connect_page(
    request: Request,
    *,
    address: str = "",
    found: states.Found | None = None,
    error: AppError | None = None,
    confirm_internal: bool = False,
) -> HTMLResponse:
    context = await _attempt("assistant_connect_state", _connect_context)
    if isinstance(context, AppError):
        return _page(request, "connect.html", "connect", error=context, address=address)
    return _page(
        request,
        "connect.html",
        "connect",
        error=error,
        address=address,
        found=found,
        confirm_internal=confirm_internal,
        **context,
    )


@router.get("/connect", response_class=HTMLResponse)
async def connect_page(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _connect_page(request)


def _detect(address: str, address_scope: AddressScope) -> states.Found | None:
    """What answers at ``address``; ``None``: the operator is asked first (I-60)."""
    if detect.needs_confirmation(address, address_scope):
        return None
    found = detect.find_source(address, address_scope=address_scope)
    if found.route == "koha":
        found.flavour = detect.propose_flavour(found.address, address_scope=address_scope)
    state = states.load()
    state.found = found
    states.save(state)
    return found


@router.post("/connect/detect", response_class=HTMLResponse)
async def connect_detect(request: Request) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    data = await _form(request)
    address = data.get("address", "").strip()
    scope = scope_of(data.get("address_scope"))
    found = await _attempt("assistant_detect", _detect, address, scope)
    if isinstance(found, AppError):
        # An invalid address may hold a password: it is not shown back.
        shown = "" if found.code == "invalid_parameter" else address
        return await _connect_page(request, address=shown, error=found)
    if found is None:
        # A qualified name leading to the internal network: asked once,
        # before any request leaves (decision I-60).
        logger.info("assistant_perimeter_question")
        return await _connect_page(request, address=address, confirm_internal=True)
    logger.info("assistant_detected", route=found.route, detection_class=found.detection_class)
    return await _connect_page(request, address=found.address, found=found)


def _connect(
    address: str,
    route: str,
    acknowledged: bool,
    key_id: str | None,
    flavour: str | None,
    address_scope: AddressScope,
) -> int:
    found = detect.find_source(address, address_scope=address_scope)
    detect.require_route(found, route)
    src = source.connect(found, acknowledged=acknowledged, key_id=key_id, flavour=flavour)
    state = states.load()
    if state.source_id != src.id:
        source.forget_file(state.file)
        states.forget_source(state)
    state.found = found
    state.source_id = src.id
    states.save(state)
    return int(src.id)


@router.post("/connect/source", response_class=HTMLResponse)
async def connect_source(request: Request) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    data = await _form(request)
    address = data.get("address", "").strip()
    route = data.get("route", "").strip()
    acknowledged = data.get("acknowledge") == "yes"
    flavour = data.get("flavour", "").strip() or None
    result = await _attempt(
        "assistant_connect",
        _connect,
        address,
        route,
        acknowledged,
        get_ui_key_id(request),
        flavour,
        scope_of(data.get("address_scope")),
    )
    if isinstance(result, AppError):
        kept = result.code == "acknowledgement_required" or (
            result.code == "invalid_parameter" and result.details.get("field") == "flavour"
        )
        shown = "" if result.code == "invalid_parameter" and not kept else address
        found = states.load().found if kept else None
        return await _connect_page(request, address=shown, found=found, error=result)
    logger.info("assistant_connected", source_id=result, route=route)
    return RedirectResponse(_back(result, "collections"), status_code=303)


def _connect_file(received: upload.Received, key_id: str | None) -> int:
    if received.file is None:
        raise AppError(
            "invalid_file", "Choose the file to publish", {"field": "file"}, status_code=400
        )
    staged = source.stage(received.file)
    received.file = staged
    src, kept = source.connect_file(
        staged,
        file_format=received.fields.get("format", "").strip(),
        name=received.filename,
        acknowledged=received.fields.get("acknowledge") == "yes",
        key_id=key_id,
    )
    state = states.load()
    previous = state.file
    if state.source_id != src.id:
        states.forget_source(state)
    if previous is not None and previous.path != kept.path:
        source.forget_file(previous)
    state.source_id = src.id
    state.file = kept
    state.found = None
    states.save(state)
    received.file = None  # kept for the copy now
    return int(src.id)


@router.post("/connect/file", response_class=HTMLResponse)
async def connect_file(request: Request) -> Response:
    """A file from the form (``multipart/form-data``), its CSRF token inside."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    from app.runtime_paths import staging_dir
    from app.sync.files import MAX_UPLOAD_BYTES

    received: upload.Received | None = None
    try:
        boundary = upload.boundary_of(request.headers.get("content-type"))
        directory = staging_dir()
        chunks = request.stream()
        # The token first: nothing of the file is written for a request
        # without a valid one (the form puts it before the file).
        prefix, fields = await upload.leading_fields(chunks, boundary)
        if not verify_csrf(request, fields.get("csrf_token")):
            return _render("error.html", request, status_code=403, error=_t(request)("errors.csrf"))
        body = await upload.write_body(chunks, directory, MAX_UPLOAD_BYTES, prefix=prefix)
        received = await run_in_threadpool(upload.split, body, boundary, directory)
    except AppError as exc:
        logger.info("assistant_file_refused", code=exc.code)
        return await _connect_page(request, error=exc)
    result = await _attempt("assistant_file", _connect_file, received, get_ui_key_id(request))
    received.discard()
    if isinstance(result, AppError):
        return await _connect_page(request, error=result)
    logger.info("assistant_file_connected", source_id=result)
    return RedirectResponse(_back(result, "collections"), status_code=303)


def _withdraw(source_id: int) -> None:
    src, state = _bound(source_id)
    source.withdraw(src)
    source.forget_file(state.file)
    states.forget_source(state)
    states.save(state)


@router.post("/connect/withdraw", response_class=HTMLResponse)
async def connect_withdraw(request: Request) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    raw = (await _form(request)).get("source_id", "")
    if not raw.isdigit():
        return await _connect_page(
            request,
            error=AppError("invalid_parameter", "Unknown source", {"field": "source_id"}, 400),
        )
    result = await _attempt("assistant_withdraw", _withdraw, int(raw))
    if isinstance(result, AppError):
        return await _connect_page(request, error=result)
    logger.warning("assistant_source_withdrawn", source_id=int(raw))
    return RedirectResponse(f"{PREFIX}/connect", status_code=303)


# ---------------------------------------------------------------------------
# The support sheet (INS-13)
# ---------------------------------------------------------------------------


def _sheet() -> sheet.Sheet | None:
    found = states.load().found
    if found is None or found.route in {"omeka", "oai", "koha"}:
        return None
    return sheet.build(found)


@router.get("/support-sheet", response_class=HTMLResponse)
async def support_sheet(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    found = await _attempt("assistant_sheet", _sheet)
    if found is None or isinstance(found, AppError):
        return RedirectResponse(f"{PREFIX}/connect", status_code=303)
    return _page(request, "sheet.html", "connect", sheet=found)


@router.get("/support-sheet.txt")
async def support_sheet_text(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    found = await _attempt("assistant_sheet", _sheet)
    if found is None or isinstance(found, AppError):
        return RedirectResponse(f"{PREFIX}/connect", status_code=303)
    lang = resolve_lang(request)
    return PlainTextResponse(
        sheet.text(found, translator(lang)),
        headers={
            "Content-Disposition": f'attachment; filename="silene-support-sheet-{lang}.txt"',
            "Cache-Control": "no-store",
        },
    )


# ---------------------------------------------------------------------------
# Screen 2: collections
# ---------------------------------------------------------------------------


def _collections(source_id: int, refresh: bool) -> dict[str, Any]:
    src, state = _bound(source_id)
    if refresh or not state.collections:
        state.collections = listing.list_collections(src, state)
        states.save(state)
    live = container.config_manager.config
    return {
        "src": src,
        "listed": state.collections,
        "chosen": listing.selected(live),
        "accepted_empty": state.accepted_empty,
        "stored": listing.stored_counts(src) or {},
        "serving": source.serving(live),
    }


async def _collections_page(
    request: Request, source_id: int, *, refresh: bool = False, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("assistant_collections", _collections, source_id, refresh)
    if isinstance(found, AppError):
        return _page(request, "collections.html", "collections", error=found, source_id=source_id)
    return _page(
        request,
        "collections.html",
        "collections",
        error=error,
        source_id=source_id,
        **found,
    )


@router.get("/sources/{source_id}/collections", response_class=HTMLResponse)
async def collections_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    refresh = request.query_params.get("refresh") == "1"
    return await _collections_page(request, source_id, refresh=refresh)


def _choose_collections(
    source_id: int,
    chosen: list[str],
    empty: list[str],
    labels: dict[str, str],
    key_id: str | None,
) -> None:
    src, state = _bound(source_id)
    live = container.config_manager.config
    source.refuse_suspended(live)
    listing.apply_selection(state, chosen, empty, labels, listing.stored_counts(src), key_id=key_id)
    state.accepted_empty = [c for c in empty if c in chosen]
    states.save(state)


@router.post("/sources/{source_id}/collections", response_class=HTMLResponse)
async def collections_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    raw = (await request.body()).decode("utf-8", errors="replace")
    form = parse_qs(raw)
    chosen = [v.strip() for v in form.get("collection", []) if v.strip()]
    empty = [v.strip() for v in form.get("accept_empty", []) if v.strip()]
    t = _t(request)
    labels = {
        listing.NONE_ID: t("assistant.collections.none"),
        listing.ALL_ID: t("assistant.collections.all"),
    }
    result = await _attempt(
        "assistant_collections_choose",
        _choose_collections,
        source_id,
        chosen,
        empty,
        labels,
        get_ui_key_id(request),
    )
    if isinstance(result, AppError):
        return await _collections_page(request, source_id, error=result)
    logger.info("assistant_collections_chosen", source_id=source_id, count=len(chosen))
    return RedirectResponse(_back(source_id, "records"), status_code=303)


# ---------------------------------------------------------------------------
# Screen 3: records, then the copy
# ---------------------------------------------------------------------------


def _preview(source_id: int) -> tuple[Any, records.Preview]:
    src, state = _bound(source_id)
    return src, records.preview(src, state)


async def _records_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("assistant_preview", _preview, source_id)
    if isinstance(found, AppError):
        return _page(
            request,
            "records.html",
            "records",
            error=error or found,
            source_id=source_id,
            preview=None,
            again=found.code == "upload_required",
        )
    src, preview = found
    return _page(
        request,
        "records.html",
        "records",
        error=error,
        status_code=400 if error is not None else 200,
        source_id=source_id,
        src=src,
        preview=preview,
    )


@router.get("/sources/{source_id}/records", response_class=HTMLResponse)
async def records_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _records_page(request, source_id)


def _choose(
    source_id: int, shown: list[str], key_id: str | None
) -> list[str] | records.ChoiceRefused:
    src, state = _bound(source_id)
    source.refuse_suspended(container.config_manager.config)
    try:
        warnings = records.choose(src, state, shown, key_id=key_id)
    except records.ChoiceRefused as refused:
        return refused
    copying.ensure_copy(src, state)
    return warnings


@router.post("/sources/{source_id}/records", response_class=HTMLResponse)
async def records_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    raw = (await request.body()).decode("utf-8", errors="replace")
    shown = [v.strip() for v in parse_qs(raw).get("show", []) if v.strip()]
    result = await _attempt("assistant_choose", _choose, source_id, shown, get_ui_key_id(request))
    if isinstance(result, records.ChoiceRefused):
        # The proposal just read, shown again: the source is not read again.
        logger.info("assistant_choose_refused", code=result.error.code)
        return _page(
            request,
            "records.html",
            "records",
            error=result.error,
            source_id=source_id,
            preview=result.preview,
        )
    if isinstance(result, AppError):
        if result.code == "invalid_parameter":
            return await _records_page(request, source_id, error=result)
        return _page(
            request,
            "records.html",
            "records",
            error=result,
            source_id=source_id,
            preview=None,
            retry=True,
            again=result.code == "upload_required",
        )
    logger.info("assistant_fields_chosen", source_id=source_id, fields=len(shown))
    return RedirectResponse(_back(source_id, "copy"), status_code=303)


def _copy_state(source_id: int) -> copying.CopyState:
    src, state = _bound(source_id)
    return copying.follow_copy(src, state)


async def _copy_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("assistant_copy_state", _copy_state, source_id)
    if isinstance(found, AppError):
        return _page(request, "copy.html", "records", error=found, source_id=source_id)
    failure = None
    if found.phase in {"failed", "unactivated"} and found.error_code:
        failure = plain_message(request, AppError(found.error_code, "", status_code=409))
    return _page(
        request,
        "copy.html",
        "records",
        error=error,
        source_id=source_id,
        copy=found,
        failure=failure,
    )


@router.get("/sources/{source_id}/copy", response_class=HTMLResponse)
async def copy_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _copy_page(request, source_id)


def _copy_again(source_id: int) -> None:
    src, state = _bound(source_id)
    copying.copy_again(src, state)


@router.post("/sources/{source_id}/copy", response_class=HTMLResponse)
async def copy_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    result = await _attempt("assistant_copy", _copy_again, source_id)
    if isinstance(result, AppError):
        return await _copy_page(request, source_id, error=result)
    logger.info("assistant_copy_queued", source_id=source_id)
    return RedirectResponse(_back(source_id, "copy"), status_code=303)


# ---------------------------------------------------------------------------
# Screen 4: who may use the API
# ---------------------------------------------------------------------------


def _publication(source_id: int) -> dict[str, Any]:
    src, state = _bound(source_id)
    live = container.config_manager.config
    source.refuse_suspended(live)
    ready = copying.store_matches(src)
    current = live.publication.status if source.serving(live) else None
    return {
        "src": src,
        "ready": ready,
        "count": copying.published_count(src) if ready else None,
        "collections": live.publication.published_collections(),
        "shown": records.shown_fields(live),
        "visibility_known": access.visibility_known(live),
        "access": state.access or current or "private",
        "choices": access.ACCESS_CHOICES,
    }


async def _publication_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("assistant_publication", _publication, source_id)
    if isinstance(found, AppError):
        return _page(request, "publication.html", "publication", error=found, source_id=source_id)
    return _page(
        request, "publication.html", "publication", error=error, source_id=source_id, **found
    )


@router.get("/sources/{source_id}/publication", response_class=HTMLResponse)
async def publication_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _publication_page(request, source_id)


def _choose_access(source_id: int, value: str) -> None:
    src, state = _bound(source_id)
    live = container.config_manager.config
    source.refuse_suspended(live)
    access.check_access(value)
    access.refuse_unknown_visibility(live)
    access.refuse_copy_pending(copying.store_matches(src))
    access.candidate(live, value)
    state.access = value
    states.save(state)


@router.post("/sources/{source_id}/publication", response_class=HTMLResponse)
async def publication_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    value = (await _form(request)).get("access", "").strip()
    result = await _attempt("assistant_access", _choose_access, source_id, value)
    if isinstance(result, AppError):
        return await _publication_page(request, source_id, error=result)
    logger.info("assistant_access_chosen", source_id=source_id, access=value)
    return RedirectResponse(_back(source_id, "verification"), status_code=303)


# ---------------------------------------------------------------------------
# Screen 5: verification
# ---------------------------------------------------------------------------


def _verification(source_id: int) -> dict[str, Any]:
    src, state = _bound(source_id)
    ready = checks.readiness(src, state)
    report = state.verification
    current = report is not None and report.get("fingerprint") == ready.fingerprint
    return {
        "src": src,
        "access": state.access,
        "report": report if current else None,
        "stale": report is not None and not current,
        "readiness": ready,
    }


async def _verification_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("assistant_verification", _verification, source_id)
    if isinstance(found, AppError):
        return _page(request, "verification.html", "verification", error=found, source_id=source_id)
    return _page(
        request, "verification.html", "verification", error=error, source_id=source_id, **found
    )


@router.get("/sources/{source_id}/verification", response_class=HTMLResponse)
async def verification_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _verification_page(request, source_id)


def _verify(source_id: int) -> bool:
    src, state = _bound(source_id)
    report = checks.verify(src, state)
    checks.save(state, report)
    states.save(state)
    return report.passed


@router.post("/sources/{source_id}/verification", response_class=HTMLResponse)
async def verification_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    result = await _attempt("assistant_verify", _verify, source_id)
    if isinstance(result, AppError):
        return await _verification_page(request, source_id, error=result)
    logger.info("assistant_verified", source_id=source_id, passed=result)
    return RedirectResponse(_back(source_id, "verification"), status_code=303)


def _accept(source_id: int) -> None:
    src, state = _bound(source_id)
    ready = checks.readiness(src, state)
    if ready.reason != "warnings" or ready.fingerprint is None:
        raise AppError(
            "verification_required",
            "Verify the configuration as it stands now before accepting its warnings",
            {"reason": ready.reason or "not_verified"},
            status_code=409,
        )
    state.warnings_accepted = ready.fingerprint
    states.save(state)


@router.post("/sources/{source_id}/verification/accept", response_class=HTMLResponse)
async def verification_accept(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    result = await _attempt("assistant_accept", _accept, source_id)
    if isinstance(result, AppError):
        return await _verification_page(request, source_id, error=result)
    logger.info("assistant_warnings_accepted", source_id=source_id)
    return RedirectResponse(_back(source_id, "service"), status_code=303)


# ---------------------------------------------------------------------------
# Screen 6: the go-live
# ---------------------------------------------------------------------------


def _service(source_id: int) -> dict[str, Any]:
    src, state = _bound(source_id)
    live = container.config_manager.config
    source.refuse_suspended(live)
    return {
        "src": src,
        "readiness": checks.readiness(src, state),
        "access": state.access,
        "status": live.publication.status,
        "deployment": state.deployment,
        "count": copying.published_count(src),
        "collections": live.publication.published_collections(),
        "shown": records.shown_fields(live),
    }


async def _service_page(
    request: Request, source_id: int, *, error: AppError | None = None
) -> HTMLResponse:
    found = await _attempt("assistant_service", _service, source_id)
    if isinstance(found, AppError):
        return _page(request, "service.html", "service", error=found, source_id=source_id)
    return _page(request, "service.html", "service", error=error, source_id=source_id, **found)


@router.get("/sources/{source_id}/service", response_class=HTMLResponse)
async def service_page(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return await _service_page(request, source_id)


def _go_live(source_id: int, key_id: str | None) -> tuple[golive.Outcome, str | None]:
    src, state = _bound(source_id)
    return golive.go_live(src, state, key_id=key_id), state.deployment


@router.post("/sources/{source_id}/service", response_class=HTMLResponse)
async def service_submit(request: Request, source_id: int) -> Response:
    refused = await _checked(request)
    if refused is not None:
        return refused
    result = await _attempt("assistant_go_live", _go_live, source_id, get_ui_key_id(request))
    if isinstance(result, AppError):
        return await _service_page(request, source_id, error=result)
    outcome, deployment = result
    logger.warning(
        "assistant_published", source_id=source_id, status=outcome.status, changed=outcome.changed
    )
    # The declared public address, never the Host of this request (§4.2).
    base = public_origin(request, container.config.network)
    return _page(
        request,
        "published.html",
        "service",
        source_id=source_id,
        outcome=outcome,
        deployment=deployment,
        record_url=f"{base}/v1/records/{outcome.record_id}" if outcome.record_id else None,
        search_url=f"{base}/v1/search?q=",
    )
