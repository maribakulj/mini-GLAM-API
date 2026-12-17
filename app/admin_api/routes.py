from __future__ import annotations

from dataclasses import asdict
from typing import Any

import yaml
from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.adapters.source_load import source_ceiling
from app.admin_api.config_history import admin_key_id
from app.auth.dependencies import require_admin_key
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.dependencies import container
from app.errors import AppError
from app.publication.service import apply_config, reassess, resume, suspend

router = APIRouter(prefix="/admin/v1", tags=["admin"], dependencies=[Depends(require_admin_key)])


@router.post("/setup/detect")
def detect() -> dict[str, object]:
    """Probe the backend and return its detected version metadata."""
    return container.adapter.detect()


class IdentifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(max_length=2048)


@router.post("/setup/identify")
def identify(payload: IdentifyRequest) -> dict[str, object]:
    """Recognise what answers at ``url`` (spec V1 §6.2, lot L2-c).

    Bounded probes (CON-03), no credentials, evidence without bodies.
    Admin-only: an anonymous caller must never make Silene probe a URL.
    """
    from app.connectors.detection import detect as run_detection

    result = run_detection(payload.url)
    return {
        "url": result.target.url,
        "class": result.detection_class,
        "candidates": [
            {"product": c.product, "class": c.detection_class, "version": c.version}
            for c in result.candidates
        ],
        "evidence": [ev.as_dict() for ev in result.evidence],
        "requests": result.requests_made,
        "budget_exhausted": result.budget_exhausted,
        "notes": list(result.notes),
    }


@router.post("/setup/scan-fields")
def scan_fields() -> dict[str, object]:
    """Return the backend index mapping for field discovery."""
    return container.adapter.scan_fields()


@router.post("/setup/create-config")
def create_config(
    payload: dict[str, object] = Body(default_factory=dict),
    key_id: str | None = Depends(admin_key_id),
) -> dict[str, object]:
    """Replace the current configuration with ``payload`` (validated)."""
    cfg = _validated(payload or {})
    warnings = apply_config(
        cfg, note=RevisionNote(reason="POST /admin/v1/setup/create-config", key_id=key_id)
    )
    return {"status": "created", "warnings": [w.message for w in warnings]}


@router.get("/config")
def get_config() -> dict[str, object]:
    """Return the current configuration with secrets masked.

    Admins see which secrets are configured (``"***"`` sentinel) without
    receiving the cleartext values. The canonical redaction registry
    lives on :class:`ConfigManager` and is shared with the YAML save
    path so the two cannot drift.
    """
    data = container.config_manager.config.model_dump(mode="python")
    return container.config_manager.redact(data, mask=True)


@router.put("/config")
def put_config(
    payload: dict[str, object], key_id: str | None = Depends(admin_key_id)
) -> dict[str, object]:
    """Persist a full configuration replacement.

    Same path as the wizard's publish button (spec V1 §12.1): the
    publication revision is server-managed and a configuration that
    serves records is checked against the index first.
    """
    warnings = apply_config(
        _validated(payload), note=RevisionNote(reason="PUT /admin/v1/config", key_id=key_id)
    )
    return {"status": "updated", "warnings": [w.message for w in warnings]}


def _validated(payload: dict[str, object]) -> AppConfig:
    try:
        return AppConfig.model_validate(payload)
    except ValidationError as exc:
        # An invalid document is the caller's error, not a 500.
        raise AppError(
            "invalid_parameter",
            "Configuration is invalid",
            {"errors": exc.errors(include_url=False, include_input=False, include_context=False)},
            status_code=400,
        ) from exc


@router.get("/publication")
def publication_state() -> dict[str, object]:
    """Publication status, revision and the status a resume would restore."""
    pub = container.config_manager.config.publication
    return {
        "status": pub.status,
        "revision": pub.revision,
        # The configuration revision this publication belongs to (OPS-01).
        "config_revision": container.config_manager.revision,
        "resume_status": pub.resume_status,
        "suspension_reason": pub.suspension_reason,
    }


def _support_level_payload() -> dict[str, object]:
    pub = container.config_manager.config.publication
    record = container.support_assessment
    return {
        "assessment": record.as_dict() if record is not None else None,
        "level_override": (
            pub.level_override.model_dump(mode="json") if pub.level_override is not None else None
        ),
        "publication": {"status": pub.status, "suspension_reason": pub.suspension_reason},
    }


@router.get("/support-level")
def support_level_state() -> dict[str, object]:
    """Last support-level assessment (A-D, decision I-2) and its acknowledgement."""
    return _support_level_payload()


@router.post("/support-level/check")
def support_level_check() -> dict[str, object]:
    """Measure the source's level now; a serving publication at D is suspended."""
    reassess()
    return _support_level_payload()


@router.post("/publication/suspend")
def publication_suspend(key_id: str | None = Depends(admin_key_id)) -> dict[str, object]:
    """Emergency unpublication (SEC-05): all public surfaces answer 503 at once."""
    pub = suspend(key_id=key_id).publication
    return {"status": pub.status, "revision": pub.revision, "resume_status": pub.resume_status}


@router.post("/publication/resume")
def publication_resume(key_id: str | None = Depends(admin_key_id)) -> dict[str, object]:
    """Restore the publication status in force before the suspension."""
    cfg, warnings = resume(key_id=key_id)
    pub = cfg.publication
    return {
        "status": pub.status,
        "revision": pub.revision,
        "warnings": [w.message for w in warnings],
    }


@router.post("/config/validate")
def validate_config(payload: dict[str, object]) -> dict[str, object]:
    """Dry-run validation for a candidate configuration payload."""
    ok, error = container.config_manager.validate_data(payload)
    return {"valid": ok, "error": error}


@router.post("/test-query")
def test_query(request: Request) -> dict[str, object]:
    """Translate the provided query into the backend DSL without executing it.

    The translation includes the publication scope, exactly as a public
    request would send it (D-4).
    """
    nq = container.policy.parse(request)
    return {"translated": container.adapter.translate_query(container.publication.authorize(nq))}


@router.get("/debug/translate")
def debug_translate(request: Request) -> dict[str, object]:
    """Inspect how a query string would be parsed and translated.

    Mirrors ``/admin/v1/test-query`` but accepts the same GET query-string
    an operator would actually reproduce (``/v1/search?q=…``). Returns the
    normalized query, the ETag cache key, and the backend DSL the adapter
    would send — without touching the backend. Useful when a caller
    reports unexpected results and you want to eyeball the pipeline.
    """
    nq = container.policy.parse(request)
    return {
        "normalized": nq.model_dump(mode="python"),
        "cache_key": container.policy.compute_cache_key(nq),
        "translated": container.adapter.translate_query(container.publication.authorize(nq)),
    }


@router.get("/usage")
def usage_events(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> dict[str, object]:
    """Paginated listing of recent usage events."""
    events = container.store.list_recent_usage_events(limit=limit, offset=offset)
    return {
        "total": container.store.count_usage_events(),
        "limit": limit,
        "offset": offset,
        "events": [asdict(e) for e in events],
    }


@router.get("/status")
def status() -> dict[str, object]:
    """Aggregate backend + mapping health for operator dashboards."""
    cfg = container.config_manager.config
    probe_doc = {"id": "probe", "type": "record"}
    mapping = container.mapping_health.classify(cfg.mapping, probe_doc)
    if any(v == "missing" for v in mapping.values()):
        raise AppError(
            "configuration_error",
            "Mapping has missing required/recommended sources",
            {"mapping": mapping},
            500,
        )
    # Backend detail lives here, behind the admin key: the anonymous
    # ``/v1/readyz`` only says ready / not ready (spec V1, OPS-05).
    try:
        backend: dict[str, Any] = {"health": container.adapter.health()}
    except AppError as exc:
        backend = {"error": {"code": exc.code, "message": exc.message}}
    backend["index_ready"] = container.adapter.ready()
    # Direct mode: the ceiling of calls to the source beside its effective
    # value (workers x setting), and the breaker's state (decision I-53).
    ceiling = source_ceiling(cfg)
    if ceiling is not None:
        backend["concurrency"] = ceiling
    breaker = getattr(container.adapter, "breaker", None)
    if breaker is not None:
        backend["circuit_breaker"] = breaker.state
    from app.maintenance.credentials import missing_credentials

    body: dict[str, object] = {
        "status": "ok",
        "sources": container.adapter.list_sources(),
        "mapping": mapping,
        "backend": backend,
        # A restored backup holds no secret: "credentials to re-enter" (I-10).
        "credentials": {"missing": missing_credentials(cfg)},
    }
    if cfg.mirror_mode:
        body["mirror"] = _mirror_status(cfg)
    return body


def _mirror_status(cfg: Any) -> dict[str, object]:
    """Each published source: serving, rebuilding, to resynchronise or re-upload,
    visibility stale; with its visibility check and deadline (I-6, I-15)."""
    from app.sync.maintenance import source_states

    try:
        generations = container.mirror_store.active_generations()
    except AppError as exc:
        return {"error": {"code": exc.code, "message": exc.message}}
    busy = {j.source_id for j in container.jobs.repository.unfinished()}
    kinds = {s.id: s.kind for s in container.store.list_import_sources()}
    states = source_states(cfg, generations, kinds=kinds, busy=busy)
    return {"sources": [s.as_dict() for s in states]}


@router.get("/logs")
def logs(
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    endpoint: str | None = Query(None),
    status_min: int | None = Query(None, ge=100, le=599),
    status_max: int | None = Query(None, ge=100, le=599),
    since: str | None = Query(None, description="ISO-8601 timestamp (inclusive lower bound)"),
    until: str | None = Query(None, description="ISO-8601 timestamp (inclusive upper bound)"),
    key_id: str | None = Query(None, description="Filter by api_key_id (public label)"),
) -> dict[str, object]:
    """Filterable structured-log query (SPECS §13.12).

    Wraps ``usage_events`` with the fields an operator actually needs
    during an incident: a time window, a status range, an endpoint or
    a specific caller. Omit every filter for a plain "tail" view.
    """
    events, total = container.store.query_usage_events(
        limit=limit,
        offset=offset,
        endpoint=endpoint,
        status_min=status_min,
        status_max=status_max,
        since=since,
        until=until,
        key_id=key_id,
    )
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "filters": {
            "endpoint": endpoint,
            "status_min": status_min,
            "status_max": status_max,
            "since": since,
            "until": until,
            "key_id": key_id,
        },
        "events": [asdict(e) for e in events],
    }


@router.get("/export-config", response_class=PlainTextResponse)
def export_config() -> PlainTextResponse:
    """Return the active configuration as YAML (secrets redacted).

    The ``ConfigManager.save()`` redaction list is reused: inline
    backend credentials and the bootstrap key never leave the process.
    Operators can commit the output to a config repo or feed it back
    into ``POST /admin/v1/import-config`` on a peer node.
    """
    cfg_dict = container.config_manager.config.model_dump(mode="python")
    redacted = container.config_manager.redact(cfg_dict, mask=False)
    body = yaml.safe_dump(redacted, sort_keys=False)
    headers = {"content-disposition": "attachment; filename=silene-config.yaml"}
    return PlainTextResponse(
        content=body, media_type="application/yaml; charset=utf-8", headers=headers
    )


@router.post("/import-config")
def import_config(
    request: Request,
    payload: dict[str, object] | None = Body(default=None),
    key_id: str | None = Depends(admin_key_id),
) -> dict[str, object]:
    """Replace the active configuration from a YAML or JSON body.

    Accepts ``application/json`` (Pydantic-style dict) or
    ``application/yaml`` (raw text). Validation runs before the
    container swap, so a bad payload leaves the running service on
    its previous config.
    """
    # We accept ``application/json`` directly (FastAPI populates
    # ``payload`` from the body). For YAML, operators can pipe
    # ``yaml.safe_load`` client-side or go through /admin/ui/config.
    if payload is None:
        raise AppError(
            "invalid_parameter",
            "Request body is empty — send JSON with the new config.",
            {"hint": "POST application/json with the config dict"},
            status_code=400,
        )
    # Same validation as PUT /config; the error lists field paths only,
    # never the submitted values (a backend password included).
    warnings = apply_config(
        _validated(payload),
        note=RevisionNote(reason="POST /admin/v1/import-config", key_id=key_id),
    )
    return {"status": "imported", "warnings": [w.message for w in warnings]}


@router.get("/openapi.json")
def admin_openapi_json(request: Request) -> dict[str, object]:
    """Return the full OpenAPI schema, including ``/admin/*`` paths.

    The public ``/v1/openapi.json`` filters admin paths out so anonymous
    callers cannot fingerprint the operator surface; admins with a valid
    key get the unfiltered view here for debugging and integration work.
    """
    return request.app.openapi()


@router.get("/storage/stats")
def storage_stats() -> dict[str, object]:
    """Row counts, on-disk size, schema version and last purge snapshot.

    Intended for capacity planning and retention sanity checks. No secret
    material is returned — only structural counters and aggregate bytes.
    """
    stats = container.store.storage_stats()
    cfg = container.config_manager.config.storage
    # Sprint 10 cleanup: read the purge snapshot off the container
    # instead of reaching back into app.main.
    stats["last_purge"] = dict(container.last_purge_state)
    stats["retention_days"] = cfg.usage_events_retention_days
    stats["purge_interval_seconds"] = cfg.purge_interval_seconds
    return stats
