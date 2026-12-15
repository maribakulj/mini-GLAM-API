"""Admin endpoints for the mapping proposal of a source (lot L4-c, MAP-01 to MAP-04).

``POST /admin/v1/imports/{id}/proposal`` samples the source (nothing is
written), proposes a rule per public field and previews it on real
records. ``POST /admin/v1/imports/{id}/proposal/apply`` applies the
operator's rules to ``mapping`` and never approves a field for display.
Both read the source as a synchronisation does: in mirror mode only.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.admin_api.config_history import admin_key_id
from app.admin_api.imports import pull_params
from app.auth.dependencies import require_admin_key
from app.config.revisions import RevisionNote
from app.dependencies import container
from app.errors import AppError
from app.importers import PULLED_KINDS
from app.mapping import service
from app.mapping.sample import DEFAULT_LIMIT, MAX_LIMIT

router = APIRouter(
    prefix="/admin/v1/imports",
    tags=["admin", "imports", "mapping"],
    dependencies=[Depends(require_admin_key)],
)


class ApplyProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # ``{public_field: {source, mode, ...}}``: each a mapping rule.
    fields: dict[str, dict[str, Any]] = Field(min_length=1, max_length=100)


def _pulled_source(source_id: int) -> Any:
    """The source to sample: ``404`` unknown, ``409`` outside mirror mode or a file."""
    if not container.config.mirror_mode:
        container.refuse_imports()
    src = container.store.get_import_source(source_id)
    if src is None:
        raise AppError(
            "not_found",
            f"Unknown import source: {source_id}",
            {"source_id": source_id},
            status_code=404,
        )
    if src.kind not in PULLED_KINDS or not src.url:
        raise AppError(
            "sample_unavailable",
            "Silene keeps no copy of an uploaded file: a file source cannot be sampled",
            {"source_id": source_id, "kind": src.kind},
            status_code=409,
        )
    return src


@router.post("/{source_id}/proposal")
def propose_mapping(
    source_id: int, limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT)
) -> dict[str, Any]:
    """Sample the source and propose its mapping (nothing is stored or applied)."""
    src = _pulled_source(source_id)
    return service.propose_for_source(
        src.id, src.kind, pull_params(src), container.config_manager.config, limit
    )


@router.post("/{source_id}/proposal/apply")
def apply_proposal(
    source_id: int,
    body: ApplyProposalRequest,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    key_id: str | None = Depends(admin_key_id),
) -> dict[str, Any]:
    """Apply the operator's rules to ``mapping``; ``publication.fields`` is unchanged."""
    src = _pulled_source(source_id)
    return service.apply_mapping(
        src.kind,
        pull_params(src),
        body.fields,
        container.config_manager.config,
        limit,
        note=RevisionNote(reason=f"mapping applied (source {source_id})", key_id=key_id),
    )
