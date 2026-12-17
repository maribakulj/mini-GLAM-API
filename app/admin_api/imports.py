"""Admin REST endpoints for batch importers.

Sprint 22 shipped OAI-PMH / Dublin Core.
Sprint 24 adds OAI-PMH / LIDO and flat-file LIDO by discriminating
on :data:`app.importers.SUPPORTED_KINDS`. The Pydantic payload
validates the kind on the way in so storage never sees an unknown
value. Running a source queues a ``mirror_sync`` job (:mod:`app.sync`)
that parses it with :mod:`app.importers` into Silene's own store.

A source takes one write job at a time: while one is unfinished, or a
new generation it began can resume, running, uploading or deleting the
source answers ``409 source_busy``. The check and the submit (or the
deletion) hold the executor's ``sources_lock``, shared with the
scheduler, so they never interleave.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import asdict
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator
from starlette.concurrency import run_in_threadpool

from app.auth.dependencies import require_admin_key
from app.dependencies import container
from app.errors import AppError
from app.importers import OAIPMH_KINDS, PULLED_KINDS
from app.importers.oaipmh import identify as oai_identify
from app.network.egress import require_declared, scope_of

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

router = APIRouter(
    prefix="/admin/v1/imports",
    tags=["admin", "imports"],
    dependencies=[Depends(require_admin_key)],
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateImportSourceRequest(_StrictModel):
    label: str = Field(..., min_length=1, max_length=128)
    # ``url`` is the OAI-PMH base URL of the oaipmh_* kinds, the
    # installation URL of an Omeka S (its REST API is read anonymously),
    # the address of one SRU database (its path names the database), a
    # Koha OPAC or its OAI-PMH server (``/cgi-bin/koha/oai.pl``), an AtoM
    # site or its OAI-PMH provider (``/;oai``), a CollectiveAccess
    # installation (its GraphQL services, with the dedicated account); a
    # ``*_file`` source needs none: its file is uploaded (decision I-15).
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
        "dc_xml_file",
        "omeka_s",
        "sru",
        "koha",
        "atom",
        "collectiveaccess",
    ] = "oaipmh"
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    # For OAI-PMH kinds this is the metadataPrefix; for MARC kinds the
    # flavor (``marc21`` / ``unimarc``); for CSV the file encoding.
    # Omitted / empty means "use the kind's default" (``oai_dc``,
    # ``lido``, ``ead``, ``marc21``, UTF-8) — see normalize_metadata_prefix.
    # An SRU source names its record format: ``dc``, ``marc21``, ``unimarc``.
    # A CollectiveAccess source: its public access codes (``1`` by default;
    # another code is a widening, acknowledged: I-32, I-45).
    # A Koha source: the MARC flavour the operator confirmed (``marc21``,
    # ``unimarc``); empty until confirmed, and nothing is synchronised.
    metadata_prefix: str | None = Field(default=None, max_length=64)
    # The OAI-PMH set; for SRU, the exact identifier index (``rec.id``)
    # used to ask again for a record before withdrawing it (optional).
    set_spec: str | None = Field(default=None, max_length=256)
    # SRU only: the operator acknowledges that Silene publishes what the
    # server answers anonymously (``verified_public_surface``, I-40).
    # CollectiveAccess: the operator acknowledges a widening of the public
    # access codes beyond ``1`` (I-32, I-45).
    acknowledge: bool = False
    # CollectiveAccess only: the dedicated account (user name and password)
    # or its token. Kept in Silene's secrets, never returned (I-45, CON-05).
    username: str | None = Field(default=None, min_length=1, max_length=256)
    password: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    token: SecretStr | None = Field(default=None, min_length=1, max_length=4096)
    schema_profile: Literal["library", "museum", "archive", "custom"] = "library"
    # Sprint 27: optional cadence for the background scheduler. ``None``
    # means manual-only (the default and only behaviour pre-Sprint-27).
    schedule: Literal["hourly", "6h", "daily", "weekly"] | None = None
    # Decision I-60: ``internal`` confirms that the source's qualified name
    # leads to the institution's network; ``auto`` takes the class from the
    # name. Checked at creation by resolving the name only.
    address_scope: Literal["auto", "internal"] = "auto"

    @model_validator(mode="after")
    def _harvested_sources_need_their_endpoint(self) -> CreateImportSourceRequest:
        if self.kind in PULLED_KINDS and not self.url:
            raise ValueError("an OAI-PMH or Omeka S source needs its base URL (url)")
        if self.kind == "omeka_s" and self.url:
            from app.sync.omeka import installation_url

            try:
                self.url = installation_url(self.url)
            except AppError as exc:
                raise ValueError(exc.message) from None
        if self.kind == "koha" and self.url:
            from app.sync.koha import oai_url

            try:
                self.url = oai_url(self.url)
            except AppError as exc:
                raise ValueError(exc.message) from None
        if self.kind == "atom" and self.url:
            from app.sync.atom import oai_url as atom_oai_url

            try:
                self.url = atom_oai_url(self.url)
            except AppError as exc:
                raise ValueError(exc.message) from None
        has_credentials = (
            self.username is not None or self.password is not None or self.token is not None
        )
        if self.kind != "collectiveaccess" and has_credentials:
            raise ValueError("only a CollectiveAccess source takes credentials")
        if self.kind == "collectiveaccess" and self.url:
            from app.connectors.detection import credential_transport_problem
            from app.sync.collectiveaccess import installation_url as ca_installation_url

            try:
                self.url = ca_installation_url(self.url)
            except AppError as exc:
                raise ValueError(exc.message) from None
            problem = credential_transport_problem(self.url)
            if problem is not None:
                raise ValueError(problem)
            self.source_credential()  # complete, or refused here
        if self.kind == "sru" and self.url:
            from app.sync.sru import check_index, database_url

            try:
                self.url = database_url(self.url)
            except AppError as exc:
                raise ValueError(exc.message) from None
            self.set_spec = check_index(self.set_spec)
        return self

    def source_credential(self) -> Any:
        """The dedicated account or token of a CollectiveAccess source."""
        from app.importers.source_credentials import SourceCredential

        try:
            return SourceCredential(
                username=self.username,
                password=self.password.get_secret_value() if self.password else None,
                token=self.token.get_secret_value() if self.token else None,
            )
        except ValueError as exc:
            raise ValueError(
                f"a CollectiveAccess source needs its dedicated account: {exc}"
            ) from None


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
    address_scope: str = "auto"


def _serialize_source(src: Any) -> ImportSourceResponse:
    return ImportSourceResponse(**asdict(src))


def _unknown_source(source_id: int) -> AppError:
    return AppError(
        "not_found",
        f"Unknown import source: {source_id}",
        {"source_id": source_id},
        status_code=404,
    )


def ensure_source_idle(source_id: int) -> None:
    """``409 source_busy`` while the source has an unfinished job, or a
    resumable job building a new generation (resume or cancel it first)."""
    from app.sync.task import NEW_GENERATION_MODES

    if container.jobs.repository.blocking(f"source-{source_id}", NEW_GENERATION_MODES):
        raise AppError(
            "source_busy",
            "A synchronisation of this source is not finished, or can resume: "
            "let it finish, resume or cancel it first",
            {"source_id": source_id},
            status_code=409,
        )


def _current_source(source_id: int) -> Any:
    """The source as stored now (call under ``sources_lock``)."""
    src = container.store.get_import_source(source_id)
    if src is None:
        raise _unknown_source(source_id)
    return src


def delete_import_source(source_id: int) -> None:
    """Delete a source and withdraw what it published (API and UI, I-15)."""
    with container.jobs.sources_lock:
        src = _current_source(source_id)
        ensure_source_idle(src.id)
        if container.config.mirror_mode:
            container.mirror_store.retire_source(f"source-{src.id}")
        container.store.delete_import_source(src.id)
        if src.kind == "collectiveaccess":
            from app.importers.source_credentials import delete_credential

            delete_credential(src.id)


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
    if payload.kind == "sru" and not payload.acknowledge:
        raise sru_acknowledgement_required()
    if payload.kind == "collectiveaccess" and metadata_prefix != "1" and not payload.acknowledge:
        raise access_widening_required(metadata_prefix or "")
    next_run_at = compute_next_run_at(payload.schedule) if payload.schedule else None
    if payload.url:
        # The name is resolved only, nothing sent (decision I-60).
        require_declared(payload.url, payload.address_scope)
    src = container.store.add_import_source(
        label=payload.label,
        kind=payload.kind,
        url=payload.url,
        metadata_prefix=metadata_prefix,
        set_spec=payload.set_spec,
        schema_profile=payload.schema_profile,
        schedule=payload.schedule,
        next_run_at=next_run_at,
        address_scope=payload.address_scope,
    )
    if payload.kind == "collectiveaccess":
        store_source_credential(src, payload.source_credential())
    return _serialize_source(src)


def store_source_credential(src: Any, credential: Any) -> None:
    """Keep a new source's credential in Silene's secrets; on failure, no source."""
    from app.importers.source_credentials import save_credential

    try:
        save_credential(src.id, src.created_at, src.url, credential)
    except BaseException:
        container.store.delete_import_source(src.id)
        raise


def access_widening_required(codes: str) -> AppError:
    """``400 acknowledgement_required``: public codes beyond ``1`` are a widening (I-32)."""
    return AppError(
        "acknowledgement_required",
        f"Access codes {codes} widen what CollectiveAccess publishes beyond public_access (1): "
        "every object with one of these codes is published. Create the source with "
        "acknowledge: true.",
        {"field": "acknowledge", "kind": "collectiveaccess"},
        status_code=400,
    )


SRU_ACKNOWLEDGEMENT = (
    "SRU knows neither public nor private: Silene publishes every record this "
    "database answers anonymously, including what the catalogue hides from its "
    "OPAC. Some index servers serve hidden records and internal notes (Koha with "
    "Zebra: bug 42952, suppressed records and non-public item notes served by "
    "SRU). Check what the server answers; for Koha, use its OAI-PMH provider "
    "(Koha 25.11.05 or later), which leaves hidden records out."
)


def sru_acknowledgement_required() -> AppError:
    """``400 acknowledgement_required``: an SRU source is created knowingly (I-40)."""
    return AppError(
        "acknowledgement_required",
        f"{SRU_ACKNOWLEDGEMENT} Create the source with acknowledge: true.",
        {"field": "acknowledge", "kind": "sru"},
        status_code=400,
    )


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
    """Delete a source and withdraw what it published (decision I-15).

    Refused while a job of the source is unfinished or can resume
    (``409 source_busy``): cancel it first. In mirror mode its generations
    are retired at once, with a tombstone for each identifier it served;
    otherwise maintenance retires them when the store is read again.
    """
    delete_import_source(source_id)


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
    return oai_identify(src.url, address_scope=scope_of(src.address_scope))


_PARSER_BY_KIND = {
    "oaipmh": ("dc", "oai_dc"),
    "oaipmh_lido": ("lido", "lido"),
    "oaipmh_marcxml": ("marcxml", "marcxml"),
    "oaipmh_ead": ("ead", "ead"),
}


def pull_params(src: Any) -> dict[str, Any]:
    """How a pulled source is read: its sync job's parameters, without the mode.

    Shared by synchronisation jobs and mapping samples (lot L4-c); the
    declared perimeter of its host goes with them (decision I-60).
    """
    return {**_read_params(src), "address_scope": src.address_scope}


def _read_params(src: Any) -> dict[str, Any]:
    if src.kind == "omeka_s":
        return {"url": src.url, "connector": "omeka_s"}
    if src.kind == "koha":
        # Items are never read (I-44, I-46): widening to them is deferred.
        # Every set, or the one chosen (Koha's OAI-PMH sets, OAI-PMH:ConfFile).
        return {
            "url": src.url,
            "connector": "koha",
            "marc_flavor": src.metadata_prefix,
            "include_items": False,
            "set_spec": src.set_spec or None,
        }
    if src.kind == "atom":
        # Dublin Core, every set or the one chosen (lot L5-g).
        return {"url": src.url, "connector": "atom", "set_spec": src.set_spec or None}
    if src.kind == "collectiveaccess":
        # Read with the dedicated account kept in Silene's secrets, bound to
        # this source (never in the parameters, which are stored).
        from app.importers import parse_access_codes

        return {
            "url": src.url,
            "connector": "collectiveaccess",
            "source": src.id,
            "source_created_at": src.created_at,
            "public_codes": list(parse_access_codes(src.metadata_prefix or "1")),
        }
    if src.kind == "sru":
        return {
            "url": src.url,
            "connector": "sru",
            "record_format": src.metadata_prefix,
            "id_index": src.set_spec or None,
        }
    from app.importers import _marc_flavor

    parser, default_prefix = _PARSER_BY_KIND[src.kind]
    prefix = default_prefix if parser == "marcxml" else (src.metadata_prefix or default_prefix)
    return {
        "url": src.url,
        "parser": parser,
        "metadata_prefix": prefix,
        "set_spec": src.set_spec,
        "marc_flavor": _marc_flavor(src) if parser == "marcxml" else None,
    }


class RunRequest(_StrictModel):
    # ``full`` rebuilds a generation (and reconciles deletions and
    # visibility); ``incremental`` harvests from the last one, in place.
    mode: Literal["full", "incremental"] = "full"


# Sources whose reading tells nothing of deletions: synchronised in full only.
FULL_ONLY_KINDS = frozenset({"omeka_s", "sru", "collectiveaccess"})


def submit_source(src: Any, mode: str | None = None) -> Any:
    """Queue the synchronisation of pulled source ``src`` (API, UI, scheduler).

    OAI-PMH: ``mode`` ``None`` is incremental once something is published
    from the source, else full. Omeka S, SRU and CollectiveAccess: always full, none
    telling anything of deletions (``400 full_only`` for an incremental). ``404``
    when the source was deleted meanwhile, ``409 source_busy`` while it has
    a job (see :func:`ensure_source_idle`).
    """
    store = container.mirror_store  # refuses while the store is off
    if src.kind == "omeka_s" and mode == "incremental":
        raise AppError(
            "full_only",
            "An Omeka S source is synchronised in full: its API lists no deletions",
            {"source_id": src.id},
            status_code=400,
        )
    if src.kind == "sru" and mode == "incremental":
        raise AppError(
            "full_only",
            "An SRU source is synchronised in full: SRU lists no changes or deletions",
            {"source_id": src.id},
            status_code=400,
        )
    if src.kind == "collectiveaccess" and mode == "incremental":
        raise AppError(
            "full_only",
            "A CollectiveAccess source is synchronised in full: its GraphQL search lists "
            "no deletions",
            {"source_id": src.id},
            status_code=400,
        )
    if src.kind not in PULLED_KINDS or not src.url:
        raise AppError(
            "upload_required",
            "A file source is synchronised by uploading the file (POST /admin/v1/imports/upload)",
            {"source_id": src.id},
            status_code=409,
        )
    jobs = container.jobs
    with jobs.sources_lock:
        src = _current_source(src.id)
        ensure_source_idle(src.id)
        source_id = f"source-{src.id}"
        if src.kind in FULL_ONLY_KINDS:
            job = jobs.submit(
                "mirror_sync",
                source_id,
                {"mode": "full", **pull_params(src)},
                policy_revision=container.config_manager.config.publication.revision,
            )
            container.store.touch_import_source(src.id)
            return job
        if mode is None:
            mode = "incremental" if store.active_generation(source_id) is not None else "full"
        job = jobs.submit(
            "mirror_sync",
            source_id,
            {"mode": mode, **pull_params(src)},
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
        raise _unknown_source(source_id)
    job = submit_source(src, (body or RunRequest()).mode)
    return {"job_id": job.id, "state": job.state}


# The file format each file source kind is read with (app.sync.files).
_FILE_FORMAT_BY_KIND = {
    "csv_file": "csv",
    "dc_xml_file": "dc_xml",
    "marcxml_file": "marcxml",
    "marc_file": "marc",
    "lido_file": "lido",
    "ead_file": "ead",
}


@router.post("/upload", status_code=202)
async def upload_file(
    request: Request,
    source_id: int = Query(),
    mode: Literal["replace", "upsert"] = Query(),
) -> dict[str, Any]:
    """Synchronise a file into a declared file source, as a job (I-8, I-15).

    The body is the file itself (any content type), at most 200 MiB. Its
    format, MARC flavour and CSV encoding are the source's. The mode is
    explicit (SYN-06): ``replace`` builds a new generation, where an
    absent record is deleted; ``upsert`` writes in place and never
    deletes. The file is kept under ``SILENE_HOME/tmp`` only until the
    job ends. ``202 {"job_id": ...}``; ``409 source_busy`` while the
    source has a job (checked before the file is written, and again with
    the submit: a refused file is removed).
    """
    from app.runtime_paths import get_home_dir
    from app.sync.files import MAX_UPLOAD_BYTES

    container.mirror_store  # noqa: B018 - refuses outside mirror mode
    src = container.store.get_import_source(source_id)
    if src is None:
        raise _unknown_source(source_id)
    file_format = _FILE_FORMAT_BY_KIND.get(src.kind)
    if file_format is None:
        raise AppError(
            "run_required",
            "An OAI-PMH source is synchronised by running it (POST /admin/v1/imports/{id}/run)",
            {"source_id": source_id},
            status_code=409,
        )
    ensure_source_idle(src.id)
    target_dir = get_home_dir() / "tmp"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"upload-{uuid.uuid4().hex}"
    size = 0
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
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
        params = {
            "mode": mode,
            "file_path": str(target),
            "file_format": file_format,
            "uploaded": True,
            "marc_flavor": src.metadata_prefix if file_format in {"marc", "marcxml"} else None,
            "csv_encoding": src.metadata_prefix if file_format == "csv" else None,
        }
        revision = container.config.publication.revision
        job = await run_in_threadpool(_submit_upload, src.id, params, revision)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"job_id": job.id, "state": job.state, "bytes": size}


def _submit_upload(source_id: int, params: dict[str, Any], revision: int | None) -> Any:
    """Queue an uploaded file's job, the source checked again under the lock."""
    jobs = container.jobs
    with jobs.sources_lock:
        src = _current_source(source_id)
        ensure_source_idle(src.id)
        job = jobs.submit("mirror_sync", f"source-{src.id}", params, policy_revision=revision)
        container.store.touch_import_source(src.id)
    return job
