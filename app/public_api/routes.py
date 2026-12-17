from __future__ import annotations

import csv
import io
import json
import threading
import time
from typing import Any

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import PlainTextResponse, RedirectResponse
from starlette.convertors import Convertor, register_url_convertor

from app.auth.dependencies import (
    authorize_public_caller,
    enforce_public_auth,
    public_subject,
    require_capability,
)
from app.dependencies import container
from app.errors import AppError
from app.http_cache import cacheable_response, json_body
from app.mappers.schema_mapper import is_safe_public_url
from app.public_api import instance_contract
from app.public_api.jsonld import JSONLD_MEDIA_TYPE, record_to_jsonld, search_to_jsonld
from app.publication.models import SERVING_STATUSES
from app.query_policy.capabilities import require as require_source_capability
from app.schemas.error import (
    ERROR_RESPONSES,
    MANIFEST_RESPONSES,
    OAI_RESPONSES,
    RECORD_RESPONSES,
    SEARCH_RESPONSES,
)
from app.schemas.record import Record, SearchResponse


def _source_can(capability: str) -> None:
    """Refuse a surface the source cannot serve (CON-06).

    Called once the caller is authorized and the request validated, so
    neither an unauthorized caller nor an invalid request reaches the
    source to learn what it can do.
    """
    require_source_capability(capability, container.source_capabilities())


class _RecordIdConvertor(Convertor[str]):
    """Match a whole record id, slashes and control characters included.

    Record ids are opaque backend identifiers that may contain ``/`` (ARK,
    Handle, ``prefix/local`` schemes). Starlette's builtin ``path`` convertor
    uses ``.*``, which stops at a newline and would turn ``a%0Ab`` into a
    routing 404 instead of the explicit 400 the query policy returns for
    control characters, so the class is ``[\\s\\S]``.
    """

    regex = r"[\s\S]+"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


register_url_convertor("recordid", _RecordIdConvertor())

router = APIRouter(prefix="/v1", tags=["public"], responses=ERROR_RESPONSES)

# Delay suggested to OAI-PMH harvesters when the backend is down.
OAI_RETRY_AFTER_SECONDS = 60


# Columns surfaced in the CSV export for /v1/search. Keeping the list
# deterministic (and intentionally flat) lets a GLAM consumer pipe the
# response into a spreadsheet without parsing nested JSON.
_CSV_COLUMNS: tuple[str, ...] = (
    "id",
    "type",
    "title",
    "subtitle",
    "description",
    "creators",
    "languages",
    "subjects",
    "collection",
    "holding_institution",
)


# A cell starting with one of these is evaluated as a formula by
# spreadsheet software (CSV injection): such cells get a leading quote.
_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(record: Record, column: str) -> str:
    value: Any = getattr(record, column, "")
    if value is None:
        return ""
    if isinstance(value, list):
        text = "; ".join(str(v) for v in value if v)
    elif hasattr(value, "model_dump"):
        dumped = value.model_dump()
        # Prefer a "label" if present (LabelRef), fall back to the raw id.
        text = str(dumped.get("label") or dumped.get("id") or "")
    else:
        text = str(value)
    if text.startswith(_CSV_FORMULA_PREFIXES):
        return "'" + text
    return text


def _render_csv(results: list[Record]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, quoting=csv.QUOTE_MINIMAL)
    writer.writerow(_CSV_COLUMNS)
    for record in results:
        writer.writerow([_csv_cell(record, col) for col in _CSV_COLUMNS])
    return buffer.getvalue()


@router.get("/livez")
def livez() -> dict[str, str]:
    """Liveness probe: does the process respond?

    Minimal by design — returns a constant body. Safe to expose publicly;
    no internal state leaks.
    """
    return {"status": "ok"}


# Delay suggested to probes and clients while the service is not ready.


# Readiness answers are reused this long: an anonymous flood of probes costs
# the backend at most one search per period (L0-bis review).
READINESS_CACHE_SECONDS = 5.0
_readiness_lock = threading.Lock()
_readiness: dict[str, Any] = {"adapter": None, "at": 0.0, "ready": False}


def _backend_ready() -> bool:
    adapter = container.adapter
    with _readiness_lock:  # one probe in flight; the others reuse its answer
        now = time.monotonic()
        fresh = now - float(_readiness["at"]) < READINESS_CACHE_SECONDS
        if _readiness["adapter"] is adapter and fresh:
            return bool(_readiness["ready"])
        ready = adapter.ready()
        _readiness.update({"adapter": adapter, "at": time.monotonic(), "ready": ready})
        return ready


@router.get("/readyz")
def readyz() -> dict[str, str]:
    """Readiness probe: can the service answer search traffic now?

    Anonymous, for load balancers and orchestrators, so it tells nothing
    about the backend beyond ready / not ready (spec V1, OPS-05): 503 when
    the configured index cannot answer a search. The answer is cached
    for a few seconds. Backend detail stays behind the admin API
    (``/admin/v1/status``). A publication that does not serve (not
    published yet, or suspended) is not ready either, and the source is
    not asked (decision I-59, spec V1 OPS-05): its public surfaces answer
    503 or nothing.
    """
    if container.config.publication.status not in SERVING_STATUSES or not _backend_ready():
        raise AppError(
            "not_ready",
            "Service not ready",
            status_code=503,
        )
    return {"status": "ready"}


@router.get(
    "/search",
    response_model=SearchResponse,
    response_model_exclude_none=False,
    responses=SEARCH_RESPONSES,
)
def search(
    request: Request,
    response: Response,
    _: None = Depends(enforce_public_auth),
) -> Response:
    """Run a full-text search.

    Applies the security profile (page size, facet allowlist, depth limit) before
    forwarding a single call to the backend; aggregations are extracted from the
    same response when the caller requested facets.

    ``format=csv`` switches the response to ``text/csv`` with a fixed,
    spreadsheet-friendly column set (no facet payload). The query-policy
    engine accepts and validates the parameter.

    ``include_fields`` (sparse fieldsets, JSON only) keeps each result
    limited to the requested fields plus the structural ``id`` / ``type``
    keys. CSV exports use their own fixed column set; JSON-LD keeps the
    full shape so the ``@context`` mapping stays consistent.
    """
    explicit = request.query_params.get("format")
    fmt = (explicit or "json").lower()
    # Accept-header negotiation applies only when ``format`` is absent: an
    # explicit ``format=json`` wins over the Accept header (it used to be
    # overridden; review, finding 16).
    if explicit is None and JSONLD_MEDIA_TYPE in request.headers.get("accept", ""):
        fmt = "jsonld"
    if fmt not in {"json", "csv", "jsonld"}:
        raise AppError(
            "invalid_parameter",
            "format must be one of json|csv|jsonld",
            {"format": fmt},
        )

    if fmt == "csv":
        require_capability(request, "csv")
    nq = container.policy.parse(request, container.source_capabilities)
    # The backend is always queried: the ETag is a digest of the rendered
    # representation, so a revalidation sees writes made outside Silene too
    # (phase 2, R2.11, decision DP-3). The query carries the publication
    # scope, enforced by the backend (lot L1).
    page = container.adapter.search(container.publication.authorize(nq))
    results = [container.record_view.map_record(doc) for doc in page.documents]

    if fmt == "csv":
        return cacheable_response(
            request,
            kind="search",
            body=_render_csv(results).encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="search.csv"'},
        )

    facets = {name: dict(counts) for name, counts in page.facets.items()} if nq.facets else {}
    total_value = page.total
    if fmt == "jsonld":
        body_payload = search_to_jsonld(
            results,
            total=total_value,
            page=nq.page,
            page_size=nq.page_size,
            facets=facets,
        )
        return cacheable_response(
            request,
            kind="search",
            body=json.dumps(body_payload).encode("utf-8"),
            media_type=JSONLD_MEDIA_TYPE,
        )
    if nq.include_fields:
        # Sparse-fieldset mode: bypass SearchResponse so the pruned Record
        # defaults are not backfilled. ``id`` + ``type`` are structural.
        allowed_keys = set(nq.include_fields) | {"id", "type"}
        envelope: dict[str, Any] = {
            "total": total_value,
            "page": nq.page,
            "page_size": nq.page_size,
            "results": [r.model_dump(include=allowed_keys, mode="json") for r in results],
            "facets": facets,
        }
    else:
        envelope = SearchResponse(
            total=total_value,
            page=nq.page,
            page_size=nq.page_size,
            results=results,
            facets=facets,
        ).model_dump(mode="json")
    return cacheable_response(
        request, kind="search", body=json_body(envelope), media_type="application/json"
    )


@router.get("/records/{record_id:recordid}", responses=RECORD_RESPONSES)
def get_record(
    record_id: str,
    request: Request,
    response: Response,
    _: None = Depends(enforce_public_auth),
) -> Response:
    """Fetch a single record by identifier.

    Accepts ``application/ld+json`` via the ``Accept`` header to return a
    JSON-LD projection of the record. The default flavor is the standard
    JSON shape documented in the :class:`~app.schemas.record.Record`
    component.
    """
    container.policy.validate_record_id(record_id)
    _source_can("lookup")
    record_fmt = "jsonld" if JSONLD_MEDIA_TYPE in request.headers.get("accept", "") else "json"
    # Out of scope and missing are the same 404 (SEC-03).
    raw = container.adapter.get_record(record_id, container.publication.scope())
    if raw is None:
        raise AppError("not_found", "Record not found", status_code=404)
    # map_record raises AppError("bad_gateway", 502) if the backend record
    # is missing a usable id.
    record = container.record_view.map_record(raw)
    if record_fmt == "jsonld":
        return cacheable_response(
            request,
            kind="record",
            body=json.dumps(record_to_jsonld(record)).encode("utf-8"),
            media_type=JSONLD_MEDIA_TYPE,
        )
    return cacheable_response(
        request,
        kind="record",
        body=json_body(record.model_dump(mode="json")),
        media_type="application/json",
    )


@router.get("/facets")
def facets(
    request: Request,
    response: Response,
    _: None = Depends(enforce_public_auth),
) -> Response:
    """Return facet counts only (no hits), useful for sidebar UIs."""
    nq = container.policy.parse(request, container.source_capabilities)
    _source_can("facets")
    body = json_body({"facets": container.adapter.get_facets(container.publication.authorize(nq))})
    return cacheable_response(request, kind="facets", body=body, media_type="application/json")


@router.get("/suggest")
def suggest(
    request: Request,
    _: None = Depends(enforce_public_auth),
) -> dict[str, object]:
    """Autocomplete suggestions for ``q`` on the field approved for ``suggest``.

    Returns up to ``limit`` (default 10, max 25) distinct values. The
    backend finds candidate records within the publication scope; each
    value is read through the mapper, so a suggestion is exactly what the
    published record shows (spec V1 §8, SEC-03). 404 when no field is
    approved for suggestions.
    """
    prefix, limit = container.policy.parse_suggest(request)
    _source_can("suggest")
    authorized = container.publication.authorize_suggestion(prefix, limit)
    source = container.config.suggest_source()
    public_field = source[0] if source else ""
    wanted = prefix.lower()
    seen: list[str] = []
    for document in container.adapter.suggest(authorized):
        for value in container.record_view.field_values(public_field, document):
            lowered = value.lower()
            matches = lowered.startswith(wanted) or any(
                word.startswith(wanted) for word in lowered.split()
            )
            if matches and value not in seen:
                seen.append(value)
    container.revalidate()
    return {"q": prefix, "suggestions": seen[:limit]}


@router.get("/auth/whoami")
def whoami(
    request: Request,
    x_api_key: str | None = Header(default=None),
) -> dict[str, object]:
    """Return metadata about the API key carried on the current request.

    Gated like every public route (lot L1): ``503`` while nothing is
    published or the publication is suspended, ``401`` for an invalid
    key or an anonymous caller of a keyed publication, ``403`` for an
    admin key, and rate-limited (otherwise a free oracle for guessing
    keys). No capability is needed: it reports what the caller may do.
    The raw secret is never echoed back.
    """
    identity = authorize_public_caller(request, x_api_key, None)
    publication = container.config.publication
    if identity is None:
        return {
            "authenticated": False,
            # The subject of the quota and the share (decision I-61).
            "subject": public_subject(request, None),
            "capabilities": list(publication.anonymous_capabilities),
            "publication": publication.status,
        }
    return {
        "authenticated": True,
        "key_id": identity.key_id,
        "status": identity.status,
        "created_at": identity.created_at,
        "last_used_at": identity.last_used_at,
        "capabilities": list(identity.capabilities),
        "publication": publication.status,
    }


# ---------------------------------------------------------------------------
# Optional V1 endpoints (SPECS.md §12). /collections and /schema are active.
# /suggest and /manifest/{id} were removed in Sprint 5: they were declared-
# but-501 placeholders that only padded the OpenAPI surface. Add them back
# here when their backend plumbing lands so the public contract stays honest.
# ---------------------------------------------------------------------------


@router.get("/collections")
def collections(_: None = Depends(enforce_public_auth)) -> dict[str, object]:
    """Return publicly exposed collections (SPECS §12.1).

    Published from config, never from the backend: the raw index name is
    an internal detail (audit 2026-12, P3.4).
    """
    published = container.config.publication.published_collections()
    container.revalidate()
    return {"collections": [{"id": c.id, "label": c.label} for c in published]}


@router.get(
    "/manifest/{record_id:recordid}",
    responses=MANIFEST_RESPONSES,
    response_class=RedirectResponse,
    status_code=302,
)
def iiif_manifest_redirect(
    record_id: str,
    _: None = Depends(enforce_public_auth),
) -> RedirectResponse:
    """Redirect to the IIIF manifest URL of ``record_id`` (SPECS §12.3).

    Sprint 23 restores this endpoint as a **302 redirect**: Silene
    does not host or generate IIIF manifests, but a museum that
    mapped the ``links.iiif_manifest`` field gets a stable, public
    pointer to the upstream manifest. Returns 404 when the record
    has no IIIF link in its mapping or the record itself is missing.
    """
    container.policy.validate_record_id(record_id)
    _source_can("lookup")
    raw = container.adapter.get_record(record_id, container.publication.scope())
    if raw is None:
        raise AppError(
            "not_found",
            f"Record {record_id!r} not found",
            {"record_id": record_id},
            status_code=404,
        )
    record = container.record_view.map_record(raw)
    target = record.links.iiif_manifest
    if not target:
        raise AppError(
            "not_found",
            "Record has no IIIF manifest link",
            {"record_id": record_id, "hint": "map links.iiif_manifest in your config"},
            status_code=404,
        )
    # The mapper only lets clean http(s) links through; check again here
    # so the redirect can never point anywhere else (L0-bis).
    if not is_safe_public_url(target):
        raise AppError(
            "not_found",
            "Record has no usable IIIF manifest link",
            {"record_id": record_id},
            status_code=404,
        )
    container.revalidate()
    return RedirectResponse(url=target, status_code=302)


@router.get("/schema")
def public_schema(_: None = Depends(enforce_public_auth)) -> dict[str, object]:
    """Return the published schema (SPECS §12.4, spec V1 §8.2, CON-06).

    Only fields approved for display, each with the uses it is approved
    for: an unpublished field is not even named. A parameter the source
    cannot serve is not listed either; ``unavailable`` names the missing
    capabilities.
    """
    cfg = container.config
    payload = instance_contract.schema_payload(cfg, instance_contract.absent_capabilities())
    container.revalidate()
    return payload


# ---------------------------------------------------------------------------
# Outbound OAI-PMH provider (Sprint 27)
# ---------------------------------------------------------------------------


@router.get("/oai", responses=OAI_RESPONSES, response_class=Response)
def oai_pmh_endpoint(request: Request, x_api_key: str | None = Header(default=None)) -> Response:
    """OAI-PMH 2.0 provider at ``/v1/oai``.

    Opt-in (``oai.enabled``) and subject to the publication gate (status,
    the ``oai`` capability) and the rate limit. The handler lives in :mod:`app.oai_provider`; this thin
    wrapper reconstructs the request URL for the ``<request>`` element
    and returns the XML body with the canonical content type. A backend
    outage is answered with ``503`` + ``Retry-After`` (OAI-PMH §3.1.2.2
    flow control), never with an OAI error that would make the harvester
    drop its resumption token.
    """

    from app.network.links import public_origin
    from app.oai_provider import build_request_url, handle

    if not container.config.oai.enabled:
        # The publication gate first, so the answer is the same as on any
        # other public route (503 while unpublished, 401 for a bad key).
        authorize_public_caller(request, x_api_key, None)
        raise AppError("not_found", "OAI-PMH provider is disabled", status_code=404)
    # Same gate as every other public read, with the ``oai`` capability.
    authorize_public_caller(request, x_api_key, "oai")
    # A harvest lists every record in scope: the source must enumerate.
    _source_can("enumeration")

    # The declared public address, never an arbitrary Host (spec V1 §4.2,
    # decision I-16: no separate OAI base URL).
    request_url = build_request_url(
        origin=public_origin(request, container.config.network), path=str(request.url.path)
    )
    try:
        body = handle(
            request_url=request_url,
            query_params=dict(request.query_params),
            query_items=list(request.query_params.multi_items()),
        )
    except AppError as exc:
        if exc.status_code != 503:
            raise
        return PlainTextResponse(
            "The repository backend is temporarily unavailable; retry later.",
            status_code=503,
            # The error's own delay when it knows one (``store_busy``: 5 s).
            headers={"Retry-After": exc.headers.get("Retry-After", str(OAI_RETRY_AFTER_SECONDS))},
        )
    container.revalidate()
    return Response(content=body, media_type="text/xml; charset=utf-8")
