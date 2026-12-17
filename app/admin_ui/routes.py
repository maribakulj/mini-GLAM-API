"""Admin web UI routes.

All HTML rendering goes through Jinja2 templates with autoescape enabled
(``select_autoescape(["html"])``). This prevents XSS injection when new
fields are added to the templates, because any untrusted value is escaped
by default. Do not build HTML via f-strings in this module.
"""

from __future__ import annotations

import contextlib
import os
import traceback
from functools import partial
from pathlib import Path
from typing import Any, Literal, TypedDict
from urllib.parse import parse_qs

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.admin_ui.auth import (
    CSRF_FORM_FIELD,
    CSRF_HEADER,
    SESSION_COOKIE,
    clear_ui_session,
    create_ui_session_for_api_key,
    create_ui_session_for_key_id,
    get_csrf_for_request,
    get_ui_key_id,
    verify_csrf,
)
from app.admin_ui.modes import EXPERT_NAV, SIMPLE_NAV, is_expert, nav_current
from app.admin_ui.setup_service import (
    ENGINE_TYPES,
    FIELD_USES,
    PUBLICATION_MODES,
    VISIBILITY_STRATEGIES,
    WIZARD_STEPS,
    SetupDraft,
    SetupDraftService,
    build_candidate_adapter,
    build_probe_adapter,
    check_source_name,
    default_field_matrix,
    discover_backend_candidates,
    draft_address_scope,
    draft_to_config,
    engine_form_problem,
    extract_index_choices,
    propose_mapping,
    run_probe_search,
)
from app.auth.key_service import ApiKeyService
from app.auth.session_cookie import session_cookie_secure
from app.config.credential_binding import backend_origin, bind_backend_credentials
from app.config.models import AppConfig, check_backend_url
from app.config.revisions import RevisionNote
from app.connectors.detection import SOLR_SYSTEM_INFO_PATH, root_evidence
from app.dependencies import container
from app.errors import AppError
from app.i18n import Translator
from app.l10n import format_date, format_number, format_size
from app.logging import get_logger
from app.network.egress import (
    host_of,
    perimeter_error,
    preflight,
    require_declared,
    scope_of,
)
from app.publication import service as publication_service
from app.publication.models import VisibilityConfig
from app.user_errors import UiError, error_text, safe_error_text, ui_error

logger = get_logger("silene.admin_ui")


def _probe_root_or_indices(adapter: Any) -> dict[str, Any]:
    """The root document, or what the indices prove when it needs ``monitor``.

    The recommended least-privilege account gets 403 on ``GET /``
    (decision I-2): the wizard then reads the indices' creation versions
    with the same privilege publication will use, instead of failing.
    """
    from app.connectors.engine_version import engine_evidence
    from app.connectors.errors import ConnectorError

    system_info = getattr(adapter, "system_info", None)
    if callable(system_info):
        # Solr: its system information, read once, judged by the registry
        # detector, then checked by the adapter (lot L2-S-b).
        body = system_info()
        solr: dict[str, Any] = adapter.describe(body)
        solr["detection_evidence"] = root_evidence(body, path=SOLR_SYSTEM_INFO_PATH)
        return solr
    try:
        probe: dict[str, Any] = adapter.detect()
        return probe
    except ConnectorError as exc:
        read = getattr(adapter, "index_creation", None)
        if exc.kind != "access_denied" or exc.details.get("status_code") != 403:
            raise
        if not callable(read):
            raise
        created, header = read()
        found = engine_evidence(list(created), bool(header))
        return {
            "evidence": [
                {
                    "path": "/{index}/_settings",
                    "status": 200,
                    "signature": "index_version_created",
                    "product": found.product,
                    "class": "probable",
                    "version_floor": found.floor,
                }
            ]
        }


def _log_failure(event: str, exc: BaseException, **fields: Any) -> None:
    """Log an unexpected failure without the values it carries.

    A traceback repeats ``str(exc)`` for the whole cause chain, and a
    pydantic ``ValidationError`` puts every rejected input there, a backend
    password included (review, finding 11). Only the type, a value-free
    description and the raising frame are logged.
    """
    frames = traceback.extract_tb(exc.__traceback__)
    ours = [f for f in frames if f"{os.sep}app{os.sep}" in f.filename] or frames
    where = f"{ours[-1].filename}:{ours[-1].lineno}" if ours else None
    logger.error(
        event, error_type=type(exc).__name__, error=safe_error_text(exc), where=where, **fields
    )


router = APIRouter(prefix="/admin", tags=["admin-ui"])

_TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
# Belt-and-suspenders: Jinja2Templates enables autoescape for .html/.htm by
# default, but we assert it explicitly so a future contributor cannot disable
# it accidentally.
templates.env.autoescape = True


def _key_service() -> ApiKeyService:
    # Resolve per request so Container.reload() hot-swaps take effect.
    return ApiKeyService(
        container.api_keys,
        container.store,
        on_access_change=container.bump_publication_epoch,
    )


def _setup_service() -> SetupDraftService:
    return SetupDraftService(container.store)


def _require_login_key_id(request: Request) -> str | RedirectResponse:
    """Return the signed-in ``key_id`` or a login redirect.

    Split from ``_require_login`` because the wizard needs the key_id
    itself (drafts are per-admin) whereas the rest of the UI only
    cares whether somebody is signed in.

    The return type is a sum, not a tuple-with-sentinel: callers
    discriminate with ``isinstance(result, RedirectResponse)`` and mypy
    narrows the remaining branch to ``str`` automatically. This keeps
    the type system honest — there is no "empty key_id" sentinel an
    incautious caller can dereference.
    """
    key_id = get_ui_key_id(request)
    if key_id is None:
        return RedirectResponse("/admin/login", status_code=303)
    return key_id


async def _form(request: Request) -> dict[str, str]:
    # _enforce_csrf stashes the parsed body when it runs; reuse it so the
    # downstream POST handler never tries to read the stream a second time.
    cached = getattr(request.state, "parsed_form", None)
    if cached is not None:
        return cached
    raw = (await request.body()).decode("utf-8", errors="replace")
    parsed = parse_qs(raw, keep_blank_values=True)
    return {k: (v[0] if v else "") for k, v in parsed.items()}


def _render(
    template: str,
    request: Request,
    *,
    status_code: int = 200,
    **context: Any,
) -> HTMLResponse:
    from app.i18n import resolve_lang, translator

    context.setdefault("current_key_id", get_ui_key_id(request))
    # Make the CSRF token available to every template so any form can include
    # it without each route explicitly passing it through the context.
    context.setdefault("csrf_token", get_csrf_for_request(request))
    # The locale, its translator and its formats (lot L6-e): every text,
    # date and number of a page follows the operator's language.
    lang = context.setdefault("lang", resolve_lang(request))
    context.setdefault("t", translator(lang))
    context.setdefault("fmt_date", partial(format_date, lang=lang, unknown="—"))
    context.setdefault("fmt_number", partial(format_number, lang=lang))
    context.setdefault("fmt_size", partial(format_size, lang=lang))
    # The simple and the expert mode (spec V1 §5.1): the navigation shows
    # them apart, and an expert page says it is one.
    context.setdefault("expert", is_expert(request.url.path))
    context.setdefault("simple_nav", SIMPLE_NAV)
    context.setdefault("expert_nav", EXPERT_NAV)
    context.setdefault("nav_current", nav_current)
    return templates.TemplateResponse(request, template, context, status_code=status_code)


def _t(request: Request) -> Translator:
    from app.i18n import resolve_lang, translator

    return translator(resolve_lang(request))


def _error(request: Request, exc: AppError) -> UiError:
    """``exc`` as the page shows it: the catalogue's text, its English in expert mode (I-35).

    The English detail carries the issues of an apply-path refusal.
    """
    expert = is_expert(request.url.path)
    shown = ui_error(exc, _t(request), expert=expert)
    return UiError(shown.text, shown.code, _error_text(exc)) if expert else shown


def _reason(request: Request, key: str, exc: AppError) -> UiError:
    """``key`` with the catalogue's text of ``exc`` as its ``{reason}``."""
    shown = _error(request, exc)
    return UiError(_t(request)(key).format(reason=shown.text), shown.code, shown.detail)


def _text_error(request: Request, key: str, detail: str | None = None, **fields: object) -> UiError:
    """A refusal of the console itself (no AppError): ``key``, ``detail`` in expert mode."""
    text = _t(request)(key).format(**fields) if fields else _t(request)(key)
    shown = detail if detail and is_expert(request.url.path) else None
    return UiError(text, None, shown)


async def _enforce_csrf(request: Request) -> HTMLResponse | None:
    """Validate the CSRF token attached to a POST.

    Prefers the form field; falls back to an ``X-CSRF-Token`` header for
    fetch/XHR callers. Returns a 403 page on mismatch, ``None`` if the token
    is accepted.
    """
    raw = (await request.body()).decode("utf-8", errors="replace")
    parsed = parse_qs(raw, keep_blank_values=True)
    form_token = parsed.get(CSRF_FORM_FIELD, [""])[0]
    header_token = request.headers.get(CSRF_HEADER)
    submitted = form_token or header_token
    if not verify_csrf(request, submitted):
        return _render(
            "error.html",
            request,
            status_code=403,
            error=_t(request)("errors.csrf"),
        )
    # Stash the already-parsed body so downstream handlers can reuse it
    # instead of consuming the request stream twice.
    request.state.parsed_form = {k: (v[0] if v else "") for k, v in parsed.items()}
    return None


def _session_cookie_attributes(request: Request) -> tuple[bool, Literal["lax", "strict", "none"]]:
    """``Secure`` and ``SameSite`` of the session cookie (SEC-14, decision I-28)."""
    config = container.config_manager.config
    samesite = config.auth.admin_cookie_samesite
    if samesite not in {"strict", "lax", "none"}:
        samesite = "strict"
    return session_cookie_secure(request, config), samesite


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    secure, samesite = _session_cookie_attributes(request)
    response.set_cookie(SESSION_COOKIE, token, httponly=True, secure=secure, samesite=samesite)


def _clear_session_cookie(response: Response, request: Request) -> None:
    """Expire the session cookie with the attributes it was set with."""
    secure, samesite = _session_cookie_attributes(request)
    response.delete_cookie(SESSION_COOKIE, httponly=True, secure=secure, samesite=samesite)


@router.get("/login", response_class=HTMLResponse)
def login_page(request: Request) -> HTMLResponse:
    """Render the admin sign-in form."""
    return _render("login.html", request)


@router.get("/setup-otp/{token}")
def setup_otp_exchange(token: str, request: Request) -> Response:
    """Exchange a first-run OTP for an admin UI session.

    Minted by ``silene start``. The token is single-use, short-lived
    and hashed at rest; on success the caller is redirected to the
    setup wizard landing page with a session cookie set. On failure
    we render the login page so the operator can fall back to typing
    the bootstrap key.
    """
    key_id = container.store.consume_setup_otp(token)
    if key_id is None:
        return _render(
            "login.html",
            request,
            error=_t(request)("errors.login.link_expired"),
            status_code=401,
        )
    session = create_ui_session_for_key_id(key_id)
    response = RedirectResponse("/admin/ui/setup", status_code=303)
    _set_session_cookie(response, request, session)
    return response


@router.post("/login", response_class=HTMLResponse)
async def login_submit(request: Request) -> Response:
    """Validate admin credentials and issue a session cookie.

    Rate-limited by client IP before credential verification to blunt
    credential-stuffing attacks.
    """
    client_ip = request.client.host if request.client else "anonymous"
    if not container.login_rate_limiter.allow(f"admin_login:{client_ip}"):
        limited = _render(
            "login.html",
            request,
            error=_t(request)("errors.login.too_many"),
            status_code=429,
        )
        window = container.config_manager.config.rate_limit.admin_login_window_seconds
        limited.headers["Retry-After"] = str(max(1, int(window)))
        return limited

    data = await _form(request)
    try:
        token = create_ui_session_for_api_key(data.get("api_key", ""))
    except AppError:
        return _render(
            "login.html",
            request,
            error=_t(request)("errors.login.invalid"),
            status_code=401,
        )

    response = RedirectResponse("/admin/ui", status_code=303)
    _set_session_cookie(response, request, token)
    return response


@router.post("/logout")
async def logout(request: Request) -> Response:
    """Invalidate the current session and redirect to the login page."""
    # CSRF-protected: a malicious cross-origin POST should not sign the user
    # out. Logged-out users hit the redirect anyway thanks to the fallback.
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    clear_ui_session(request)
    response = RedirectResponse("/admin/login", status_code=303)
    _clear_session_cookie(response, request)
    return response


@router.post("/logout-everywhere")
async def logout_everywhere(request: Request) -> Response:
    """Invalidate every active UI session for the currently signed-in key_id.

    Useful when the operator suspects a session leak on another device.
    """
    key_id = get_ui_key_id(request)
    if key_id is None:
        return RedirectResponse("/admin/login", status_code=303)
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    container.store.invalidate_sessions_for_key_id(key_id)
    response = RedirectResponse("/admin/login", status_code=303)
    _clear_session_cookie(response, request)
    return response


def _require_login(request: Request) -> RedirectResponse | None:
    if not get_ui_key_id(request):
        return RedirectResponse("/admin/login", status_code=303)
    return None


@router.post("/ui/maintenance/release-check", response_class=HTMLResponse)
async def release_check_toggle(request: Request) -> Response:
    """Turn the outbound version check on or off (decision D-8)."""
    from app.admin_api import releases

    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    form = await _form(request)
    enabled = form.get("enabled", "").lower() == "true"
    live = container.config_manager.config
    candidate = live.model_copy(deep=True)
    candidate.maintenance.release_check = enabled
    try:
        publication_service.apply_config(
            AppConfig.model_validate(candidate.model_dump(mode="python")),
            base=live,
            note=RevisionNote(
                reason=f"release check {'on' if enabled else 'off'} (console)",
                key_id=get_ui_key_id(request),
            ),
        )
    except AppError as exc:
        return _render(
            "error.html", request, status_code=exc.status_code, error=_error(request, exc)
        )
    releases._invalidate_cache()
    logger.info("release_check_toggled", enabled=enabled, key_id=get_ui_key_id(request))
    return RedirectResponse("/admin/ui", status_code=303)


@router.post("/ui/support-level/check", response_class=HTMLResponse)
async def support_level_check(request: Request) -> Response:
    """Measure the source's level now (decision I-2); D suspends publication."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    try:
        # Several bounded backend calls: off the event loop.
        assessment = await run_in_threadpool(publication_service.reassess)
    except AppError as exc:
        return _render(
            "error.html", request, status_code=exc.status_code, error=_error(request, exc)
        )
    logger.info("support_level_checked", level=assessment.level, key_id=get_ui_key_id(request))
    return RedirectResponse("/admin/ui", status_code=303)


@router.post("/ui/publication/{action}", response_class=HTMLResponse)
async def publication_action(request: Request, action: str) -> Response:
    """Emergency suspend / resume button (SEC-05), same path as the API."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    if action not in {"suspend", "resume"}:
        return RedirectResponse("/admin/ui", status_code=303)
    try:
        key_id = get_ui_key_id(request)
        if action == "suspend":
            publication_service.suspend(key_id=key_id)
        else:
            publication_service.resume(key_id=key_id)
    except AppError as exc:
        logger.warning("publication_action_refused", action=action, code=exc.code)
        return _render(
            "error.html", request, status_code=exc.status_code, error=_error(request, exc)
        )
    logger.warning("publication_status_changed", action=action, key_id=get_ui_key_id(request))
    return RedirectResponse("/admin/ui", status_code=303)


def _error_text(exc: AppError) -> str:
    """Operator-facing text of an apply-path refusal, issues included."""
    issues = exc.details.get("issues")
    if isinstance(issues, list) and issues:
        return f"{exc.message}: " + " ".join(str(i) for i in issues)
    return exc.message


@router.get("/ui/config", response_class=HTMLResponse)
def config_page(request: Request) -> Response:
    """Render the configuration editor."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    return _render_config(request)


def _render_config(
    request: Request,
    *,
    message: str | None = None,
    error: str | UiError | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    cfg = container.config_manager.config
    profile = cfg.profiles[cfg.security_profile]
    return _render(
        "config.html",
        request,
        status_code=status_code,
        cfg=cfg,
        profile=profile,
        message=message,
        error=error,
    )


@router.post("/ui/config", response_class=HTMLResponse)
async def config_update(request: Request) -> Response:
    """Persist a configuration change submitted from the UI form."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    try:
        cfg = container.config_manager.config.model_copy(deep=True)
        cfg.backend.url = data.get("backend_url", "").strip()
        cfg.backend.index = data.get("backend_index", "").strip()
        cfg.security_profile = data.get("security_profile", "")
        cfg.storage.sqlite_path = data.get("sqlite_path", "").strip()
        # Sprint 30: deployment-wide default language. Empty string clears
        # the preference (resolver falls back to env → English).
        default_language = (data.get("default_language") or "").strip().lower()
        if default_language in ("en", "fr"):
            cfg.default_language = default_language  # type: ignore[assignment]
        elif default_language == "":
            cfg.default_language = None

        if cfg.security_profile not in cfg.profiles:
            raise ValueError("Unknown security profile")

        # This form never collects backend credentials: the ones it would
        # carry over are server-held, so they must not follow a new origin
        # (audit 2026-12, C4). Drop them and let the binding policy explain.
        previous = container.config_manager.config
        if not cfg.mirror_mode:
            # The declared perimeter (decision I-60): the same check as the
            # assistant's question, when the address or its scope changes.
            cfg.backend.address_scope = (
                "internal" if data.get("address_scope") == "internal" else "auto"
            )
            declared = (cfg.backend.url, cfg.backend.address_scope)
            if declared != (previous.backend.url, previous.backend.address_scope):
                await run_in_threadpool(
                    require_declared,
                    cfg.backend.url,
                    cfg.backend.address_scope,
                    field="backend.address_scope",
                )
        if backend_origin(previous.backend.url) != backend_origin(cfg.backend.url):
            auth = cfg.backend.auth
            auth.password = auth.token = auth.password_env = auth.token_env = None
            auth.password_file = auth.token_file = None
            bind_backend_credentials(previous, cfg)

        target_profile = cfg.profiles[cfg.security_profile]
        target_profile.allow_empty_query = data.get("allow_empty_query", "false").lower() == "true"
        target_profile.page_size_default = int(data.get("page_size_default", "20"))
        target_profile.page_size_max = int(data.get("page_size_max", "50"))
        target_profile.max_depth = int(data.get("max_depth", "2000"))

        valid, err = container.config_manager.validate_data(cfg.model_dump(mode="python"))
        if not valid:
            raise ValueError(err or "Invalid configuration")

        publication_service.apply_config(
            AppConfig.model_validate(cfg.model_dump(mode="python")),
            note=RevisionNote(reason="configuration form (console)", key_id=get_ui_key_id(request)),
        )
        return _render_config(request, message=_t(request)("config.saved"))
    except AppError as exc:
        # Explicit, operator-facing policy errors (e.g. C4 credential
        # binding, capability check) are safe to show verbatim.
        return _render_config(request, error=_error(request, exc), status_code=exc.status_code)
    except Exception as exc:
        # Detail goes to the structured log; the form stays generic so we
        # don't leak internal state (Pydantic traces, paths, DB errors) to
        # whatever browser happens to load the page.
        _log_failure("admin_config_update_failed", exc)
        return _render_config(
            request, error=_text_error(request, "config.error.unsaved"), status_code=400
        )


@router.get("/ui/mapping", response_class=HTMLResponse)
def mapping_page(request: Request) -> Response:
    """Render the field-mapping overview."""
    guard = _require_login(request)
    if guard is not None:
        return guard

    cfg = container.config_manager.config
    return _render(
        "mapping.html",
        request,
        mapping=cfg.mapping,
        allowed_filters=[
            *cfg.publication.allowed_filters(),
            *(["date_from", "date_to"] if cfg.publication.allows_date_filter() else []),
            "collection",
        ],
        allowed_facets=cfg.allowed_facets,
        allowed_sorts=cfg.allowed_sorts,
        allowed_include_fields=cfg.allowed_include_fields,
    )


@router.get("/ui/keys", response_class=HTMLResponse)
def keys_page(request: Request) -> Response:
    """Render the API key management page."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    return _render_keys(request)


def _render_keys(
    request: Request,
    *,
    message: str | None = None,
    error: str | UiError | None = None,
    new_key: object | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    return _render(
        "keys.html",
        request,
        status_code=status_code,
        keys=_key_service().list_keys(),
        message=message,
        error=error,
        new_key=new_key,
    )


@router.post("/ui/keys/create", response_class=HTMLResponse)
async def create_key(request: Request) -> Response:
    """Create a new API key. The raw secret is rendered once and never stored."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    raw = (await request.body()).decode("utf-8", errors="replace")
    parsed = parse_qs(raw, keep_blank_values=True)
    key_id_input = (parsed.get("key_id") or [""])[0].strip()
    try:
        capabilities, quota = _parse_key_access(parsed)
        created = _key_service().create(key_id_input, capabilities=capabilities, quota=quota)
    except AppError as exc:
        return _render_keys(request, error=_error(request, exc), status_code=exc.status_code)
    except Exception:
        logger.exception("admin_create_key_failed", key_id=key_id_input)
        return _render_keys(
            request, error=_text_error(request, "keys.error.create"), status_code=400
        )
    return _render_keys(request, message=_t(request)("keys.created"), new_key=created)


def _parse_key_access(parsed: dict[str, list[str]]) -> tuple[tuple[str, ...], int | None]:
    """Capabilities (checkboxes) and quota (blank = default) of a key form."""
    capabilities = tuple(parsed.get("capability") or [])
    quota_raw = (parsed.get("quota") or [""])[0].strip()
    if quota_raw and not quota_raw.isdigit():
        raise AppError("invalid_parameter", "Quota must be a whole number", status_code=400)
    return capabilities, int(quota_raw) if quota_raw else None


@router.post("/ui/keys/{key_id}/access", response_class=HTMLResponse)
async def key_access_action(request: Request, key_id: str) -> Response:
    """Change what an existing partner key may do (spec V1 §1.3)."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    raw = (await request.body()).decode("utf-8", errors="replace")
    try:
        capabilities, quota = _parse_key_access(parse_qs(raw, keep_blank_values=True))
        _key_service().set_access(key_id, capabilities=capabilities, quota=quota)
    except AppError as exc:
        return _render_keys(request, error=_error(request, exc), status_code=exc.status_code)
    return _render_keys(request, message=_t(request)("keys.access_updated").format(key=key_id))


@router.post("/ui/keys/{key_id}/rotate", response_class=HTMLResponse)
async def rotate_key(request: Request, key_id: str) -> Response:
    """Regenerate the raw secret behind ``key_id`` and invalidate its sessions.

    The new secret is rendered once in the flash panel; the operator must
    copy it or it is lost. All UI sessions tied to ``key_id`` are purged so
    the user is forced to sign in again with the new value.
    """
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    try:
        rotated = _key_service().rotate(key_id)
    except AppError as exc:
        return _render_keys(request, error=_error(request, exc), status_code=exc.status_code)

    response = _render_keys(
        request,
        message=_t(request)("keys.rotated").format(key=key_id),
        # Template reads .key_id / .key; the dataclass exposes both.
        new_key=rotated,
    )
    # When rotating the key we used to sign in, kick ourselves out too.
    if get_ui_key_id(request) == key_id:
        _clear_session_cookie(response, request)
    return response


@router.post("/ui/keys/{key_id}/status")
async def key_status_action(request: Request, key_id: str) -> Response:
    """Activate, suspend, or revoke an existing API key."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    data = await _form(request)
    action = data.get("action", "")
    # Legacy UI behaviour: ignore malformed/unknown inputs and bounce
    # back to the list page. The REST API surfaces a typed error.
    with contextlib.suppress(AppError):
        _key_service().set_status(key_id, action)
    return RedirectResponse("/admin/ui/keys", status_code=303)


@router.get("/ui/usage", response_class=HTMLResponse)
def usage_page(request: Request) -> Response:
    """Render the recent activity table (last 100 usage events)."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    events = container.store.list_recent_usage_events(limit=100)
    return _render("usage.html", request, events=events)


# ---------------------------------------------------------------------------
# Data imports (Sprint 22)
# ---------------------------------------------------------------------------


class _RunRow(TypedDict):
    """One flattened row for the *Recent runs* table.

    Declared as a ``TypedDict`` so the sort key on ``started_at`` returns
    a real ``str`` (an ISO timestamp from the storage layer) rather than
    an ``object`` that mypy refuses to compare. Stays a plain ``dict``
    at runtime — Jinja iterates over it the same way as before.
    """

    source_label: str
    started_at: str
    ended_at: str | None
    status: str
    records_ingested: int
    records_failed: int
    # The job's error code, said by the catalogue (decision I-35).
    error: UiError | None


def _render_imports(
    request: Request,
    *,
    message: str | None = None,
    error: str | UiError | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    sources = container.store.list_import_sources()
    # Flatten the last 3 runs per source into one table so operators
    # can eyeball overall health without clicking into each source.
    # Synchronisations are jobs (decision I-4): show the latest ones.
    label_by_job_source = {f"source-{src.id}": src.label for src in sources}
    t = _t(request)
    recent_runs: list[_RunRow] = []
    for job in container.jobs.repository.recent(limit=20):
        source_label = label_by_job_source.get(job.source_id, job.source_id)
        recent_runs.append(
            {
                "source_label": source_label,
                "started_at": job.started_at or job.created_at,
                "ended_at": job.ended_at,
                "status": job.state,
                "records_ingested": job.counters.get("accepted", 0),
                "records_failed": job.counters.get("invalid", 0),
                "error": UiError(error_text(job.error_code, t), job.error_code)
                if job.error_code
                else None,
            }
        )
    return _render(
        "imports.html",
        request,
        status_code=status_code,
        sources=sources,
        recent_runs=recent_runs[:15],
        message=message,
        error=error,
    )


@router.get("/ui/imports", response_class=HTMLResponse)
def imports_page(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    return _render_imports(request)


_ALLOWED_PROFILES = {"library", "museum", "archive", "custom"}
_ALLOWED_PREFIXES = {"oai_dc", "lido", "marcxml", "ead"}
# Sprint 24-26 extend the kind set: LIDO (OAI + flat), MARCXML,
# MARC (ISO 2709), CSV, then EAD (OAI + flat). The set is the
# single source of truth the template loops over.
_ALLOWED_KINDS = {
    "oaipmh",
    "oaipmh_lido",
    "oaipmh_marcxml",
    "oaipmh_ead",
    "lido_file",
    "marc_file",
    "marcxml_file",
    "csv_file",
    "ead_file",
    "dc_xml_file",
    "omeka_s",
    "sru",
    "koha",
    "atom",
    "collectiveaccess",
}
_MARC_FLAVORS = {"marc21", "unimarc"}
_ALLOWED_SCHEDULES = {"hourly", "6h", "daily", "weekly"}


def _sru_fields(
    request: Request, data: dict[str, str], url: str
) -> tuple[str, str | None] | Response:
    """An SRU source's database address and identifier index (lot L5-a).

    Refused unless the operator ticked the acknowledgement: Silene
    publishes what the server answers anonymously (decision I-40).
    """
    from app.admin_api.imports import sru_acknowledgement_required
    from app.sync.sru import check_index, database_url

    if (data.get("sru_acknowledge") or "") != "1":
        return _render_imports(
            request, error=_error(request, sru_acknowledgement_required()), status_code=400
        )
    try:
        index = check_index(data.get("sru_id_index"))
    except ValueError:
        return _render_imports(
            request, error=_text_error(request, "imports.error.sru_index"), status_code=400
        )
    try:
        return database_url(url), index
    except AppError as exc:
        return _render_imports(request, error=_error(request, exc), status_code=400)


def _collectiveaccess_fields(
    request: Request, data: dict[str, str], url: str
) -> tuple[str, str, Any] | Response:
    """A CollectiveAccess source's address, public access codes and account (lot L5-i).

    The address goes to HTTPS or this machine only (CON-05); the dedicated
    account (user name and password) or its token is required; access
    codes beyond ``1`` are a widening the operator ticks (I-32, I-45).
    """
    from app.admin_api.imports import access_widening_required
    from app.connectors.detection import credential_transport_problem
    from app.importers import format_access_codes, parse_access_codes
    from app.importers.source_credentials import SourceCredential
    from app.sync.collectiveaccess import installation_url

    try:
        url = installation_url(url)
    except AppError as exc:
        return _render_imports(request, error=_error(request, exc), status_code=400)
    if credential_transport_problem(url) is not None:
        return _render_imports(
            request, error=_text_error(request, "imports.error.ca_transport"), status_code=400
        )
    try:
        codes = format_access_codes(
            parse_access_codes((data.get("ca_access_codes") or "1").strip() or "1")
        )
    except ValueError:
        return _render_imports(
            request, error=_text_error(request, "imports.error.ca_codes"), status_code=400
        )
    if codes != "1" and (data.get("ca_acknowledge") or "") != "1":
        return _render_imports(
            request, error=_error(request, access_widening_required(codes)), status_code=400
        )
    username = (data.get("ca_username") or "").strip() or None
    password = data.get("ca_password") or None
    token = (data.get("ca_token") or "").strip() or None
    try:
        credential = SourceCredential(username=username, password=password, token=token)
    except ValueError:
        return _render_imports(
            request, error=_text_error(request, "imports.error.ca_credentials"), status_code=400
        )
    return url, codes, credential


@router.post("/ui/imports/add", response_class=HTMLResponse)
async def imports_add(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    label = (data.get("label") or "").strip()
    kind = (data.get("kind") or "oaipmh").strip() or "oaipmh"
    url = (data.get("url") or "").strip()
    metadata_prefix = (data.get("metadata_prefix") or "oai_dc").strip() or "oai_dc"
    set_spec = (data.get("set_spec") or "").strip() or None
    schema_profile = (data.get("schema_profile") or "library").strip()

    if not label or (
        (
            kind.startswith("oaipmh")
            or kind in {"omeka_s", "sru", "koha", "atom", "collectiveaccess"}
        )
        and not url
    ):
        # A file source needs no path: its file is uploaded (I-15).
        return _render_imports(
            request, error=_text_error(request, "imports.error.label"), status_code=400
        )
    if kind not in _ALLOWED_KINDS:
        return _render_imports(
            request, error=_text_error(request, "imports.error.kind"), status_code=400
        )
    if kind == "omeka_s":
        from app.sync.omeka import installation_url

        try:
            url = installation_url(url)
        except AppError as exc:
            return _render_imports(request, error=_error(request, exc), status_code=400)
    if kind == "koha":
        from app.sync.koha import oai_url

        try:
            url = oai_url(url)
        except AppError as exc:
            return _render_imports(request, error=_error(request, exc), status_code=400)
    if kind == "atom":
        from app.sync.atom import oai_url as atom_oai_url

        try:
            url = atom_oai_url(url)
        except AppError as exc:
            return _render_imports(request, error=_error(request, exc), status_code=400)
    if kind == "sru":
        sru_fields = _sru_fields(request, data, url)
        if isinstance(sru_fields, Response):
            return sru_fields
        url, set_spec = sru_fields
    ca_credential: Any = None
    if kind == "collectiveaccess":
        ca_fields = _collectiveaccess_fields(request, data, url)
        if isinstance(ca_fields, Response):
            return ca_fields
        url, ca_codes, ca_credential = ca_fields
        set_spec = None
    if schema_profile not in _ALLOWED_PROFILES:
        return _render_imports(
            request, error=_text_error(request, "imports.error.profile"), status_code=400
        )
    # Per-kind handling of ``metadata_prefix``. For OAI-PMH kinds it
    # carries the OAI metadataPrefix; for MARC flat files it carries
    # the flavor (marc21 / unimarc); for LIDO / CSV flat files the
    # column is ignored by the dispatcher.
    flavor_hint = (data.get("marc_flavor") or "marc21").strip()
    if kind == "oaipmh_lido":
        metadata_prefix = "lido"
    elif kind == "oaipmh_marcxml":
        # Store the flavor on the row so the dispatcher knows how to
        # interpret the MARCXML tags; the OAI prefix is pinned to
        # "marcxml" by the dispatcher itself.
        if flavor_hint not in _MARC_FLAVORS:
            return _render_imports(
                request, error=_text_error(request, "imports.error.flavor"), status_code=400
            )
        metadata_prefix = flavor_hint
    elif kind in {"marc_file", "marcxml_file", "koha"}:
        # Koha: the MARC flavour the operator confirms (I-46).
        if flavor_hint not in _MARC_FLAVORS:
            return _render_imports(
                request, error=_text_error(request, "imports.error.flavor"), status_code=400
            )
        metadata_prefix = flavor_hint
    elif kind == "oaipmh_ead":
        metadata_prefix = "ead"
    elif kind == "atom":
        # AtoM is read in Dublin Core only (lot L5-g; EAD outside V1).
        metadata_prefix = "oai_dc"
    elif kind == "collectiveaccess":
        # Its public access codes (``1`` unless widened, I-32, I-45).
        metadata_prefix = ca_codes
    elif kind == "sru":
        metadata_prefix = (data.get("sru_format") or "").strip()
        if metadata_prefix not in {"dc", "marc21", "unimarc"}:
            return _render_imports(
                request, error=_text_error(request, "imports.error.sru_format"), status_code=400
            )
    elif kind in {"lido_file", "csv_file", "ead_file", "dc_xml_file", "omeka_s"}:
        metadata_prefix = ""
    elif metadata_prefix not in _ALLOWED_PREFIXES:
        return _render_imports(
            request, error=_text_error(request, "imports.error.prefix"), status_code=400
        )

    schedule = (data.get("schedule") or "").strip() or None
    if schedule is not None and schedule not in _ALLOWED_SCHEDULES:
        return _render_imports(
            request, error=_text_error(request, "imports.error.schedule"), status_code=400
        )
    next_run_at: str | None = None
    if schedule is not None:
        from app.scheduler import compute_next_run_at

        next_run_at = compute_next_run_at(schedule)

    address_scope = scope_of(data.get("address_scope"))
    if url:
        # Resolved only, nothing sent: the declared perimeter (decision I-60).
        try:
            await run_in_threadpool(require_declared, url, address_scope)
        except AppError as exc:
            return _render_imports(request, error=_error(request, exc), status_code=400)
    src = container.store.add_import_source(
        label=label,
        kind=kind,
        url=url or None,
        metadata_prefix=metadata_prefix or None,
        set_spec=set_spec,
        schema_profile=schema_profile,
        schedule=schedule,
        next_run_at=next_run_at,
        address_scope=address_scope,
    )
    if kind == "collectiveaccess":
        from app.admin_api.imports import store_source_credential

        try:
            store_source_credential(src, ca_credential)
        except AppError as exc:
            return _render_imports(request, error=_error(request, exc), status_code=400)
    return _render_imports(request, message=_t(request)("imports.added").format(label=label))


@router.post("/ui/imports/{source_id}/run", response_class=HTMLResponse)
async def imports_run(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    from app.admin_api.imports import submit_source

    src = container.store.get_import_source(source_id)
    if src is None:
        return _render_imports(
            request, error=_text_error(request, "imports.error.not_found"), status_code=404
        )
    try:
        job = await run_in_threadpool(submit_source, src)
    except AppError as exc:
        return _render_imports(request, error=_error(request, exc), status_code=exc.status_code)
    return _render_imports(
        request,
        message=_t(request)("imports.queued").format(job=job.id, mode=job.params.get("mode")),
        status_code=202,
    )


@router.post("/ui/imports/{source_id}/delete", response_class=HTMLResponse)
async def imports_delete(request: Request, source_id: int) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    from app.admin_api.imports import delete_import_source

    try:
        await run_in_threadpool(delete_import_source, source_id)
    except AppError as exc:
        if exc.status_code == 404:
            return _render_imports(
                request, error=_text_error(request, "imports.error.not_found"), status_code=404
            )
        return _render_imports(request, error=_error(request, exc), status_code=exc.status_code)
    return _render_imports(request, message=_t(request)("imports.removed"))


# ---------------------------------------------------------------------------
# Setup wizard (Sprint 14 — screens 1-4)
#
# Per SPECS §26 the wizard is the non-technical operator's first contact
# with the product. Every screen is a server-rendered form with one
# clear action; progress is persisted in ``setup_drafts`` scoped by the
# signed-in admin ``key_id`` so a refresh or tab close never loses work.
# Nothing written here reaches the configuration (a revision) — Sprint 15 adds the final
# "Publish" step.
# ---------------------------------------------------------------------------


def _render_wizard(
    request: Request,
    template: str,
    *,
    draft: SetupDraft,
    current_step: str,
    message: str | None = None,
    error: str | UiError | None = None,
    status_code: int = 200,
    **extra: object,
) -> HTMLResponse:
    return _render(
        template,
        request,
        status_code=status_code,
        draft=draft,
        current_step=current_step,
        message=message,
        error=error,
        **extra,
    )


@router.get("/ui/setup", response_class=HTMLResponse)
def setup_landing(request: Request) -> Response:
    """Screen 0 of the assistant (spec V1 §5.2): language, where Silene runs, the
    system check; the way back to a source under way; the expert configuration."""
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    done = request.query_params.get("done") == "language"
    return _render_setup_landing(
        request, message=_t(request)("setup.language.default_saved") if done else None
    )


@router.post("/ui/setup/start", response_class=HTMLResponse)
async def setup_start(request: Request) -> Response:
    """Create an empty draft and jump to the first step."""
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    _setup_service().save(key_id, SetupDraft(), WIZARD_STEPS[0])
    return RedirectResponse("/admin/ui/setup/backend", status_code=303)


def _render_setup_landing(
    request: Request,
    *,
    language_preview: dict[str, str | None] | None = None,
    message: str | None = None,
    error: str | UiError | None = None,
    status_code: int = 200,
    **context: Any,
) -> HTMLResponse:
    key_id = get_ui_key_id(request) or ""
    _, step = _setup_service().load(key_id)
    cfg = container.config_manager.config
    from app.admin_ui.assistant_routes import welcome_context
    from app.maintenance.credentials import missing_credentials

    for name, value in welcome_context(request).items():
        context.setdefault(name, value)
    return _render(
        "setup/assistant/welcome.html",
        request,
        status_code=status_code,
        credentials_missing=missing_credentials(cfg),
        draft_exists=container.store.load_setup_draft(key_id) is not None,
        current_step=step,
        has_active_config=bool(cfg.backend.url),
        cfg=cfg,
        language_preview=language_preview,
        message=message,
        error=error,
        **context,
    )


def _set_lang_cookie(response: Response, lang: str) -> None:
    from app.i18n import LANG_COOKIE

    response.set_cookie(
        LANG_COOKIE,
        lang,
        max_age=365 * 24 * 3600,
        httponly=True,
        samesite="lax",
        # HTTPS-only once the public address is https (spec V1 §4.2).
        secure=container.config.network.public_scheme == "https",
    )


@router.post("/ui/setup/language", response_class=HTMLResponse)
async def setup_language(request: Request) -> Response:
    """Pick the language of the console from the setup home page (lot L6-e).

    The choice applies to the operator at once (the ``silene_lang``
    cookie) and changes nothing else: the page then shows what making it
    the deployment-wide default (``AppConfig.default_language``) would
    change. Only a second, explicit post (``confirm=default``) writes
    that default, through ``apply_config``, as a new revision.
    """

    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    from app.i18n import SUPPORTED_LANGS

    data = await _form(request)
    lang = (data.get("lang") or "").strip().lower()
    if lang not in SUPPORTED_LANGS:
        return _render_setup_landing(
            request,
            error=_text_error(request, "setup.language.unsupported"),
            status_code=400,
        )
    current = container.config_manager.config.default_language
    if data.get("confirm") == "default":
        cfg = container.config_manager.config.model_copy(deep=True)
        cfg.default_language = lang  # type: ignore[assignment]
        try:
            publication_service.apply_config(
                AppConfig.model_validate(cfg.model_dump(mode="python")),
                note=RevisionNote(
                    reason=f"default language {lang} (console)", key_id=get_ui_key_id(request)
                ),
            )
        except AppError as exc:
            return _render_setup_landing(
                request, error=_error(request, exc), status_code=exc.status_code
            )
        logger.info("default_language_changed", lang=lang, key_id=get_ui_key_id(request))
        response: Response = RedirectResponse("/admin/ui/setup?done=language", status_code=303)
        _set_lang_cookie(response, lang)
        return response
    preview = None if current == lang else {"current": current, "target": lang}
    response = _render_setup_landing(request, language_preview=preview, lang=lang)
    _set_lang_cookie(response, lang)
    return response


@router.post("/ui/setup/reset", response_class=HTMLResponse)
async def setup_reset(request: Request) -> Response:
    """Discard the current draft and bounce back to the landing screen."""
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    _setup_service().reset(key_id)
    return RedirectResponse("/admin/ui/setup", status_code=303)


# -- Step 1: backend ------------------------------------------------------


def _draft_from_backend_form(data: dict[str, str], previous: SetupDraft) -> SetupDraft:
    """Apply step-1 form fields to the draft, preserving stashed secrets.

    Inline secrets (``auth.password`` / ``auth.token``) are kept when
    the operator submits the form with the field blank — otherwise
    navigating to the next step would wipe a valid inline credential.
    """
    previous_auth = previous.backend.get("auth") or {}
    mode = (data.get("auth_mode") or "none").strip() or "none"
    submitted_password = data.get("auth_password") or ""
    submitted_token = data.get("auth_token") or ""
    auth: dict[str, object] = {"mode": mode}
    if mode == "basic":
        auth["username"] = (data.get("auth_username") or "").strip() or None
        auth["password_env"] = (data.get("auth_password_env") or "").strip() or None
        auth["password"] = submitted_password or previous_auth.get("password") or None
    if mode in {"bearer", "api_key"}:
        auth["token_env"] = (data.get("auth_token_env") or "").strip() or None
        auth["token"] = submitted_token or previous_auth.get("token") or None
    url = (data.get("backend_url") or "").strip()
    if url:
        try:
            check_backend_url(url)
        except ValueError as exc:
            # Refused before the draft is saved: a URL with a password in
            # it must never be stored (review, finding 14).
            raise AppError("invalid_parameter", str(exc), {"field": "backend.url"}, 400) from exc
    backend_type = (data.get("backend_type") or "elasticsearch").strip()
    problem = engine_form_problem(backend_type, url, mode)
    if problem is not None:
        raise AppError("invalid_parameter", problem, {"field": "backend"}, 400)
    # A confirmation covers the host it was given for (decision I-60).
    previous_url = str(previous.backend.get("url") or "")
    same_host = bool(url) and host_of(url) == host_of(previous_url)
    scope = draft_address_scope(previous) if same_host else "auto"
    draft = SetupDraft(
        backend={
            "type": backend_type,
            "url": url,
            "auth": auth,
            "address_scope": scope,
        },
        source=dict(previous.source),
        detected_version=previous.detected_version,
        available_indices=list(previous.available_indices),
        available_fields=dict(previous.available_fields),
        mapping={k: dict(v) for k, v in previous.mapping.items()},
    )
    return draft


@router.get("/ui/setup/backend", response_class=HTMLResponse)
def setup_backend_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, _ = _setup_service().load(key_id)
    return _render_wizard(request, "setup/backend.html", draft=draft, current_step="backend")


@router.post("/ui/setup/discover", response_class=HTMLResponse)
async def setup_discover(request: Request) -> Response:
    """Probe the well-known backend endpoints and re-render step 1.

    The operator does not have to fill anything in first; clicking the
    "Detect a backend" button triggers a parallel probe of localhost +
    the conventional docker-compose hostnames. Reachable candidates
    come back with an "Use this URL" button that pre-fills the form.
    """
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    draft, _ = _setup_service().load(key_id)
    candidates = discover_backend_candidates()
    ok_count = sum(1 for c in candidates if c.status == "ok")
    t = _t(request)
    message = (
        t("expert.backend.found").format(count=ok_count)
        if ok_count
        else t("expert.backend.found_none")
    )
    return _render_wizard(
        request,
        "setup/backend.html",
        draft=draft,
        current_step="backend",
        message=message,
        discovery_candidates=candidates,
    )


@router.post("/ui/setup/discover/use", response_class=HTMLResponse)
async def setup_discover_use(request: Request) -> Response:
    """Adopt one of the discovered URLs into the draft and save.

    The operator clicks "Use this URL" on a candidate; we patch only
    the backend type + URL into the draft (auth stays untouched) so
    they can jump straight to the "Test connection" / "Save & next"
    buttons with a sensible form pre-filled.
    """
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    chosen_url = (data.get("url") or "").strip()
    chosen_type = (data.get("backend_type") or "elasticsearch").strip() or "elasticsearch"
    if chosen_type not in ENGINE_TYPES or not chosen_url:
        return RedirectResponse("/admin/ui/setup/backend", status_code=303)

    svc = _setup_service()
    draft, _ = svc.load(key_id)
    if host_of(chosen_url) != host_of(str(draft.backend.get("url") or "")):
        # A confirmation covers the host it was given for (decision I-60).
        draft.backend["address_scope"] = "auto"
    draft.backend["type"] = chosen_type
    draft.backend["url"] = chosen_url
    svc.save(key_id, draft, "backend")
    return RedirectResponse("/admin/ui/setup/backend", status_code=303)


@router.post("/ui/setup/backend", response_class=HTMLResponse)
async def setup_backend_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    svc = _setup_service()
    previous, _ = svc.load(key_id)
    try:
        draft = _draft_from_backend_form(data, previous)
    except AppError as exc:
        return _render_wizard(
            request,
            "setup/backend.html",
            draft=previous,
            current_step="backend",
            error=_error(request, exc),
            status_code=exc.status_code,
        )

    action = data.get("action", "next")
    if action == "confirm_internal":
        # "Yes, it is our internal server" (decision I-60), then what was asked.
        draft.backend["address_scope"] = "internal"
        action = "test" if data.get("pending_action") == "test" else "next"
    url = str(draft.backend.get("url") or "")
    if url:
        # The name is resolved only, before any request (so any credential)
        # leaves; a qualified name leading to the internal network is asked
        # about once (I-60).
        scope = draft_address_scope(draft)
        verdict = await run_in_threadpool(preflight, url, scope)
        if verdict == "needs_confirmation":
            svc.save(key_id, draft, "backend")
            return _render_wizard(
                request,
                "setup/backend.html",
                draft=draft,
                current_step="backend",
                confirm_internal=True,
                pending_action=action,
            )
        if verdict == "refused":
            svc.save(key_id, draft, "backend")
            refused = perimeter_error(verdict, url, scope, field="backend.url")
            return _render_wizard(
                request,
                "setup/backend.html",
                draft=draft,
                current_step="backend",
                error=_error(request, refused),
                status_code=refused.status_code,
            )
    if action == "test":
        # Probe the candidate backend without committing the step.  On
        # success we record the version so the operator has feedback;
        # on failure we show the error but keep the form values.
        try:
            adapter = build_probe_adapter(draft, container.config_manager.config)
            probe = _probe_root_or_indices(adapter)
        except AppError as exc:
            svc.save(key_id, draft, "backend")
            return _render_wizard(
                request,
                "setup/backend.html",
                draft=draft,
                current_step="backend",
                error=_reason(request, "expert.backend.error.unreachable", exc),
                status_code=400,
            )
        except Exception as exc:
            svc.save(key_id, draft, "backend")
            _log_failure("setup_backend_probe_failed", exc, key_id=key_id)
            return _render_wizard(
                request,
                "setup/backend.html",
                draft=draft,
                current_step="backend",
                error=_text_error(request, "expert.backend.error.unexpected"),
                status_code=400,
            )
        if "evidence" in probe:
            # Root refused (no ``monitor``): the indices answered (I-2).
            draft.detected_version = None
            draft.detection_evidence = list(probe["evidence"])
        elif "detection_evidence" in probe:
            # Solr: the system information was judged as it was read.
            draft.detected_version = str(probe["version"]["number"])
            draft.detection_evidence = list(probe["detection_evidence"])
        else:
            version_info = probe.get("version", {}) if isinstance(probe, dict) else {}
            draft.detected_version = str(version_info.get("number") or "") or None
            # Evidence, not the response (decision I-3): the registry's own
            # detectors judge the root document the probe returned.
            draft.detection_evidence = root_evidence(probe)
        svc.save(key_id, draft, "backend")
        return _render_wizard(
            request,
            "setup/backend.html",
            draft=draft,
            current_step="backend",
            message=_t(request)("expert.backend.ok"),
            probe_result={
                "version": draft.detected_version
                or _t(request)(
                    "expert.backend.version.unreadable"
                    if "evidence" in probe
                    else "expert.backend.version.unknown"
                )
            },
        )

    # action == "next"
    if not draft.backend.get("url"):
        return _render_wizard(
            request,
            "setup/backend.html",
            draft=draft,
            current_step="backend",
            error=_text_error(request, "expert.backend.error.url_required"),
            status_code=400,
        )
    svc.save(key_id, draft, "source")
    return RedirectResponse("/admin/ui/setup/source", status_code=303)


# -- Step 2: source -------------------------------------------------------


def _scan_source(draft: SetupDraft) -> dict[str, Any]:
    """The fields of the chosen index, or of the only Solr core there is.

    Solr scans one core at a time: without a name, the cores (or
    collections) are listed; a single one is taken, several are returned
    as ``{"cores": [...]}`` for the operator to pick.
    """
    live = container.config_manager.config
    adapter = build_probe_adapter(draft, live)
    if draft.backend.get("type") == "solr" and not draft.source.get("index"):
        cores = adapter.list_sources()
        if len(cores) != 1:
            return {"cores": cores}
        draft.source["index"] = cores[0]
        adapter = build_probe_adapter(draft, live)
    payload: dict[str, Any] = adapter.scan_fields()
    return payload


@router.get("/ui/setup/source", response_class=HTMLResponse)
def setup_source_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, _ = _setup_service().load(key_id)
    if not draft.backend.get("url"):
        return RedirectResponse("/admin/ui/setup/backend", status_code=303)
    return _render_wizard(request, "setup/source.html", draft=draft, current_step="source")


@router.post("/ui/setup/source", response_class=HTMLResponse)
async def setup_source_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    svc = _setup_service()
    draft, _ = svc.load(key_id)
    if not draft.backend.get("url"):
        return RedirectResponse("/admin/ui/setup/backend", status_code=303)

    draft.source["index"] = (data.get("index") or "").strip()
    action = data.get("action", "next")

    if action == "scan":
        try:
            payload = _scan_source(draft)
        except AppError as exc:
            svc.save(key_id, draft, "source")
            return _render_wizard(
                request,
                "setup/source.html",
                draft=draft,
                current_step="source",
                error=_reason(request, "expert.source.error.scan", exc),
                status_code=exc.status_code,
            )
        except Exception as exc:
            svc.save(key_id, draft, "source")
            _log_failure("setup_scan_failed", exc, key_id=key_id)
            return _render_wizard(
                request,
                "setup/source.html",
                draft=draft,
                current_step="source",
                error=_text_error(request, "expert.source.error.unexpected"),
                status_code=400,
            )
        if "cores" in payload:
            # Solr with several cores and none chosen: list them first.
            draft.available_indices = list(payload["cores"])
            svc.save(key_id, draft, "source")
            return _render_wizard(
                request,
                "setup/source.html",
                draft=draft,
                current_step="source",
                message=_t(request)("expert.source.found_cores").format(
                    count=len(payload["cores"])
                ),
            )
        indices, fields = extract_index_choices(payload if isinstance(payload, dict) else {})
        draft.available_indices = indices
        draft.available_fields = fields
        if not draft.source["index"] and len(indices) == 1:
            draft.source["index"] = indices[0]
        svc.save(key_id, draft, "source")
        return _render_wizard(
            request,
            "setup/source.html",
            draft=draft,
            current_step="source",
            message=_t(request)("expert.source.found").format(
                indices=len(indices), fields=len(fields)
            ),
        )

    # action == "next"
    if not draft.source.get("index"):
        return _render_wizard(
            request,
            "setup/source.html",
            draft=draft,
            current_step="source",
            error=_text_error(request, "expert.source.error.required"),
            status_code=400,
        )
    try:
        check_source_name(str(draft.backend.get("type") or ""), draft.source["index"])
    except ValueError as exc:
        return _render_wizard(
            request,
            "setup/source.html",
            draft=draft,
            current_step="source",
            error=_text_error(request, "expert.source.error.invalid", str(exc)),
            status_code=400,
        )
    # Pre-fill a mapping proposal once we land on step 3 — only when the
    # operator hasn't started editing one yet.
    if not draft.mapping and draft.available_fields:
        draft.mapping = propose_mapping(
            draft.available_fields, profile=draft.schema_profile or "library"
        )
    svc.save(key_id, draft, "mapping")
    return RedirectResponse("/admin/ui/setup/mapping", status_code=303)


# -- Step 3: mapping ------------------------------------------------------


@router.get("/ui/setup/mapping", response_class=HTMLResponse)
def setup_mapping_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, _ = _setup_service().load(key_id)
    if not draft.source.get("index"):
        return RedirectResponse("/admin/ui/setup/source", status_code=303)
    if not draft.mapping and draft.available_fields:
        draft.mapping = propose_mapping(
            draft.available_fields, profile=draft.schema_profile or "library"
        )
        _setup_service().save(key_id, draft, "mapping")
    return _render_wizard(request, "setup/mapping.html", draft=draft, current_step="mapping")


_PUBLIC_MAPPING_FIELDS: tuple[str, ...] = ("id", "type", "title", "description", "creators")
_MUSEUM_MAPPING_FIELDS: tuple[str, ...] = (
    "museum.inventory_number",
    "museum.artist",
    "museum.medium",
    "museum.dimensions",
    "museum.acquisition_date",
    "museum.current_location",
    "links.iiif_manifest",
    "links.thumbnail",
)
_ARCHIVE_MAPPING_FIELDS: tuple[str, ...] = (
    "archive.unit_id",
    "archive.unit_level",
    "archive.extent",
    "archive.repository",
    "archive.scope_content",
    "archive.access_conditions",
    "archive.parent_id",
)
_ALLOWED_SCHEMA_PROFILES: frozenset[str] = frozenset({"library", "museum", "archive", "custom"})


@router.post("/ui/setup/mapping/profile", response_class=HTMLResponse)
async def setup_mapping_profile(request: Request) -> Response:
    """Swap the draft's schema_profile and rebuild the heuristic mapping.

    Sprint 23 lets the operator pick ``library`` / ``museum`` /
    ``archive`` / ``custom`` on the mapping screen. The switch
    wipes the current proposal, re-runs :func:`propose_mapping`
    against the backend's scanned fields and falls back to an
    empty mapping for ``custom`` (where the operator wants full
    manual control).
    """
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    profile = (data.get("schema_profile") or "library").strip()
    if profile not in _ALLOWED_SCHEMA_PROFILES:
        profile = "library"

    svc = _setup_service()
    draft, _ = svc.load(key_id)
    draft.schema_profile = profile
    if profile == "custom":
        draft.mapping = {}
    elif draft.available_fields:
        draft.mapping = propose_mapping(draft.available_fields, profile=profile)
    svc.save(key_id, draft, "mapping")
    return RedirectResponse("/admin/ui/setup/mapping", status_code=303)


@router.post("/ui/setup/mapping", response_class=HTMLResponse)
async def setup_mapping_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    svc = _setup_service()
    draft, _ = svc.load(key_id)
    if not draft.source.get("index"):
        return RedirectResponse("/admin/ui/setup/source", status_code=303)

    # Fields offered to the operator depend on the active profile.
    profile = draft.schema_profile or "library"
    public_fields: tuple[str, ...] = _PUBLIC_MAPPING_FIELDS
    if profile == "museum":
        public_fields = _PUBLIC_MAPPING_FIELDS + _MUSEUM_MAPPING_FIELDS
    elif profile == "archive":
        public_fields = _PUBLIC_MAPPING_FIELDS + _ARCHIVE_MAPPING_FIELDS
    new_mapping: dict[str, dict[str, object]] = {}
    for public in public_fields:
        source = (data.get(f"source__{public}") or "").strip()
        mode = (data.get(f"mode__{public}") or "direct").strip() or "direct"
        if not source:
            continue
        rule: dict[str, object] = {
            "source": source,
            "mode": mode,
            "criticality": "required" if public in {"id", "type"} else "optional",
        }
        if mode == "split_list":
            rule["separator"] = ";"
        new_mapping[public] = rule

    if not new_mapping.get("id") or not new_mapping.get("type"):
        draft.mapping = new_mapping
        svc.save(key_id, draft, "mapping")
        return _render_wizard(
            request,
            "setup/mapping.html",
            draft=draft,
            current_step="mapping",
            error=_text_error(request, "expert.mapping.error.required"),
            status_code=400,
        )

    draft.mapping = new_mapping
    svc.save(key_id, draft, "security")
    return RedirectResponse("/admin/ui/setup/security", status_code=303)


# -- Step 4: security ----------------------------------------------------


_ALLOWED_SECURITY_PROFILES: frozenset[str] = frozenset({"prudent", "standard"})


@router.get("/ui/setup/security", response_class=HTMLResponse)
def setup_security_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, _ = _setup_service().load(key_id)
    if not draft.mapping:
        return RedirectResponse("/admin/ui/setup/mapping", status_code=303)
    return _render_wizard(request, "setup/security.html", draft=draft, current_step="security")


@router.post("/ui/setup/security", response_class=HTMLResponse)
async def setup_security_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    svc = _setup_service()
    draft, _ = svc.load(key_id)
    profile = (data.get("security_profile") or "").strip()
    status = (data.get("publication_status") or "").strip()
    strategy = (data.get("visibility_strategy") or "").strip()
    visibility: dict[str, Any] = {"strategy": strategy}
    if strategy == "field_predicate":
        visibility["field"] = (data.get("visibility_field") or "").strip()
        visibility["values"] = [
            v.strip() for v in (data.get("visibility_values") or "").split(",") if v.strip()
        ]
    elif strategy == "verified_public_surface":
        visibility["evidence"] = (data.get("visibility_evidence") or "").strip()
    draft.security_profile = profile or draft.security_profile
    draft.publication_status = status or draft.publication_status
    draft.visibility = visibility
    error: UiError | None = None
    if profile not in _ALLOWED_SECURITY_PROFILES or status not in PUBLICATION_MODES:
        error = _text_error(request, "expert.security.error.choose")
    elif strategy not in VISIBILITY_STRATEGIES:
        # Refusal by default (SEC-01): no way to tell public records from
        # internal ones means nothing can be published.
        error = _text_error(request, "expert.security.error.visibility")
    else:
        try:
            VisibilityConfig.model_validate({**visibility, "unknown": "deny"})
        except ValidationError as exc:
            error = _text_error(request, "expert.security.error.invalid", safe_error_text(exc))
    if error is not None:
        return _render_wizard(
            request,
            "setup/security.html",
            draft=draft,
            current_step="security",
            error=error,
            status_code=400,
        )
    svc.save(key_id, draft, "exposure")
    return RedirectResponse("/admin/ui/setup/exposure", status_code=303)


# -- Step 5: exposure ----------------------------------------------------


def _draft_fields(draft: SetupDraft) -> list[str]:
    """Public fields the draft maps, structural ones first."""
    return list(dict.fromkeys(["id", "type", *sorted(draft.mapping or {})]))


def _step_guard(step_reached: str, needed: str) -> RedirectResponse | None:
    """Redirect unless the wizard actually got to ``needed``.

    Guards used to test draft fields that always carry a default (e.g.
    ``security_profile="prudent"``), so any later step — publish
    included — was reachable on a fresh draft (audit 2026-12, P3.13).
    The stored step is the furthest step the operator has reached.
    """
    if WIZARD_STEPS.index(step_reached) >= WIZARD_STEPS.index(needed):
        return None
    return RedirectResponse(f"/admin/ui/setup/{step_reached}", status_code=303)


@router.get("/ui/setup/exposure", response_class=HTMLResponse)
def setup_exposure_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, step_reached = _setup_service().load(key_id)
    if (guard := _step_guard(step_reached, "exposure")) is not None:
        return guard
    return _render_wizard(
        request,
        "setup/exposure.html",
        draft=draft,
        current_step="exposure",
        uses=FIELD_USES,
        matrix=draft.field_matrix or default_field_matrix(_draft_fields(draft)),
    )


@router.post("/ui/setup/exposure", response_class=HTMLResponse)
async def setup_exposure_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    # The exposure form ships checkboxes, so ``_form`` (which collapses
    # to first-value) would drop repeat entries. Re-parse the body
    # keeping every value.
    raw = (await request.body()).decode("utf-8", errors="replace")
    parsed = parse_qs(raw, keep_blank_values=True)

    svc = _setup_service()
    draft, step_reached = svc.load(key_id)
    if (guard := _step_guard(step_reached, "exposure")) is not None:
        return guard
    # Only fields the draft maps can be approved; each checkbox is
    # ``<field>:<use>``. A field nobody ticked has no use at all (TST-21).
    ticked = set(parsed.get("use", []))
    draft.field_matrix = {
        name: {use: f"{name}:{use}" in ticked for use in FIELD_USES}
        for name in _draft_fields(draft)
    }
    try:
        draft_to_config(draft, preserve=container.config_manager.config)
    except (ValueError, ValidationError) as exc:
        return _render_wizard(
            request,
            "setup/exposure.html",
            draft=draft,
            current_step="exposure",
            uses=FIELD_USES,
            matrix=draft.field_matrix,
            error=_text_error(request, "expert.exposure.error", safe_error_text(exc)),
            status_code=400,
        )

    svc.save(key_id, draft, "keys")
    return RedirectResponse("/admin/ui/setup/keys", status_code=303)


# -- Step 6: first public key -------------------------------------------


@router.get("/ui/setup/keys", response_class=HTMLResponse)
def setup_keys_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, step_reached = _setup_service().load(key_id)
    if (guard := _step_guard(step_reached, "keys")) is not None:
        return guard
    return _render_wizard(request, "setup/keys.html", draft=draft, current_step="keys")


@router.post("/ui/setup/keys", response_class=HTMLResponse)
async def setup_keys_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    svc = _setup_service()
    draft, step_reached = svc.load(key_id)
    if (guard := _step_guard(step_reached, "keys")) is not None:
        return guard
    action = data.get("action", "create")

    if action == "skip" or (action == "next" and draft.first_key is not None):
        svc.save(key_id, draft, "test")
        return RedirectResponse("/admin/ui/setup/test", status_code=303)

    if action == "create":
        label = (data.get("key_id") or "").strip()
        # The first key must be able to use what is being published: a
        # private publication (the wizard's default) needs ``preview``.
        first_caps = ("search", "preview") if draft.publication_status == "private" else ("search",)
        try:
            created = _key_service().create(label, capabilities=first_caps)
        except AppError as exc:
            return _render_wizard(
                request,
                "setup/keys.html",
                draft=draft,
                current_step="keys",
                error=_error(request, exc),
                status_code=exc.status_code,
            )
        # Store the label + created_at + prefix so the published screen
        # can reference them. The raw secret is rendered on THIS response
        # only and never written to the draft (audit 2026-12, P2.6).
        draft.first_key = {
            "key_id": created.key_id,
            "created_at": created.created_at,
            "prefix": created.key[:8],
        }
        svc.save(key_id, draft, "keys")
        return _render_wizard(
            request,
            "setup/keys.html",
            draft=draft,
            current_step="keys",
            message=_t(request)("keys.created"),
            issued_secret=created.key,
        )

    # Fallback: unknown action → just re-render the page.
    return _render_wizard(request, "setup/keys.html", draft=draft, current_step="keys")


# -- Step 7: live test ---------------------------------------------------


@router.get("/ui/setup/test", response_class=HTMLResponse)
def setup_test_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, step_reached = _setup_service().load(key_id)
    if (guard := _step_guard(step_reached, "test")) is not None:
        return guard
    return _render_wizard(request, "setup/test.html", draft=draft, current_step="test")


@router.post("/ui/setup/test", response_class=HTMLResponse)
async def setup_test_submit(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    data = await _form(request)
    svc = _setup_service()
    draft, step_reached = svc.load(key_id)
    if (guard := _step_guard(step_reached, "test")) is not None:
        return guard
    action = data.get("action", "next")

    if action == "run":
        query = (data.get("q") or "").strip()
        try:
            live = container.config_manager.config
            # The test runs the complete candidate configuration (INS-12):
            # its adapter settings and its publication policy.
            candidate = draft_to_config(draft, preserve=live)
            adapter = build_candidate_adapter(candidate, live)
            try:
                result = run_probe_search(adapter, candidate, query)
            finally:
                close = getattr(getattr(adapter, "client", None), "close", None)
                if callable(close):
                    close()
        except AppError as exc:
            return _render_wizard(
                request,
                "setup/test.html",
                draft=draft,
                current_step="test",
                error=_reason(request, "expert.test.error.failed", exc),
                status_code=exc.status_code,
            )
        except Exception as exc:
            _log_failure("setup_test_failed", exc, key_id=key_id)
            return _render_wizard(
                request,
                "setup/test.html",
                draft=draft,
                current_step="test",
                error=_text_error(request, "expert.test.error.unexpected"),
                status_code=400,
            )
        draft.test_result = result
        svc.save(key_id, draft, "test")
        return _render_wizard(
            request,
            "setup/test.html",
            draft=draft,
            current_step="test",
            message=_t(request)("expert.test.done"),
        )

    svc.save(key_id, draft, "done")
    return RedirectResponse("/admin/ui/setup/done", status_code=303)


# -- Step 8: review & publish -------------------------------------------


@router.get("/ui/setup/done", response_class=HTMLResponse)
def setup_done_page(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    draft, step_reached = _setup_service().load(key_id)
    if (guard := _step_guard(step_reached, "done")) is not None:
        return guard
    return _render_wizard(request, "setup/done.html", draft=draft, current_step="done")


@router.post("/ui/setup/publish", response_class=HTMLResponse)
async def setup_publish(request: Request) -> Response:
    _login = _require_login_key_id(request)
    if isinstance(_login, RedirectResponse):
        return _login
    key_id = _login
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error

    svc = _setup_service()
    draft, step_reached = svc.load(key_id)
    if (guard := _step_guard(step_reached, "done")) is not None:
        return guard
    try:
        new_config = draft_to_config(draft, preserve=container.config_manager.config)
    except Exception as exc:
        _log_failure("setup_publish_build_config_failed", exc, key_id=key_id)
        return _render_wizard(
            request,
            "setup/done.html",
            draft=draft,
            current_step="done",
            error=_text_error(request, "expert.done.error.build", safe_error_text(exc)),
            status_code=400,
        )

    # The same path as PUT /admin/v1/config (spec V1 §12.1): credentials
    # bound to their origin, revision moved on, and the real index asked
    # what each field the publication relies on can do (R2.16).
    try:
        warnings = publication_service.apply_config(
            new_config, note=RevisionNote(reason="expert setup: publish", key_id=key_id)
        )
    except AppError as exc:
        issues = exc.details.get("issues") if exc.code == "capability_check_failed" else None
        logger.warning("setup_publish_refused", key_id=key_id, code=exc.code)
        return _render_wizard(
            request,
            "setup/done.html",
            draft=draft,
            current_step="done",
            error=(
                _text_error(request, "expert.done.error.capability")
                if issues
                else _reason(request, "expert.done.error.verify", exc)
                if exc.status_code >= 500
                else _reason(request, "expert.done.error.publish", exc)
            ),
            capability_issues=issues or None,
            status_code=exc.status_code if exc.status_code < 500 else 502,
        )
    except Exception as exc:
        _log_failure("setup_publish_reload_failed", exc, key_id=key_id)
        return _render_wizard(
            request,
            "setup/done.html",
            draft=draft,
            current_step="done",
            error=_text_error(request, "expert.done.error.swap", safe_error_text(exc)),
            status_code=500,
        )

    # The raw secret is only ever rendered on the keys step (never
    # persisted in the draft), so the published page shows the label only.
    shared_key = draft.first_key
    svc.reset(key_id)
    return _render(
        "setup/published.html",
        request,
        shared_key=shared_key,
        capability_warnings=[w.message for w in warnings],
    )


# -- Help / glossary ----------------------------------------------------


@router.get("/ui/help", response_class=HTMLResponse)
def help_glossary(request: Request) -> Response:
    """Plain-language glossary of the console (simple mode)."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    return _render("help.html", request)


@router.get("/ui/help/expert", response_class=HTMLResponse)
def help_expert_glossary(request: Request) -> Response:
    """The technical words of the expert configuration (expert mode)."""
    guard = _require_login(request)
    if guard is not None:
        return guard
    return _render("help_expert.html", request)
