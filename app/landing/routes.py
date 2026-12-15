"""Landing page routes (Sprint 28 + Sprint 29 i18n).

Serves ``GET /`` and ``GET /about`` with HTML pages that introduce
Silene to non-technical visitors. These pages are rendered server-side
from Jinja2 templates so no JavaScript is required — the same constraint
the operator console already lives under.

Sprint 29 plumbs :mod:`app.i18n` through so the same templates render in
English or French depending on the ``?lang`` query param, an
``silene_lang`` cookie, or the ``Accept-Language`` header. Selecting a
language via ``?lang=fr`` / ``?lang=en`` also writes the cookie so the
preference survives navigation.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app import __version__
from app.dependencies import container
from app.i18n import LANG_COOKIE, SUPPORTED_LANGS, resolve_lang, translator

logger = logging.getLogger("silene.landing")


router = APIRouter(tags=["landing"])

_BRAND = "Silene"

_env = Environment(
    loader=FileSystemLoader(Path(__file__).parent / "templates"),
    autoescape=select_autoescape(["html"]),
)


# The landing page is public and unauthenticated: it must neither reveal
# the backend flavour/version nor let anonymous traffic drive one backend
# call per page view (audit 2026-12, P3.4). Reachability is cached.
_PROBE_TTL_SECONDS = 30.0
_probe_lock = threading.Lock()
_probe_cache: dict[str, Any] = {"adapter": None, "at": 0.0, "reachable": None}


def _backend_reachable() -> bool:
    adapter = container.adapter
    now = time.monotonic()
    with _probe_lock:
        if (
            _probe_cache["adapter"] is adapter
            and _probe_cache["reachable"] is not None
            and now - float(_probe_cache["at"]) < _PROBE_TTL_SECONDS
        ):
            return bool(_probe_cache["reachable"])
    try:
        adapter.detect()
        reachable = True
    except Exception:
        logger.debug("landing_backend_probe_failed", exc_info=True)
        reachable = False
    with _probe_lock:
        _probe_cache.update(adapter=adapter, at=now, reachable=reachable)
    return reachable


def _liveness_status(t: Callable[[str], str]) -> dict[str, Any]:
    """Cheap live-check suitable for a public landing page."""

    reachable = _backend_reachable()
    return {
        "live_label": t("landing.status.online"),
        "live_class": "ok",
        "backend_label": t(
            "landing.status.reachable" if reachable else "landing.status.unreachable"
        ),
        "backend_class": "ok" if reachable else "warn",
    }


def _render(template_name: str, request: Request) -> HTMLResponse:
    lang = resolve_lang(request)
    t = translator(lang)
    template = _env.get_template(template_name)
    html = template.render(
        brand=_BRAND,
        version=__version__,
        lang=lang,
        supported_langs=SUPPORTED_LANGS,
        t=t,
        status=_liveness_status(t),
        oai_enabled=container.config_manager.config.oai.enabled,
    )
    response = HTMLResponse(content=html)
    # Persist the operator's language pick when they used ``?lang=``.
    q = (request.query_params.get("lang") or "").strip().lower()
    if q in SUPPORTED_LANGS:
        # One year, HttpOnly so JS can't read it. SameSite=lax keeps
        # the preference when navigating in from external links.
        response.set_cookie(
            LANG_COOKIE,
            q,
            max_age=365 * 24 * 3600,
            httponly=True,
            samesite="lax",
            # HTTPS-only once the public address is https (spec V1 §4.2).
            secure=container.config.network.public_scheme == "https",
        )
    return response


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
def landing_index(request: Request) -> HTMLResponse:
    return _render("index.html", request)


@router.get("/about", response_class=HTMLResponse, include_in_schema=False)
def landing_about(request: Request) -> HTMLResponse:
    return _render("about.html", request)
