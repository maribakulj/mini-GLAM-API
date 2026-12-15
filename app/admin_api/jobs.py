"""Admin API for long operations (spec V1 §12.1, decision I-4).

Operations that take long answer ``202 {"job_id": ...}``; their progress
is read here. Pause and cancel are cooperative: the job stops at its next
page boundary.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query

from app.auth.dependencies import require_admin_key
from app.dependencies import container

router = APIRouter(
    prefix="/admin/v1/jobs",
    tags=["admin", "jobs"],
    dependencies=[Depends(require_admin_key)],
)


@router.get("")
def list_jobs(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
    return {"jobs": [job.as_dict() for job in container.jobs.repository.recent(limit)]}


@router.get("/{job_id}")
def get_job(job_id: int) -> dict[str, Any]:
    return container.jobs.repository.get(job_id).as_dict()


@router.post("/{job_id}/pause")
def pause_job(job_id: int) -> dict[str, Any]:
    container.jobs.pause(job_id)
    return {"job_id": job_id, "requested": "pause"}


@router.post("/{job_id}/cancel")
def cancel_job(job_id: int) -> dict[str, Any]:
    job = container.jobs.cancel(job_id)
    return {"job_id": job_id, "requested": "cancel", "state": job.state}


@router.post("/{job_id}/resume")
def resume_job(job_id: int) -> dict[str, Any]:
    return container.jobs.resume(job_id).as_dict()


@router.post("/{job_id}/activate")
def activate_job(job_id: int) -> dict[str, Any]:
    return container.jobs.activate(job_id).as_dict()
