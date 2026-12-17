from __future__ import annotations

import asyncio
import contextlib
import hmac
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import structlog
from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

import app.connectors.registry as connector_registry
from app import __version__
from app.adapters.source_load import log_source_ceiling, log_source_perimeter
from app.admin_api.backups import router as admin_backups_router
from app.admin_api.config_history import router as admin_config_history_router
from app.admin_api.dashboard import router as admin_dashboard_router
from app.admin_api.imports import router as admin_imports_router, submit_source
from app.admin_api.jobs import router as admin_jobs_router
from app.admin_api.keys import router as admin_keys_router
from app.admin_api.mapping import router as admin_mapping_router
from app.admin_api.releases import router as admin_releases_router
from app.admin_api.retirement import router as admin_retirement_router
from app.admin_api.routes import router as admin_router
from app.admin_ui.assistant_routes import router as admin_ui_assistant_router
from app.admin_ui.dashboard_routes import router as admin_ui_dashboard_router
from app.admin_ui.history_routes import router as admin_ui_history_router
from app.admin_ui.maintenance_routes import router as admin_ui_maintenance_router
from app.admin_ui.network_routes import router as admin_ui_network_router
from app.admin_ui.retirement_routes import router as admin_ui_retirement_router
from app.admin_ui.routes import router as admin_ui_router
from app.admin_ui.setup_service import SetupDraftService
from app.auth.subject import PublicShareMiddleware
from app.config.revisions import ServingLock
from app.dependencies import container
from app.env import env_str
from app.errors import AppError, to_error_response
from app.landing.routes import router as landing_router
from app.logging import configure as configure_logging
from app.logging.request_context import get_request_id
from app.metrics import (
    rate_limit_hits,
    render_latest,
    request_count,
    request_duration,
    usage_persist_errors,
)
from app.network.middleware import EdgeMiddleware
from app.public_api.routes import router as public_router
from app.runtime_paths import check_rate_limit_worker_safety, is_production
from app.scheduler import Scheduler
from app.storage.sqlite_store import ImportSource
from app.sync.maintenance import maintain_live
from app.tracing import configure_tracing

configure_logging()
logger = structlog.get_logger("silene.http")

# Multi-worker + in-memory rate limit is a silent security downgrade. Crash
# on prod, warn in dev. Runs at import so uvicorn workers pick it up before
# any request is served.
check_rate_limit_worker_safety()


async def _purge_loop() -> None:
    """Periodically evict expired admin sessions and stale usage events.

    Disabled when ``storage.purge_interval_seconds`` is non-positive. The
    task survives errors: it logs and keeps looping so a transient SQLite
    failure does not silently stop the retention clock.

    Updates ``container.last_purge_state`` in-place so operators can read
    the last tick via ``/admin/v1/storage/stats``. No lock is taken
    because the dict is only written from this single background task
    and read (snapshotted via ``dict()``) from request handlers; that
    is safe under the GIL for the atomic ops we do here.
    """
    storage_cfg = container.config_manager.config.storage
    interval = int(storage_cfg.purge_interval_seconds)
    if interval <= 0:
        logger.info("purge_loop_disabled", interval=interval)
        return

    while True:
        try:
            await asyncio.sleep(interval)
            retention_days = int(
                container.config_manager.config.storage.usage_events_retention_days
            )
            sessions = await run_in_threadpool(container.store.purge_expired_ui_sessions)
            await run_in_threadpool(container.store.purge_expired_setup_drafts)
            # Typed backend secrets of expired drafts go with them.
            await run_in_threadpool(
                SetupDraftService.sweep_expired_secrets,
                container.store.SETUP_DRAFT_MAX_AGE_HOURS,
            )
            events = await run_in_threadpool(
                container.store.purge_usage_events_older_than, retention_days
            )
            container.last_purge_state.update(
                {
                    "last_run_at": time.time(),
                    "sessions_purged": int(sessions),
                    "events_purged": int(events),
                }
            )
            logger.info(
                "purge_loop_tick",
                sessions_purged=sessions,
                events_purged=events,
                retention_days=retention_days,
            )
        except asyncio.CancelledError:
            logger.info("purge_loop_cancelled")
            raise
        except Exception:
            state = container.last_purge_state
            state["errors"] = int(state.get("errors", 0)) + 1
            logger.exception("purge_loop_tick_failed")


def _scheduled_submit(source: ImportSource) -> int:
    return int(submit_source(source).id)


def build_scheduler() -> Scheduler:
    """Due sources become synchronisation jobs, only while the store is on (D-2)."""
    return Scheduler(
        store=lambda: container.store,
        submit=_scheduled_submit,
        is_enabled=lambda: container.config_manager.config.mirror_mode,
        maintain=maintain_live,
        is_halted=lambda: container.jobs.halted is not None,
    )


def refuse_unapplied_restore() -> None:
    """A prepared restore is switched in before the data opens (decision I-33).

    ``silene run``, ``silene start`` and the desktop launcher apply it in
    their pre-start; a process started otherwise (``uvicorn`` alone) finds
    it still there and refuses to serve the state about to be replaced.
    """
    from app.runtime_paths import get_home_dir
    from app.update import restore

    try:
        restore.refuse_if_pending(get_home_dir())
    except AppError as exc:
        logger.error("restore_not_applied", code=exc.code, message=exc.message)
        raise RuntimeError(f"Silene cannot start: {exc.message} (code: {exc.code})") from exc


def prepare_configuration() -> None:
    """The configuration revisions at start (OPS-01, decision I-31).

    An interrupted write is cleaned up; without a revision, the legacy
    file or the seed becomes revision 1 (after a backup when there is
    data). A refusal stops the start with its reason.
    """
    from app.publication import history

    try:
        history.startup()
    except AppError as exc:
        logger.error("config_start_refused", code=exc.code, message=exc.message)
        raise RuntimeError(f"Silene cannot start: {exc.message} (code: {exc.code})") from exc


# A command that writes the configuration (``silene config``, ``silene
# init --force``, a restore's check) holds the serving lock for a moment:
# a starting server waits that long for it, then refuses to start.
SERVING_LOCK_WAIT_SECONDS = 10.0
_SERVING_LOCK_STEP_SECONDS = 0.1


def hold_serving_lock() -> ServingLock:
    """Held while this process serves: ``silene config`` writes only without it.

    Taken shared (several servers of one home may run on POSIX). Still
    held exclusively elsewhere after :data:`SERVING_LOCK_WAIT_SECONDS`, the
    start is refused: serving without it would let a command rewrite the
    configuration under a running server (on Windows, where locks are
    exclusive, another server of this home holds it).
    """
    lock = ServingLock(container.config_manager.store.config_dir)
    deadline = time.monotonic() + SERVING_LOCK_WAIT_SECONDS
    while not lock.acquire(shared=True):
        if time.monotonic() >= deadline:
            logger.error("serving_lock_unavailable", path=str(lock.path))
            raise RuntimeError(
                f"Silene cannot start: the serving lock {lock.path} is held by another "
                "process (a `silene config` or `silene init --force` command, or another "
                "server of this data directory). Wait for it to end, or stop the other "
                "server, then start again (code: serving_lock_unavailable)"
            )
        time.sleep(_SERVING_LOCK_STEP_SECONDS)
    return lock


@contextlib.asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    serving = await asyncio.to_thread(hold_serving_lock)
    try:
        async with _serving():
            yield
    finally:
        serving.release()


@contextlib.asynccontextmanager
async def _serving() -> AsyncIterator[None]:
    # Before anything runs or is served: no restore left to switch in
    # (I-33), then the configuration (I-31).
    await asyncio.to_thread(refuse_unapplied_restore)
    await asyncio.to_thread(prepare_configuration)
    # The effective ceiling of calls to the source, workers counted (I-53).
    await asyncio.to_thread(lambda: log_source_ceiling(container.config))
    # The source's name against its declared perimeter, resolved only (I-60).
    await asyncio.to_thread(lambda: log_source_perimeter(container.config))
    task = asyncio.create_task(_purge_loop())
    scheduler = build_scheduler()
    scheduler.start()
    try:
        yield
    finally:
        await asyncio.to_thread(scheduler.stop)
        # A running job stops at its next page boundary (I-4).
        jobs = container._jobs
        if jobs is not None:
            await asyncio.to_thread(jobs.stop)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


# Hide the interactive explorers in production: they list every route
# (including admin endpoints) and let anonymous callers fingerprint the
# surface. The custom /v1/openapi.json stays on in every environment for
# programmatic clients.
_PROD = is_production()
# Shipped connector profiles are validated before serving anything (I-1):
# a malformed registry file stops the start instead of misreporting levels.
connector_registry.load_registry()
app = FastAPI(
    title="Silene",
    version=__version__,
    docs_url=None if _PROD else "/docs",
    redoc_url=None if _PROD else "/redoc",
    openapi_url=None if _PROD else "/openapi.json",
    lifespan=_lifespan,
)


# Expose the container on ``app.state`` so handlers/tests can take it via
# ``Depends(get_container)`` (see app.dependencies.get_container) instead of
# the module-level singleton. The singleton stays as a back-compat path —
# new code should prefer the Depends flavor to keep routes injectable.
app.state.container = container

# Wire OpenTelemetry traces/spans if configured. No-op when neither
# SILENE_OTEL_ENDPOINT nor OTEL_EXPORTER_OTLP_ENDPOINT is set. Must run before
# the routers are attached so the instrumentation sees every endpoint.
configure_tracing(app)

app.include_router(public_router)
app.include_router(admin_router)
# /admin/v1/config/revisions and /config/import (lot L6-b, I-31, I-32).
app.include_router(admin_config_history_router)
# /admin/v1/backups, /admin/v1/restore, /admin/v1/restart (lot L6-c, I-33, I-34).
app.include_router(admin_backups_router)
# /admin/v1/dashboard and the level C acknowledgement (lot L6-d, §13.1).
app.include_router(admin_dashboard_router)
# /admin/v1/keys lives in its own module (Sprint 13) to keep the CRUD
# surface isolated from the setup/config routes.
app.include_router(admin_keys_router)
# /admin/v1/releases (Sprint 19): installed-version + update-check info.
app.include_router(admin_releases_router)
# /admin/v1/imports (Sprint 22): OAI-PMH import sources + runs.
app.include_router(admin_imports_router)
# /admin/v1/imports/{id}/proposal (lot L4-c): mapping proposal by sample.
app.include_router(admin_mapping_router)
app.include_router(admin_jobs_router)
# /admin/v1/retirement (lot L6-g, §13.4, I-38): unpublish, revoke, stop, delete.
app.include_router(admin_retirement_router)
app.include_router(admin_ui_router)
# /admin/ui (lot L6-d): the dashboard's seven zones.
app.include_router(admin_ui_dashboard_router)
# /admin/ui/setup/connect, /sources/{id}/... (lot L6-f): the simple assistant.
app.include_router(admin_ui_assistant_router)
# /admin/ui/network (lot L7-b): public address, proxies, Host (spec V1 §4.2).
app.include_router(admin_ui_network_router)
# /admin/ui/config/history (lot L6-b): the History page.
app.include_router(admin_ui_history_router)
# /admin/ui/maintenance (lot L6-c): backups and restores.
app.include_router(admin_ui_maintenance_router)
# /admin/ui/retire (lot L6-g, I-38): the « Retirer Silene » page.
app.include_router(admin_ui_retirement_router)
# Sprint 28: public landing page at GET / + /about. Registered after the
# admin routers so operator surfaces keep precedence on name-clashes.
app.include_router(landing_router)
app.mount(
    "/admin-static",
    StaticFiles(directory=Path(__file__).parent / "admin_ui" / "static"),
    name="admin-static",
)
app.mount(
    "/landing-static",
    StaticFiles(directory=Path(__file__).parent / "landing" / "static"),
    name="landing-static",
)


def _configure_cors(app_instance: FastAPI) -> None:
    cors_cfg = container.config_manager.config.cors
    mode = (cors_cfg.mode or "off").lower()
    if mode == "off":
        return
    if mode == "wide_open":
        origins: list[str] = ["*"]
    else:  # allowlist
        origins = [o for o in cors_cfg.allow_origins if o]
        if not origins:
            return
    app_instance.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=cors_cfg.allow_methods or ["GET"],
        allow_headers=cors_cfg.allow_headers or ["x-api-key", "content-type"],
        max_age=600,
    )


_configure_cors(app)


@app.middleware("http")
async def security_headers_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    response = await call_next(request)
    # Baseline hardening for every response.
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    # Admin UI is same-origin only; block framing and cross-origin embedding.
    if request.url.path.startswith("/admin"):
        # Admin pages and API answers carry configuration, keys and usage:
        # never stored by a browser or a shared cache (spec V1, API-01).
        response.headers["Cache-Control"] = "no-store"
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'self'",
        )
    # HSTS is sent by the edge middleware, only when the declared public
    # address is https and the request came over https (spec V1 §4.2,
    # I-18): a plain-HTTP install or transport never asks a browser to pin
    # HTTPS on a name.
    return response


_UNMATCHED_ENDPOINT = "unmatched"
_KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


_CONVERTOR_SUFFIX_RE = re.compile(r":[A-Za-z_]+\}")


def _route_template(request: Request) -> str:
    """Return the path template of the matched route (e.g. ``/v1/records/{id}``).

    Using ``request.url.path`` as a Prometheus label value would explode the
    time-series cardinality whenever a path parameter is present, and any
    scanner probing random URLs would mint one series per probe: requests
    that match no route share the ``unmatched`` label (audit 2026-12, P3.5).
    """
    route = request.scope.get("route")
    path = getattr(route, "path", None) if route is not None else None
    if not path:
        return _UNMATCHED_ENDPOINT
    # ``{record_id:recordid}`` -> ``{record_id}``: convertor names are an
    # implementation detail and must not leak into dashboards.
    return _CONVERTOR_SUFFIX_RE.sub("}", path)


def _method_label(method: str) -> str:
    return method if method in _KNOWN_METHODS else "OTHER"


@app.middleware("http")
async def request_snapshot_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """One frozen state per public request (decision DP-12).

    Configuration, policy, adapter and mapper all come from the snapshot
    taken here, and the publication epoch is noted: a data route that
    finds it moved answers ``503 publication_changed`` instead of a body
    built under a policy that no longer holds.
    """
    if not request.url.path.startswith("/v1/"):
        return await call_next(request)
    token = container.pin()
    try:
        return await call_next(request)
    finally:
        container.unpin(token)


@app.middleware("http")
async def public_auth_lockout_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Short-circuit locked-out IPs on the public API (Sprint 18).

    Counters are only bumped for 401s on ``/v1/*`` so the admin
    surface keeps its own brute-force guard (login rate limiter).
    """
    path = request.url.path
    client_host = request.client.host if request.client else "anonymous"
    lockout = container.public_lockout
    is_public = path.startswith("/v1/")

    if is_public and lockout.is_locked(client_host):
        rate_limit_hits.labels(scope="public_auth_lockout").inc()
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(lockout.window_seconds)},
            content={
                "error": {
                    "code": "rate_limited",
                    "message": "Too many invalid credentials from this IP.",
                    "details": {"scope": "public_auth"},
                    "request_id": get_request_id(request),
                }
            },
        )

    response = await call_next(request)
    if is_public and response.status_code == 401:
        lockout.record_failure(client_host)
    return response


@app.middleware("http")
async def usage_audit_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    started = time.monotonic()
    request_id = get_request_id(request)
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id,
        method=request.method,
        path=request.url.path,
    )

    response = None
    status_code = 500
    error_code: str | None = "unhandled_exception"
    try:
        response = await call_next(request)
        status_code = response.status_code
        error_code = None
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        # Never log the raw API key. Resolve it to the key_id (public label);
        # fall back to the client IP for anonymous or invalid-key traffic.
        # SQLite lookup is off-loaded to the threadpool so this middleware
        # never blocks the event loop (the rest of the app is FastAPI sync
        # routes which are already threadpool-scheduled).
        raw_key = request.headers.get("x-api-key")
        resolved_key_id: str | None = None
        if raw_key:
            try:
                identity = await run_in_threadpool(container.api_keys.get_identity, raw_key)
            except Exception:
                identity = None
                logger.exception("usage_audit_identity_lookup_failed")
            if identity is not None:
                resolved_key_id = identity.key_id
                # Propagate the public key_id into the structlog context so
                # anything logged for the remainder of the request carries
                # it (adapter calls, purge tick, handler exceptions…).
                structlog.contextvars.bind_contextvars(key_id=resolved_key_id)

        client_host = request.client.host if request.client else "anonymous"
        subject = resolved_key_id or client_host
        duration_s = time.monotonic() - started
        latency_ms = int(duration_s * 1000)
        raw_path = request.url.path
        endpoint = _route_template(request)
        method_label = _method_label(request.method)
        status_label = str(status_code)

        # Prometheus counters & histogram — labels use the route template to
        # keep cardinality bounded.
        request_count.labels(endpoint=endpoint, method=method_label, status=status_label).inc()
        request_duration.labels(endpoint=endpoint, method=method_label).observe(duration_s)
        if status_code == 429:
            scope = "public" if raw_path.startswith("/v1/") else "admin"
            rate_limit_hits.labels(scope=scope).inc()

        logger.info(
            "request",
            request_id=request_id,
            method=request.method,
            path=raw_path,
            route=endpoint,
            status_code=status_code,
            latency_ms=latency_ms,
            key_id=resolved_key_id,
            error_code=error_code,
        )

        try:
            await run_in_threadpool(
                container.store.log_usage_event,
                request_id,
                endpoint,
                request.method,
                status_code,
                resolved_key_id,
                str(subject),
                latency_ms,
                error_code,
            )
        except Exception:
            # Storage failure must not hide the original response/exception.
            # Bump the counter so a sustained SQLite outage trips an alert
            # rather than rotting silently behind the `logger.exception`.
            logger.exception("usage_event_persist_failed", request_id=request_id)
            usage_persist_errors.inc()

        structlog.contextvars.clear_contextvars()


def _install_edge_middlewares(app_instance: FastAPI) -> None:
    """Register the network edge (:mod:`app.network.middleware`) OUTERMOST.

    Starlette runs the last-added middleware first. The lockout and audit
    middlewares must read ``request.client`` after a trusted proxy's
    X-Forwarded-For was applied: behind a reverse proxy every client
    otherwise shares the proxy's IP (audit 2026-12, P2.1). The edge reads
    ``network`` from the live configuration on each request, so the network
    assistant applies without a restart. Keep this call after every other
    middleware registration.
    """
    app_instance.add_middleware(
        EdgeMiddleware, network_config=lambda: container.config_manager.config.network
    )


# The per-subject share (decision I-61): outside every middleware that
# answers or buffers, so a place is given back once the whole response,
# a streamed body included, has been sent.
app.add_middleware(PublicShareMiddleware, limiter=lambda: container.public_inflight)
_install_edge_middlewares(app)


@app.get("/metrics")
def metrics(request: Request) -> Response:
    """Expose Prometheus metrics in text exposition format.

    Always protected, in every environment (decision DP-11): the caller
    presents the admin API key (``X-API-Key``) or, when
    ``SILENE_METRICS_TOKEN`` is set, that bearer token.
    """

    expected_token = env_str("METRICS_TOKEN", "").strip()
    auth_header = request.headers.get("authorization", "")
    bearer = ""
    if auth_header.lower().startswith("bearer "):
        bearer = auth_header.split(" ", 1)[1].strip()
    token_ok = bool(expected_token) and hmac.compare_digest(
        bearer.encode(), expected_token.encode()
    )
    if not token_ok and not container.api_keys.validate_admin(request.headers.get("x-api-key")):
        raise AppError(
            "invalid_api_key",
            "/metrics requires the admin API key or the SILENE_METRICS_TOKEN bearer token",
            status_code=401,
        )

    body, content_type = render_latest()
    return Response(content=body, media_type=content_type)


@app.exception_handler(AppError)
async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
    return to_error_response(request, exc)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Uniform JSON 500 that still carries the request id (P3.7).

    Starlette routes this handler through its outermost error middleware,
    after the audit middleware has unwound, so the header is set here.
    """
    request_id = get_request_id(request)
    logger.error("unhandled_exception", request_id=request_id, exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "internal_error",
                "message": "Internal server error",
                "details": {},
                "request_id": request_id,
            }
        },
        headers={"X-Request-ID": request_id},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Where and why only: the submitted value is never echoed (it may be a
    # secret), and a validator's exception object is not JSON.
    errors = [
        {"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": e.get("msg")}
        for e in exc.errors()
    ]
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "invalid_parameter",
                "message": "Validation error",
                "details": {"errors": errors},
                "request_id": get_request_id(request),
            }
        },
    )


@app.get("/v1/openapi.json")
def openapi_json(
    request: Request, x_api_key: str | None = Header(default=None)
) -> dict[str, object]:
    """Return the OpenAPI schema restricted to public surfaces.

    ``/admin/*`` paths are stripped so anonymous callers cannot fingerprint
    the operator surface from the schema (the same reason ``/docs`` is
    hidden in production). Operators who need the full schema can hit
    ``/admin/v1/openapi.json`` with their admin key.

    Component schemas are intentionally *not* pruned: most (Record,
    SearchResponse, error envelopes) are shared across public and admin
    paths, and orphan schemas are cosmetic — they expose shape, not
    routes.

    A caller who passes the publication gate (the same as ``/v1/schema``)
    gets this instance's contract: the parameters the publication approves
    and the source can serve (CON-06). Anyone else gets the generic
    document: no collection, field or capability of this instance, and no
    call to its backend.
    """
    from app.auth.dependencies import authorize_public_caller
    from app.public_api import instance_contract

    schema = app.openapi()
    public_paths = {
        path: ops for path, ops in schema.get("paths", {}).items() if not path.startswith("/admin/")
    }
    filtered = dict(schema)
    filtered["paths"] = public_paths
    if "tags" in filtered:
        filtered["tags"] = [t for t in filtered["tags"] if t.get("name") != "admin"]
    try:
        authorize_public_caller(request, x_api_key, "search")
    except AppError:
        return filtered
    # The instance's own contract: the parameters its publication approves,
    # minus what its source cannot serve (CON-06).
    contract = instance_contract.instance_openapi(
        filtered, container.config, instance_contract.absent_capabilities()
    )
    container.revalidate()
    return contract
