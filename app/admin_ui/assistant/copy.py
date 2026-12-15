"""The copy of the source into Silene's own store (screen 3 to 4; INS-12, I-15).

A full synchronisation runs as a job; the page follows it (read,
copied, left out, set aside: counts measured, never a total the source
did not announce). A record is copied with the approved fields only, so
the copy comes after the choice of screen 3 (one read of the source, not
two). A copy built for a choice changed since (it stops with
``projection_changed``, or was put in service with the old choice) is
followed by a fresh one: the operator never sees their own change as a
failure. A file is copied from the file kept since screen 1, which the
job removes when it ends (SEC-04): copying it again needs it again.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.admin_ui.assistant.source import FILE_KINDS
from app.admin_ui.assistant.state import AssistantState
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import TERMINAL

_RUNNING = frozenset({"queued", "running", "validating"})
# Error code of a copy stopped because the choice changed while it ran.
PROJECTION_CHANGED = "projection_changed"

Phase = Literal["none", "running", "paused", "unactivated", "failed", "done", "outdated"]


def store_matches(src: Any) -> bool:
    """The source's active generation is servable with the live configuration."""
    from app.sync.projection import expired_generations, fingerprint

    live = container.config_manager.config
    generation = container.mirror_store.active_generation(f"source-{src.id}")
    if generation is None or generation.fingerprint != fingerprint(live):
        return False
    return not expired_generations(live, [generation])


def _unactivated(job: Any) -> bool:
    """A ``ready`` job nothing is putting in service.

    The executor activates a job in the same pass that built it; when the
    activation fails it records why and leaves the job ``ready`` (a job
    queued without ``auto_activate`` waits there for an operator). A
    ``ready`` job with neither is being activated right now.
    """
    return job.state == "ready" and (bool(job.errors) or not job.auto_activate)


def _superseded(job: Any) -> bool:
    """A finished copy built for a choice that changed since it started."""
    return job.state == "activated" or (
        job.state == "failed" and job.error_code == PROJECTION_CHANGED
    )


def latest_job(src: Any) -> Any | None:
    jobs = container.jobs.repository.for_source(f"source-{src.id}", 1)
    return jobs[0] if jobs else None


def is_file(src: Any) -> bool:
    return src.kind in FILE_KINDS.values()


def _staged(state: AssistantState) -> Path | None:
    """The assistant's file, if it is one Silene staged (read back from the state)."""
    from app.runtime_paths import staged_file

    if state.file is None:
        return None
    try:
        return staged_file(state.file.path)
    except AppError:
        return None


def _file_available(state: AssistantState) -> bool:
    path = _staged(state)
    return path is not None and path.is_file()


def _submit(src: Any, state: AssistantState) -> None:
    """Queue a full copy of ``src`` (a file: from the file kept for it)."""
    from app.admin_api.imports import ensure_source_idle, submit_source

    if not is_file(src):
        submit_source(src, "full")
        return
    staged = state.file
    if staged is None or not _file_available(state):
        raise AppError(
            "upload_required",
            "Give the file again: Silene keeps no copy of it once copied",
            {"source_id": src.id},
            status_code=409,
        )
    container.mirror_store  # noqa: B018 - refuses outside mirror mode
    jobs = container.jobs
    with jobs.sources_lock:
        ensure_source_idle(src.id)
        jobs.submit(
            "mirror_sync",
            f"source-{src.id}",
            {
                "mode": "replace",
                "file_path": staged.path,
                "file_format": staged.format,
                "uploaded": True,
                "marc_flavor": None,
                "csv_encoding": None,
            },
            policy_revision=container.config_manager.config.publication.revision,
        )
        container.store.touch_import_source(src.id)


def ensure_copy(src: Any, state: AssistantState, *, follow_up: bool = False) -> None:
    """Queue a full copy unless one is under way or the store already matches.

    With ``follow_up``, only after a copy that the choice superseded
    (:func:`_superseded`): a copy that failed for another reason, or that
    an operator cancelled, is run again by the operator. A file no longer
    kept is not copied on its own: the page asks for it.
    """
    latest = latest_job(src)
    if latest is not None and (latest.state not in TERMINAL or latest.resumable):
        return
    if store_matches(src):
        return
    if follow_up and (latest is None or not _superseded(latest)):
        return
    if is_file(src) and not _file_available(state):
        return
    _submit(src, state)


def follow_copy(src: Any, state: AssistantState) -> CopyState:
    """Where the copy stands, once a superseded copy has its successor."""
    # Queued meanwhile (scheduler), or the store is off: the state says so.
    with contextlib.suppress(AppError):
        ensure_copy(src, state, follow_up=True)
    return copy_state(src, state)


def copy_again(src: Any, state: AssistantState) -> None:
    """Queue a full copy; a copy left ``ready`` and never activated goes first."""
    with container.jobs.sources_lock:
        latest = latest_job(src)
        if latest is not None and _unactivated(latest):
            container.jobs.cancel(latest.id)
    _submit(src, state)


@dataclass(frozen=True)
class CopyState:
    phase: Phase
    read: int
    accepted: int
    excluded: int
    invalid: int
    error_code: str | None
    # A file source whose file is no longer kept: the page asks for it.
    needs_file: bool = False


def copy_state(src: Any, state: AssistantState) -> CopyState:
    """Where the copy stands, from its latest job and the store."""
    job = latest_job(src)
    counters: dict[str, int] = dict(job.counters) if job is not None else {}
    phase: Phase
    if job is None:
        phase = "done" if store_matches(src) else "none"
    elif job.state in _RUNNING:
        phase = "running"
    elif job.state == "ready":
        phase = "unactivated" if _unactivated(job) else "running"
    elif job.resumable:
        phase = "paused"
    elif job.state in {"failed", "cancelled"}:
        phase = "failed"
    else:
        phase = "done" if store_matches(src) else "outdated"
    needs_file = (
        is_file(src) and phase in {"none", "failed", "outdated", "unactivated"}
    ) and not _file_available(state)
    return CopyState(
        phase=phase,
        read=int(counters.get("read", 0)),
        accepted=int(counters.get("accepted", 0)),
        excluded=int(counters.get("excluded", 0)),
        invalid=int(counters.get("invalid", 0)),
        error_code=_error_code(job, phase),
        needs_file=needs_file,
    )


def _error_code(job: Any, phase: Phase) -> str | None:
    if job is None:
        return None
    if phase == "failed":
        return str(job.error_code) if job.error_code else None
    if phase == "unactivated" and job.errors:
        return str(job.errors[-1].get("code") or "") or None
    return None


def published_count(src: Any) -> int | None:
    """Records of the copy in a published collection; ``None`` without a copy."""
    published = {c.id for c in container.config_manager.config.publication.published_collections()}
    generation = container.mirror_store.active_generation(f"source-{src.id}")
    if generation is None:
        return None
    if not published:
        return 0
    marks = ", ".join("?" for _ in published)
    row = (
        container.mirror_store.reader()
        .execute(
            "SELECT COUNT(DISTINCT d.rowid) FROM documents d JOIN doc_values v "  # noqa: S608
            f"ON v.rowid = d.rowid WHERE d.gen_id = ? AND v.field = '@collection' "
            f"AND v.value IN ({marks})",
            (generation.gen_id, *sorted(published)),
        )
        .fetchone()
    )
    return int(row[0]) if row is not None else 0


def first_public_id(src: Any) -> str | None:
    """One identifier the publication serves, to try it."""
    published = sorted(
        c.id for c in container.config_manager.config.publication.published_collections()
    )
    if not published:
        return None
    marks = ", ".join("?" for _ in published)
    row = (
        container.mirror_store.reader()
        .execute(
            "SELECT d.public_id FROM documents d JOIN active_generation a "  # noqa: S608
            "ON a.gen_id = d.gen_id AND a.source_id = d.source_id "
            "WHERE d.source_id = ? AND EXISTS (SELECT 1 FROM doc_values v "
            f"WHERE v.rowid = d.rowid AND v.field = '@collection' AND v.value IN ({marks})) "
            "ORDER BY d.rowid LIMIT 1",
            (f"source-{src.id}", *published),
        )
        .fetchone()
    )
    return str(row[0]) if row is not None else None
