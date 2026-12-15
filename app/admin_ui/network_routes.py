"""Network assistant of a server install (spec V1 §4.2, decision I-13).

Thin: each route checks the session (and the CSRF token of a POST), calls
:mod:`app.network.service` and renders.

* ``GET  /admin/ui/network``: declaration, state, proxy configurations;
* ``POST /admin/ui/network``: save the declaration (public address,
  reverse proxy, extra host names), applied at once;
* ``POST /admin/ui/network/check``: run the checks from this server.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from app.admin_ui.auth import get_ui_key_id
from app.admin_ui.routes import _enforce_csrf, _error, _form, _render, _require_login
from app.config.revisions import RevisionNote
from app.dependencies import container
from app.errors import AppError
from app.i18n import EN, resolve_lang, translator
from app.logging import get_logger
from app.network import service, snippets
from app.network.middleware import raw_peer
from app.network.probe import NetworkReport
from app.publication import service as publication_service
from app.user_errors import UiError

logger = get_logger("silene.admin_ui.network")

router = APIRouter(prefix="/admin/ui/network", tags=["admin-ui"])


def _t(request: Request) -> Callable[[str], str]:
    return translator(resolve_lang(request))


def _default_upstream(request: Request) -> str:
    """Where this Silene listens, as a proxy on the same server reaches it."""
    server = request.scope.get("server")
    if not server or server[1] is None:
        return snippets.DEFAULT_UPSTREAM
    host = str(server[0])
    if host in {"0.0.0.0", "::", "testserver"}:
        host = "127.0.0.1"
    return f"[{host}]:{server[1]}" if ":" in host else f"{host}:{server[1]}"


# The rule of the configuration that refused a declaration, read from the
# model's English reason, said in the operator's language (decision I-35:
# never the English message alone in the simple mode).
_REASONS: tuple[tuple[str, str], ...] = (
    ("does not terminate TLS", "tls"),
    ("admin_cookie_secure", "cookie"),
    ("must not carry a path", "path"),
    ("is not a valid host name", "host"),
    ("public_base_url must be an http(s) address", "address"),
    ("trusted_proxies", "proxies"),
    ("allowed_hosts", "hosts"),
)


def _message(request: Request, exc: AppError) -> str | UiError:
    t = _t(request)
    field = exc.details.get("field")
    key = f"network.error.{field}"
    if exc.code == "invalid_parameter" and field == "network":
        reasons = [k for needle, k in _REASONS if needle in exc.message]
        said = [t(f"network.error.reason.{k}") for k in reasons] or [t("network.error.network")]
        return " ".join(said)
    return t(key) if key in EN else _error(request, exc)


def _page(
    request: Request,
    *,
    form: dict[str, str] | None = None,
    error: str | UiError | None = None,
    message: str | None = None,
    report: NetworkReport | None = None,
    status_code: int = 200,
) -> HTMLResponse:
    cfg = container.config_manager.config
    network = cfg.network
    values = form or {
        "public_base_url": network.public_base_url or "",
        "behind_proxy": "yes" if network.trusted_proxies or not network.public_base_url else "no",
        "trusted_proxies": ", ".join(network.trusted_proxies) or "127.0.0.1",
        "allowed_hosts": ", ".join(network.allowed_hosts),
    }
    upstream_raw = request.query_params.get("upstream", "") or _default_upstream(request)
    try:
        upstream = snippets.check_upstream(upstream_raw)
    except ValueError:
        upstream = snippets.DEFAULT_UPSTREAM
        error = error or _t(request)("network.error.upstream")
    state = service.state(cfg)
    context: dict[str, Any] = {
        "values": values,
        "state": state,
        "upstream": upstream,
        "snippets": snippets.render_all(network.public_base_url, upstream)
        if network.public_base_url
        else None,
        "report": report.as_dict() if report is not None else state["report"],
        "error": error,
        "message": message,
        "https": network.public_scheme == "https",
        "trust_everyone": network.trusted_proxies == ["*"],
    }
    return _render("network.html", request, status_code=status_code, **context)


@router.get("", response_class=HTMLResponse)
def network_page(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    saved = request.query_params.get("saved") == "1"
    return _page(request, message=_t(request)("network.saved") if saved else None)


@router.post("", response_class=HTMLResponse)
async def network_save(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    form = await _form(request)
    live = container.config_manager.config
    try:
        candidate = service.candidate_config(live, service.Declaration.from_form(form))
        service.refuse_lockout(
            candidate, request.headers.get("host"), raw_peer(request.scope), request.headers.keys()
        )
        publication_service.apply_config(
            candidate,
            base=live,
            note=RevisionNote(
                reason="network declaration (console)", key_id=get_ui_key_id(request)
            ),
        )
    except AppError as exc:
        logger.info("network_declaration_refused", code=exc.code, field=exc.details.get("field"))
        values = {k: form.get(k, "") for k in ("public_base_url", "trusted_proxies")}
        values["behind_proxy"] = form.get("behind_proxy", "no")
        values["allowed_hosts"] = form.get("allowed_hosts", "")
        return _page(request, form=values, error=_message(request, exc), status_code=400)
    logger.warning(
        "network_declared",
        public_base_url=candidate.network.public_base_url,
        trusted_proxies=len(candidate.network.trusted_proxies),
    )
    return RedirectResponse("/admin/ui/network?saved=1", status_code=303)


@router.post("/check", response_class=HTMLResponse)
async def network_check(request: Request) -> Response:
    guard = _require_login(request)
    if guard is not None:
        return guard
    csrf_error = await _enforce_csrf(request)
    if csrf_error is not None:
        return csrf_error
    cfg = container.config_manager.config
    # DNS and one bounded HTTP call (5 s): off the event loop.
    report = await run_in_threadpool(service.run_and_record, cfg)
    logger.info("network_checked", ok=report.ok)
    return _page(request, report=report)
