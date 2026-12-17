"""Screen 1: declaring the source, and what the assistant may take over (I-15, I-36).

On the first use of a source, the live configuration moves to mirror
mode, unpublished (decision I-15), with the source's public surface as
the visibility (I-6, ``verified_public_surface``) and its evidence, the
registry's mapping profile and nothing approved for display (MAP-02).
Nothing is published, and no collection is (I-37, INS-05): screen 2
lists them. One ``import_sources`` row is declared.

* Omeka S: its anonymous API (lot L4-b), detected first;
* Koha: its OAI-PMH server in MARCXML (lot L5-d), its version proven and
  its MARC flavour confirmed by the operator (I-42, I-46);
* OAI-PMH: the anonymous surface of the repository, confirmed by the
  operator in generic mode (I-6);
* a file (CSV, Dublin Core XML): its content, which the operator says is
  meant for publication (I-8); kept under ``SILENE_HOME/tmp`` until its
  copy ends, never longer (SEC-04).

What the assistant never does: replace a live publication read from a
search engine (``409 publication_in_service``), lift a suspension, take
over a configuration that declares other sources (``409
other_sources_declared``), or approve a field on the operator's behalf.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

from app.admin_ui.assistant.state import Found, StagedFile
from app.config.models import AppConfig, BackendConfig, QueryFieldsConfig
from app.dependencies import container
from app.errors import AppError
from app.publication.models import SERVING_STATUSES

OMEKA_KIND = "omeka_s"
OAI_KIND = "oaipmh"
KOHA_KIND = "koha"
FILE_KINDS: dict[str, str] = {"csv": "csv_file", "dc_xml": "dc_xml_file"}
KINDS = frozenset({OMEKA_KIND, OAI_KIND, KOHA_KIND, *FILE_KINDS.values()})
# The path screen 1 found, and the kind of source it declares.
ROUTE_KINDS: dict[str, str] = {"omeka": OMEKA_KIND, "oai": OAI_KIND, "koha": KOHA_KIND}

# How Silene knows what it reads is public (decision I-6).
EVIDENCE: dict[str, str] = {
    OMEKA_KIND: (
        "Omeka S REST API read anonymously by Silene: public items, values and item sets "
        "only; private values, linked resources, o:title and media are never read (lot L4-b)"
    ),
    OAI_KIND: (
        "OAI-PMH repository read anonymously by Silene in generic mode; the operator "
        "confirmed in the assistant that what it serves without a password is public, "
        "knowing that some library systems serve hidden records over OAI-PMH, for example "
        "Koha before 25.11.05, and that Silene's address is not among those the repository "
        "trusts (CollectiveAccess: privileged_networks) (I-6, I-42, I-45)"
    ),
    KOHA_KIND: (
        "Koha OAI-PMH server read anonymously by Silene in MARCXML, its version proven "
        "before each synchronisation: since 25.11.05 Koha leaves out of OAI-PMH the records "
        "its OPAC hides (942$n, OpacHiddenItems; bug 37713); a version that does not is "
        "never read (I-42). Items and local fields are never read (I-46); a change of the "
        "OpacHiddenItems rules is seen at the next full synchronisation (I-44)"
    ),
    "file": (
        "File given by an administrator of Silene, who confirmed in the assistant that every "
        "record it holds may be published (I-8)"
    ),
}
# Placeholder until screen 2: a collection that is not published (I-37).
_UNLISTED = {"id": "main", "label": "Source", "predicate": None, "published": False}


# ---------------------------------------------------------------------------
# What the assistant may take over
# ---------------------------------------------------------------------------


def engine_publication(live: AppConfig) -> bool:
    """A publication read from a search engine is live (or suspended)."""
    return not live.mirror_mode and live.publication.status != "unpublished"


def serving(live: AppConfig) -> bool:
    return live.publication.status in SERVING_STATUSES


def refuse_suspended(live: AppConfig) -> None:
    """``409 publication_in_service`` while publication is suspended (SEC-05).

    Only the dashboard's resume action lifts a suspension: publishing
    from the assistant would bypass it.
    """
    if live.publication.status == "suspended":
        raise AppError(
            "publication_in_service",
            "Publication is suspended: this assistant does not lift a suspension; "
            "resume the publication from the dashboard",
            {"status": "suspended"},
            status_code=409,
        )


def refuse_engine_publication(live: AppConfig) -> None:
    if engine_publication(live):
        raise AppError(
            "publication_in_service",
            "Silene already publishes a collection read from a search engine: this "
            "assistant does not replace it",
            {"status": live.publication.status},
            status_code=409,
        )


def _others(keep: int | None = None) -> list[Any]:
    return [s for s in container.store.list_import_sources() if s.id != keep]


def _refuse_others(others: list[Any]) -> None:
    if others:
        raise AppError(
            "other_sources_declared",
            "Silene already has other sources: this assistant sets up a single source",
            {"sources": [s.id for s in others]},
            status_code=409,
        )


def resumable(live: AppConfig) -> Any | None:
    """The assistant's source, when the configuration holds it alone."""
    if not live.mirror_mode:
        return None
    sources = container.store.list_import_sources()
    if len(sources) == 1 and sources[0].kind in KINDS:
        return sources[0]
    return None


def assistant_source(source_id: int) -> Any:
    """The assistant's source: ``404`` unknown, ``409`` otherwise unusable."""
    live = container.config_manager.config
    if not live.mirror_mode:
        container.refuse_imports()
    src = container.store.get_import_source(source_id)
    if src is None or src.kind not in KINDS:
        raise AppError(
            "not_found",
            "This source is not set up in Silene",
            {"source_id": source_id},
            status_code=404,
        )
    _refuse_others(_others(keep=src.id))
    return src


def evidence_for(kind: str) -> str:
    return EVIDENCE.get(kind, EVIDENCE["file"])


def prepared(live: AppConfig, kind: str, variant: str | None = None) -> AppConfig:
    """``live`` in mirror mode, unpublished, the source's surface as the public scope.

    The registry's mapping profile is the starting mapping; nothing is
    approved for display (MAP-02), no collection published (I-37); the
    engine's query translations go.
    """
    from app.mapping.service import mapping_profile

    _profile, rules = mapping_profile(kind, variant)
    payload = live.model_dump(mode="python")
    payload["backend"] = BackendConfig(type="mirror").model_dump(mode="python")
    payload["query_fields"] = QueryFieldsConfig().model_dump(mode="python")
    payload["mapping"] = {name: rule.model_dump() for name, rule in rules.items()}
    payload["publication"].update(
        {
            "status": "unpublished",
            "resume_status": None,
            "suspension_reason": None,
            "level_override": None,
            "fields": {},
            "scope": {
                "collections": [dict(_UNLISTED)],
                "visibility": {
                    "strategy": "verified_public_surface",
                    "evidence": evidence_for(kind),
                },
            },
        }
    )
    return AppConfig.model_validate(payload)


def _refuse_acknowledgement(acknowledged: bool) -> None:
    if not acknowledged:
        raise AppError(
            "acknowledgement_required",
            "Confirm that what this source holds may be published",
            {"field": "acknowledge"},
            status_code=400,
        )


def _declare(
    kind: str,
    *,
    url: str | None,
    label: str,
    existing: Any | None,
    key_id: str | None,
    flavour: str | None = None,
    address_scope: str = "auto",
) -> Any:
    """Prepare the configuration (first use) and declare the source; the source."""
    from app.config.revisions import RevisionNote
    from app.publication.service import apply_config

    live = container.config_manager.config
    if existing is not None and url is not None and existing.address_scope != address_scope:
        # The latest declaration of the host's perimeter holds (I-60).
        container.store.set_import_source_address_scope(existing.id, address_scope)
        existing.address_scope = address_scope
    if live.mirror_mode and existing is not None:
        return existing
    if live.publication.status != "unpublished":
        raise AppError(
            "publication_in_service",
            "Silene already publishes a collection: this assistant does not replace it",
            {"status": live.publication.status},
            status_code=409,
        )
    apply_config(
        prepared(live, kind, flavour),
        base=live,
        note=RevisionNote(reason=f"assistant: {kind} source declared", key_id=key_id),
    )
    if existing is not None:
        return existing
    return container.store.add_import_source(
        label=label[:128],
        kind=kind,
        url=url,
        metadata_prefix={OAI_KIND: "oai_dc", KOHA_KIND: flavour}.get(kind),
        set_spec=None,
        address_scope=address_scope,
    )


def _confirmed_flavour(flavour: str | None, existing: Any | None) -> str:
    """The MARC flavour the operator confirmed for a Koha source (I-46).

    A source already declared keeps its flavour: its mapping was prepared
    for it. Reading the catalogue in the other one starts again from
    another source (``409 marc_flavour_mismatch``).
    """
    from app.sync.koha import FLAVOURS

    if flavour not in FLAVOURS:
        raise AppError(
            "invalid_parameter",
            "Confirm the MARC flavour of this catalogue (MARC 21 or UNIMARC)",
            {"field": "flavour"},
            status_code=400,
        )
    if existing is not None and existing.metadata_prefix != flavour:
        raise AppError(
            "marc_flavour_mismatch",
            f"This Koha source is read in {existing.metadata_prefix}: start again with "
            "another source to read it in the other flavour",
            {"scope": "koha", "declared": existing.metadata_prefix, "records": flavour},
            status_code=409,
        )
    return flavour


def connect(
    found: Found,
    *,
    acknowledged: bool = False,
    key_id: str | None = None,
    flavour: str | None = None,
) -> Any:
    """Declare the source ``found`` names (Omeka S, Koha or OAI-PMH); the source.

    Coming back with the same address resumes the source as it stands.
    """
    kind = ROUTE_KINDS.get(found.route)
    if kind is None:
        raise AppError(
            "source_not_recognised",
            "This address does not answer as a source this assistant can set up",
            {"route": found.route, "product": found.product, "reason": found.reason},
            status_code=422,
        )
    if kind == OAI_KIND:
        _refuse_acknowledgement(acknowledged)
    live = container.config_manager.config
    refuse_engine_publication(live)
    with container.jobs.sources_lock:
        existing = next(
            (
                s
                for s in container.store.list_import_sources()
                if s.kind == kind and s.url == found.address
            ),
            None,
        )
        _refuse_others(_others(keep=existing.id if existing is not None else None))
        confirmed = _confirmed_flavour(flavour, existing) if kind == KOHA_KIND else None
        if kind == OMEKA_KIND:
            label = f"Omeka S {found.version}" if found.version else "Omeka S"
        elif kind == KOHA_KIND:
            label = f"Koha {found.version}"
        else:
            label = f"OAI-PMH {found.address}"
        return _declare(
            kind,
            url=found.address,
            label=label,
            existing=existing,
            key_id=key_id,
            flavour=confirmed,
            address_scope=found.address_scope,
        )


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

EXAMPLES = 3


def _staging_dir() -> Path:
    from app.runtime_paths import staging_dir

    directory = staging_dir()
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def stage(data_path: Path) -> Path:
    """Move an uploaded file into ``SILENE_HOME/tmp`` (0600), under a new name."""
    target = _staging_dir() / f"assistant-{uuid.uuid4().hex}"
    os.replace(data_path, target)
    os.chmod(target, 0o600)
    return target


def read_file(path: Path, file_format: str) -> tuple[int, list[str]]:
    """``(records with an identifier, a few titles)``; ``400 invalid_file`` otherwise.

    Read as a stream: an upload of up to 200 MiB is never held whole.
    """
    from app.sync.files import iter_path

    count = 0
    examples: list[str] = []
    try:
        for _rid, doc in iter_path(file_format, path):
            count += 1
            title = doc.get("title")
            if len(examples) < EXAMPLES and isinstance(title, str) and title.strip():
                examples.append(title.strip()[:200])
    except AppError as exc:
        raise AppError(
            "invalid_file",
            "The file cannot be read as the format chosen",
            {"format": file_format, "reason": exc.code},
            status_code=400,
        ) from None
    if count == 0:
        raise AppError(
            "invalid_file",
            "The file holds no record with an identifier",
            {"format": file_format},
            status_code=400,
        )
    return count, examples


def connect_file(
    path: Path, *, file_format: str, name: str, acknowledged: bool, key_id: str | None = None
) -> tuple[Any, StagedFile]:
    """Declare a file source for the file at ``path`` (already staged); the source.

    The file must parse in the format chosen and hold at least one record
    with an identifier. A file given again replaces the previous one of
    the same source.
    """
    kind = FILE_KINDS.get(file_format)
    if kind is None:
        raise AppError(
            "invalid_parameter",
            "Choose the format of the file",
            {"field": "format"},
            status_code=400,
        )
    _refuse_acknowledgement(acknowledged)
    records, examples = read_file(path, file_format)
    live = container.config_manager.config
    refuse_engine_publication(live)
    label = (os.path.basename(name).strip() or "file")[:128]
    with container.jobs.sources_lock:
        existing = next((s for s in container.store.list_import_sources() if s.kind == kind), None)
        _refuse_others(_others(keep=existing.id if existing is not None else None))
        src = _declare(kind, url=None, label=label, existing=existing, key_id=key_id)
    staged = StagedFile(
        path=str(path), format=file_format, name=label, records=records, examples=examples
    )
    return src, staged


def forget_file(staged: StagedFile | None) -> None:
    """Remove the assistant's staged file; a path outside the staging directory stays."""
    from app.jobs.executor import discard_staged

    if staged is not None:
        discard_staged(staged.path)


def withdraw(src: Any) -> None:
    """Remove the assistant's source before anything is published (a new start).

    Refused once the publication serves (the dashboard's withdrawal does
    that, lot L6-g) or while a copy of the source runs.
    """
    from app.admin_api.imports import delete_import_source

    live = container.config_manager.config
    if live.publication.status != "unpublished":
        raise AppError(
            "publication_in_service",
            "Silene publishes this source: this assistant does not withdraw it",
            {"status": live.publication.status},
            status_code=409,
        )
    delete_import_source(src.id)
