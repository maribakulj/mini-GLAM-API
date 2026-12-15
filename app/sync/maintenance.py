"""Keeping the store servable on its own (decisions I-6, I-15).

Run after a configuration is applied and at every scheduler tick, in
mirror mode only:

* a source built with another projection is caught up at once: rebuilt
  locally from its stored records when nothing new is needed from the
  source, else resynchronised (an OAI ``full``); a file source waits for
  a new upload (the operator is told by the source states);
* a harvested source whose visibility check nears its deadline gets a
  ``full`` at 75 % of ``mirror.visibility_max_age_hours``; past the
  deadline the publication is suspended (``suspend()`` with its reason,
  as at support level D), and resuming is refused until a ``full`` ran.

Nothing is queued for a source that already has an unfinished job, or a
resumable one building a new generation; the check and the submit hold the
executor's ``sources_lock``, as a source deletion does.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal

from app.config.models import AppConfig
from app.errors import AppError
from app.publication.models import SERVING_STATUSES
from app.store.mirror import Generation, MirrorStore
from app.sync.projection import (
    expired_generations,
    fingerprint,
    projection_spec,
    rebuild_kind,
    visibility_deadline,
)

if TYPE_CHECKING:  # pragma: no cover - type-only
    from app.jobs.executor import JobExecutor

logger = logging.getLogger("silene.sync.maintenance")

# Share of the visibility delay after which a new full harvest is queued.
FRESHNESS_SHARE = 0.75
SUSPENSION_REASON = (
    "visibility_stale: a harvested source has not had its visibility checked "
    "within mirror.visibility_max_age_hours (decision I-6)"
)

SourceState = Literal[
    "serving", "rebuilding", "resync_required", "reupload_required", "visibility_stale"
]


@dataclass(frozen=True)
class SourceStatus:
    source_id: str
    state: SourceState
    records: int
    visibility_checked_at: str | None
    visibility_deadline: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "state": self.state,
            "records": self.records,
            "visibility_checked_at": self.visibility_checked_at,
            "visibility_deadline": self.visibility_deadline,
        }


def _numeric_source(source_id: str) -> int | None:
    head, _, tail = source_id.partition("-")
    return int(tail) if head == "source" and tail.isdigit() else None


def _is_harvested(source_id: str, kinds: dict[int, str]) -> bool:
    from app.importers import PULLED_KINDS

    number = _numeric_source(source_id)
    return number is not None and kinds.get(number) in PULLED_KINDS


def source_states(
    config: AppConfig,
    generations: list[Generation],
    *,
    kinds: dict[int, str],
    busy: set[str] | None = None,
    now: datetime | None = None,
) -> list[SourceStatus]:
    """Where each published source stands (admin status, I-15)."""
    live = fingerprint(config)
    spec = projection_spec(config)
    expired = {g.gen_id for g in expired_generations(config, generations, now=now)}
    out = []
    for gen in generations:
        state: SourceState = "serving"
        if gen.fingerprint != live:
            if gen.source_id in (busy or set()) or rebuild_kind(gen.projection, spec) == "local":
                state = "rebuilding"
            elif _is_harvested(gen.source_id, kinds):
                state = "resync_required"
            else:
                state = "reupload_required"
        elif gen.gen_id in expired:
            state = "visibility_stale"
        deadline = visibility_deadline(config, gen)
        out.append(
            SourceStatus(
                gen.source_id,
                state,
                gen.record_count,
                gen.visibility_checked_at,
                deadline.isoformat() if deadline else None,
            )
        )
    return out


def _busy_sources(jobs: JobExecutor) -> set[str]:
    from app.sync.task import NEW_GENERATION_MODES

    return {j.source_id for j in jobs.repository.blocking(None, NEW_GENERATION_MODES)}


def maintain(
    config: AppConfig,
    store: MirrorStore,
    jobs: JobExecutor,
    *,
    sources: dict[int, Any],
    submit_full: Any,
    suspend: Any,
    now: datetime | None = None,
) -> list[int]:
    """Queue what keeps the store servable; suspend past a deadline. Job ids queued.

    A generation whose source is no longer declared (deleted while Silene
    read an engine) is retired first, with its tombstones (I-15): nothing
    is published from a source that does not exist. While the operator
    has stopped the synchronisations (lot L6-g) nothing is queued, but a
    deadline passed still suspends.
    """
    if not config.mirror_mode:
        return []
    moment = now or datetime.now(timezone.utc)
    with jobs.sources_lock:
        queued = _queue(
            config,
            store,
            jobs,
            sources=sources,
            submit_full=submit_full,
            moment=moment,
            halted=jobs.halted is not None,
        )
    if (
        expired_generations(config, store.active_generations(), now=moment)
        and config.publication.status in SERVING_STATUSES
    ):
        suspend(SUSPENSION_REASON)
    return queued


def _queue(
    config: AppConfig,
    store: MirrorStore,
    jobs: JobExecutor,
    *,
    sources: dict[int, Any],
    submit_full: Any,
    moment: datetime,
    halted: bool = False,
) -> list[int]:
    """What :func:`maintain` queues, under the executor's ``sources_lock``.

    ``halted``: the synchronisations are stopped; a source no longer
    declared is still retired, nothing is queued.
    """
    generations = store.active_generations()
    busy = _busy_sources(jobs)
    spec = projection_spec(config)
    live = fingerprint(config)
    queued: list[int] = []
    for gen in generations:
        if gen.source_id in busy:
            continue
        number = _numeric_source(gen.source_id)
        source = sources.get(number) if number is not None else None
        if source is None:
            logger.warning("mirror_source_retired", extra={"source": gen.source_id})
            store.retire_source(gen.source_id)
            continue
        if halted:
            continue
        harvested = source is not None and _is_harvested(gen.source_id, {source.id: source.kind})
        try:
            if gen.fingerprint != live:
                if rebuild_kind(gen.projection, spec) == "local":
                    job = jobs.submit(
                        "mirror_sync",
                        gen.source_id,
                        {"mode": "rebuild"},
                        policy_revision=config.publication.revision,
                    )
                    queued.append(job.id)
                elif harvested:
                    queued.append(int(submit_full(source).id))
                continue
            deadline = visibility_deadline(config, gen)
            if deadline is None or not harvested:
                continue
            checked = datetime.fromisoformat(str(gen.visibility_checked_at).replace("Z", "+00:00"))
            if moment >= checked + (deadline - checked) * FRESHNESS_SHARE:
                queued.append(int(submit_full(source).id))
        except AppError:
            logger.exception("mirror_maintenance_submit_failed", extra={"source": gen.source_id})
    return queued


def maintain_live() -> list[int]:
    """:func:`maintain` on the live container (scheduler tick, after an apply)."""
    from app.admin_api.imports import submit_source
    from app.dependencies import container
    from app.publication import service

    config = container.config_manager.config
    if not config.mirror_mode:
        return []
    return maintain(
        config,
        container.mirror_store,
        container.jobs,
        sources={s.id: s for s in container.store.list_import_sources()},
        submit_full=lambda src: submit_source(src, "full"),
        suspend=lambda reason: service.suspend(reason),
    )
