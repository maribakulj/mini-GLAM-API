"""The dashboard over the admin API (spec V1 §13.1, lot L6-d).

Thin: :mod:`app.dashboard.service` measures, builds and decides.

* ``GET    /admin/v1/dashboard``: the seven zones, each indicator with its
  level (``ok``, ``conseil``, ``incident``, ``inconnu``), the date of its
  measurement, a message code and an action;
* ``POST   /admin/v1/support-level/acknowledgement``: the expert
  acknowledgement of the level C measured on the source (decision I-2);
  ``409 level_c_not_measured`` unless the last check measured C;
* ``DELETE /admin/v1/support-level/acknowledgement``: withdraw it.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.admin_api.config_history import admin_key_id
from app.auth.dependencies import require_admin_key
from app.config.models import AppConfig
from app.dashboard import service

router = APIRouter(prefix="/admin/v1", tags=["admin"])


class Acknowledgement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=10, max_length=1000)


def _publication(config: AppConfig) -> dict[str, object]:
    pub = config.publication
    override = pub.level_override
    return {
        "status": pub.status,
        "revision": pub.revision,
        "level_override": override.model_dump(mode="json") if override is not None else None,
    }


@router.get("/dashboard", dependencies=[Depends(require_admin_key)])
def dashboard() -> dict[str, object]:
    return service.current().as_dict()


@router.post("/support-level/acknowledgement")
def acknowledge(
    body: Acknowledgement, key_id: str | None = Depends(admin_key_id)
) -> dict[str, object]:
    return _publication(service.acknowledge_level_c(body.reason, key_id=key_id))


@router.delete("/support-level/acknowledgement")
def withdraw(key_id: str | None = Depends(admin_key_id)) -> dict[str, object]:
    return _publication(service.withdraw_level_c(key_id=key_id))
