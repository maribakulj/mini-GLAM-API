"""Configuration history over the admin API (OPS-01; decisions I-31, I-32).

Thin: :mod:`app.publication.history` decides.

* ``GET  /admin/v1/config/revisions``: the revisions kept, the active
  one, the seed's state;
* ``GET  /admin/v1/config/revisions/{n}``: one revision, secrets masked;
* ``POST /admin/v1/config/revisions/{n}/rollback``: revision n+1 with the
  content of ``n`` (``409 rollback_widens`` without a confirmation);
* ``POST /admin/v1/config/import``: revision n+1 with the content of the
  declared seed, never a path received (``409 import_widens``).
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.auth.dependencies import require_admin_key
from app.dependencies import container
from app.publication import history

router = APIRouter(prefix="/admin/v1/config", tags=["admin"])


def admin_key_id(raw_key: str = Depends(require_admin_key)) -> str | None:
    identity = container.api_keys.get_identity(raw_key)
    return identity.key_id if identity is not None else None


class WideningConfirmation(BaseModel):
    """The pair a ``409 *_widens`` names, sent back to apply it anyway."""

    model_config = ConfigDict(extra="forbid")

    active: int = Field(ge=1)
    target: str = Field(min_length=1, max_length=64)


class HistoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)
    confirm: WideningConfirmation | None = None

    def confirmation(self) -> history.Confirmation | None:
        if self.confirm is None:
            return None
        return history.Confirmation(active=self.confirm.active, target=self.confirm.target)


@router.get("/revisions", dependencies=[Depends(require_admin_key)])
def list_revisions() -> dict[str, object]:
    return history.history_state()


@router.get("/revisions/{revision}", dependencies=[Depends(require_admin_key)])
def get_revision(revision: int) -> dict[str, object]:
    return history.revision_detail(revision)


@router.post("/revisions/{revision}/rollback")
def rollback(
    revision: int,
    payload: HistoryChange = Body(default_factory=HistoryChange),
    key_id: str | None = Depends(admin_key_id),
) -> dict[str, object]:
    return history.rollback(
        revision, confirm=payload.confirmation(), key_id=key_id, reason=payload.reason
    )


@router.post("/import")
def import_seed(
    payload: HistoryChange = Body(default_factory=HistoryChange),
    key_id: str | None = Depends(admin_key_id),
) -> dict[str, object]:
    return history.import_file(confirm=payload.confirmation(), key_id=key_id, reason=payload.reason)
