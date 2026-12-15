"""Admin REST endpoints for batch importers.

Sprint 22 shipped OAI-PMH / Dublin Core.
Sprint 24 adds OAI-PMH / LIDO and flat-file LIDO by discriminating
on :data:`app.importers.SUPPORTED_KINDS`. The Pydantic payload
validates the kind on the way in so storage never sees an unknown
value; the per-kind dispatch then lives in :mod:`app.importers`.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.auth.dependencies import require_admin_key
from app.dependencies import container
from app.errors import AppError
from app.importers import OAIPMH_KINDS
from app.importers.oaipmh import identify as oai_identify

router = APIRouter(
    prefix="/admin/v1/imports",
    tags=["admin", "imports"],
    dependencies=[Depends(require_admin_key)],
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateImportSourceRequest(_StrictModel):
    label: str = Field(..., min_length=1, max_length=128)
    # ``url`` holds the OAI-PMH base URL for the oaipmh_* kinds and the
    # absolute filesystem path for every ``*_file`` kind. The dispatcher
    # in :mod:`app.importers` interprets it per kind.
    kind: Literal[
        "oaipmh",
        "oaipmh_lido",
        "oaipmh_marcxml",
        "oaipmh_ead",
        "lido_file",
        "marc_file",
        "marcxml_file",
        "csv_file",
        "ead_file",
    ] = "oaipmh"
    url: str = Field(..., min_length=1, max_length=2048)
    # For OAI-PMH kinds this is the metadataPrefix; for MARC kinds the
    # flavor (``marc21`` / ``unimarc``); for CSV the file encoding.
    # Omitted / empty means "use the kind's default" (``oai_dc``,
    # ``lido``, ``ead``, ``marc21``, UTF-8) — see normalize_metadata_prefix.
    metadata_prefix: str | None = Field(default=None, max_length=64)
    set_spec: str | None = Field(default=None, max_length=256)
    schema_profile: Literal["library", "museum", "archive", "custom"] = "library"
    # Sprint 27: optional cadence for the background scheduler. ``None``
    # means manual-only (the default and only behaviour pre-Sprint-27).
    schedule: Literal["hourly", "6h", "daily", "weekly"] | None = None


class ImportSourceResponse(_StrictModel):
    id: int
    label: str
    kind: str
    url: str | None
    metadata_prefix: str | None
    set_spec: str | None
    schema_profile: str
    created_at: str
    last_run_at: str | None = None
    schedule: str | None = None
    next_run_at: str | None = None


def _serialize_source(src: Any) -> ImportSourceResponse:
    return ImportSourceResponse(**asdict(src))


@router.get("", response_model=list[ImportSourceResponse])
def list_sources() -> list[ImportSourceResponse]:
    return [_serialize_source(s) for s in container.store.list_import_sources()]


@router.post("", response_model=ImportSourceResponse, status_code=201)
def create_source(payload: CreateImportSourceRequest) -> ImportSourceResponse:
    from app.importers import normalize_metadata_prefix
    from app.scheduler import compute_next_run_at

    try:
        metadata_prefix = normalize_metadata_prefix(payload.kind, payload.metadata_prefix)
    except ValueError as exc:
        raise AppError(
            "invalid_parameter", str(exc), {"field": "metadata_prefix"}, status_code=400
        ) from exc
    next_run_at = compute_next_run_at(payload.schedule) if payload.schedule else None
    src = container.store.add_import_source(
        label=payload.label,
        kind=payload.kind,
        url=payload.url,
        metadata_prefix=metadata_prefix,
        set_spec=payload.set_spec,
        schema_profile=payload.schema_profile,
        schedule=payload.schedule,
        next_run_at=next_run_at,
    )
    return _serialize_source(src)


@router.get("/{source_id}", response_model=ImportSourceResponse)
def get_source(source_id: int) -> ImportSourceResponse:
    src = container.store.get_import_source(source_id)
    if src is None:
        raise AppError(
            "not_found",
            f"Unknown import source: {source_id}",
            {"source_id": source_id},
            status_code=404,
        )
    return _serialize_source(src)


@router.delete("/{source_id}", status_code=204)
def delete_source(source_id: int) -> None:
    if not container.store.delete_import_source(source_id):
        raise AppError(
            "not_found",
            f"Unknown import source: {source_id}",
            {"source_id": source_id},
            status_code=404,
        )


@router.get("/{source_id}/runs")
def list_runs(source_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """The source's latest synchronisation jobs, newest first (I-4)."""
    src = container.store.get_import_source(source_id)
    if src is None:
        raise AppError(
            "not_found",
            f"Unknown import source: {source_id}",
            {"source_id": source_id},
            status_code=404,
        )
    return [j.as_dict() for j in container.jobs.repository.for_source(f"source-{src.id}", limit)]


@router.post("/{source_id}/identify")
def identify_endpoint(source_id: int) -> dict[str, str]:
    """Ping the OAI-PMH endpoint without ingesting anything.

    Available for both ``oaipmh`` and ``oaipmh_lido`` since both share
    the same protocol envelope; flat-file LIDO sources return 400.
    """
    src = container.store.get_import_source(source_id)
    if src is None or src.kind not in OAIPMH_KINDS or not src.url:
        raise AppError(
            "invalid_parameter",
            "Only configured OAI-PMH sources can be identified.",
            {"source_id": source_id},
            status_code=400,
        )
    return oai_identify(src.url)


_PARSER_BY_KIND = {
    "oaipmh": ("dc", "oai_dc"),
    "oaipmh_lido": ("lido", "lido"),
    "oaipmh_marcxml": ("marcxml", "marcxml"),
    "oaipmh_ead": ("ead", "ead"),
}


class RunRequest(_StrictModel):
    # ``full`` rebuilds a generation (and reconciles deletions and
    # visibility); ``incremental`` harvests from the last one, in place.
    mode: Literal["full", "incremental"] = "full"


def submit_source(src: Any, mode: str | None = None) -> Any:
    """Queue the synchronisation of OAI-PMH source ``src`` (API, UI, scheduler).

    ``mode`` ``None``: incremental once something is published from the
    source, else full.
    """
    store = container.mirror_store  # refuses while the store is off
    if src.kind not in OAIPMH_KINDS or not src.url:
        raise AppError(
            "upload_required",
            "A file source is synchronised by uploading the file (POST /admin/v1/imports/upload)",
            {"source_id": src.id},
            status_code=409,
        )
    from app.importers import _marc_flavor

    source_id = f"source-{src.id}"
    if mode is None:
        mode = "incremental" if store.active_generation(source_id) is not None else "full"
    parser, default_prefix = _PARSER_BY_KIND[src.kind]
    prefix = default_prefix if parser == "marcxml" else (src.metadata_prefix or default_prefix)
    job = container.jobs.submit(
        "mirror_sync",
        source_id,
        {
            "mode": mode,
            "url": src.url,
            "parser": parser,
            "metadata_prefix": prefix,
            "set_spec": src.set_spec,
            "marc_flavor": _marc_flavor(src) if parser == "marcxml" else None,
        },
        policy_revision=container.config_manager.config.publication.revision,
    )
    container.store.touch_import_source(src.id)
    return job


@router.post("/{source_id}/run", status_code=202)
def run_source(source_id: int, body: RunRequest | None = None) -> dict[str, Any]:
    """Synchronise an OAI-PMH source into Silene's store, as a job (D-2, I-4).

    ``202 {"job_id": ...}``; follow it at ``GET /admin/v1/jobs/{id}``.
    ``409 imports_unavailable`` outside mirror mode (``backend.type: mirror``);
    a file source is synchronised by uploading the file (I-8).
    """
    src = container.store.get_import_source(source_id)
    if src is None:
        raise AppError(
            "not_found",
            f"Unknown import source: {source_id}",
            {"source_id": source_id},
            status_code=404,
        )
    job = submit_source(src, (body or RunRequest()).mode)
    return {"job_id": job.id, "state": job.state}


_SOURCE_NAME = r"^[a-z0-9][a-z0-9_-]{0,63}$"


@router.post("/upload", status_code=202)
async def upload_file(
    request: Request,
    source: str = Query(pattern=_SOURCE_NAME),
    file_format: str = Query(alias="format"),
    mode: Literal["replace", "upsert"] = Query(),
    marc_flavor: str | None = Query(default=None, pattern=r"^(marc21|unimarc)$"),
    csv_encoding: str | None = Query(default=None, max_length=20),
) -> dict[str, Any]:
    """Synchronise a file into Silene's store, as a job (decision I-8).

    The body is the file itself (any content type), at most 200 MiB. The
    mode is explicit (SYN-06): ``replace`` builds a new generation, where
    an absent record is deleted; ``upsert`` writes in place and never
    deletes. The file is kept under ``SILENE_HOME/tmp`` only until the
    job ends. ``202 {"job_id": ...}``.
    """
    from app.runtime_paths import get_home_dir
    from app.sync.files import FILE_KINDS, MAX_UPLOAD_BYTES

    if file_format not in FILE_KINDS:
        raise AppError(
            "invalid_parameter",
            f"Unknown file format: {file_format}",
            {"formats": list(FILE_KINDS)},
            status_code=400,
        )
    container.mirror_store  # noqa: B018 - refuses while the store is off
    target_dir = get_home_dir() / "tmp"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"upload-{uuid.uuid4().hex}"
    size = 0
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise AppError(
                        "payload_too_large",
                        "The file is larger than 200 MiB",
                        {"max_bytes": MAX_UPLOAD_BYTES},
                        status_code=413,
                    )
                out.write(chunk)
        if size == 0:
            raise AppError("invalid_file", "The file is empty", status_code=400)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    job = container.jobs.submit(
        "mirror_sync",
        f"file-{source}",
        {
            "mode": mode,
            "file_path": str(target),
            "file_format": file_format,
            "uploaded": True,
            "marc_flavor": marc_flavor,
            "csv_encoding": csv_encoding,
        },
        policy_revision=container.config.publication.revision,
    )
    return {"job_id": job.id, "state": job.state, "bytes": size}
