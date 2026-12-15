"""Retiring Silene over the admin API (spec V1 §13.4, INS-09, TST-22; lot L6-g).

Thin: :mod:`app.maintenance.retirement` and :mod:`app.maintenance.erasure`
decide.

* ``GET  /admin/v1/retirement``: where each action stands, the data
  directory and whether erasing is offered here;
* ``POST /admin/v1/retirement/unpublish``: status ``unpublished`` (a new
  configuration revision; not the emergency suspension);
* ``POST /admin/v1/retirement/revoke-keys``: every partner key revoked;
* ``POST /admin/v1/retirement/stop-jobs``: every synchronisation cancelled,
  none until resumed (a backup under way goes on);
* ``POST /admin/v1/retirement/resume-jobs``;
* ``POST /admin/v1/retirement/delete-mirror``: the copy deleted, a
  tombstone for each identifier already served (I-7);
* ``GET  /admin/v1/retirement/export-config``: the configuration
  without secrets (a backup is ``POST /admin/v1/backups``);
* ``POST /admin/v1/retirement/erase``: the desktop app only, with
  ``{"confirm": "ERASE"}``: the launcher stops its server, erases its data
  directory and exits (I-38).
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.admin_api.config_history import admin_key_id
from app.auth.dependencies import require_admin_key
from app.maintenance import erasure, retirement

router = APIRouter(
    prefix="/admin/v1/retirement",
    tags=["admin", "retirement"],
    dependencies=[Depends(require_admin_key)],
)


class EraseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm: str = Field(default="", max_length=40)


@router.get("")
def retirement_state() -> dict[str, Any]:
    return retirement.overview()


@router.post("/unpublish")
async def unpublish(key_id: str | None = Depends(admin_key_id)) -> dict[str, Any]:
    return {"publication": await run_in_threadpool(retirement.unpublish, key_id=key_id)}


@router.post("/revoke-keys")
def revoke_keys(key_id: str | None = Depends(admin_key_id)) -> dict[str, Any]:
    return retirement.revoke_partner_keys(key_id=key_id)


@router.post("/stop-jobs")
def stop_jobs(key_id: str | None = Depends(admin_key_id)) -> dict[str, Any]:
    return retirement.stop_jobs(key_id=key_id)


@router.post("/resume-jobs")
def resume_jobs(key_id: str | None = Depends(admin_key_id)) -> dict[str, Any]:
    return retirement.resume_jobs(key_id=key_id)


@router.post("/delete-mirror")
async def delete_mirror(key_id: str | None = Depends(admin_key_id)) -> dict[str, Any]:
    return await run_in_threadpool(retirement.delete_mirror, key_id=key_id)


@router.get("/export-config", response_class=PlainTextResponse)
def export_config() -> PlainTextResponse:
    return PlainTextResponse(
        retirement.export_config(),
        media_type="application/yaml; charset=utf-8",
        headers={"content-disposition": "attachment; filename=silene-config.yaml"},
    )


@router.post("/erase", status_code=202)
def erase(payload: EraseRequest) -> JSONResponse:
    """Erase this computer's data: the desktop app only, after the typed word (I-38)."""
    stop = erasure.request(payload.confirm)
    tasks = BackgroundTasks()
    tasks.add_task(stop)
    return JSONResponse(
        {"status": "erasing", "message": "Silene stops, erases its data directory and exits"},
        status_code=202,
        background=tasks,
    )
