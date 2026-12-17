"""The measurements the dashboard rests on, read from the running service (L6-d).

:func:`collect` is the only part of :mod:`app.dashboard` that reads the
service: the configuration and its active revision, the source (one
readiness check in direct mode, the stored jobs and generations in mirror
mode), the usage log, the backups, the restore state, the version check
and a self-check. It writes nothing, anywhere, and calls nothing that
writes: the backend is only asked whether it can answer a search
(``ready()``), as ``/v1/readyz`` does.

Each reading that fails is recorded as not measured (``None``), never as
a success: the zones turn it into ``inconnu`` or ``incident``.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.config.models import AppConfig
from app.publication.level_check import AssessmentRecord

logger = logging.getLogger("silene.dashboard")


def iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Check:
    """A check that ran: when, and whether it passed."""

    at: str
    ok: bool
    detail: str | None = None


@dataclass(frozen=True)
class Revision:
    number: int
    created_at: str | None
    origin: str | None


@dataclass(frozen=True)
class Run:
    """A finished synchronisation job of a source."""

    job_id: int
    state: str  # "activated" | "failed" | "cancelled"
    ended_at: str | None
    error_code: str | None = None
    partial: bool = False
    counters: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class MirrorSource:
    """One source of the store: what it serves and its last runs."""

    source_id: str
    kind: str | None
    label: str | None
    harvested: bool
    records: int | None = None
    activated_at: str | None = None
    state: str | None = None  # app.sync.maintenance.SourceState
    visibility_checked_at: str | None = None
    visibility_deadline: str | None = None
    last_success: Run | None = None
    last_finished: Run | None = None


@dataclass(frozen=True)
class Job:
    """An unfinished synchronisation job."""

    job_id: int
    source_id: str
    state: str
    resumable: bool
    counters: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class UsageWindow:
    total: int
    status_429: int
    status_5xx: int
    p50_ms: int | None
    p95_ms: int | None


@dataclass(frozen=True)
class Usage:
    day: UsageWindow
    week: UsageWindow


@dataclass(frozen=True)
class Readings:
    """Everything measured for one dashboard, at ``now``."""

    now: datetime
    config: AppConfig
    version: str
    revision: Revision | None = None
    seed_changed: bool = False
    network: dict[str, Any] = field(default_factory=dict)
    # Direct mode: the readiness check run for this dashboard.
    backend: Check | None = None
    last_backend_success: str | None = None
    assessment: AssessmentRecord | None = None
    credentials_missing: list[dict[str, Any]] = field(default_factory=list)
    # Mirror mode: ``None`` when the store could not be read.
    mirror_sources: tuple[MirrorSource, ...] | None = None
    sync_jobs: tuple[Job, ...] = ()
    usage: Usage | None = None
    keys: dict[str, int] | None = None
    retention: dict[str, Any] | None = None
    latest_backup: dict[str, Any] | None = None
    restore: dict[str, Any] | None = None
    release: dict[str, Any] = field(default_factory=dict)
    selfcheck: Check | None = None
    # Where the data lives (INS-07): shown, never measured.
    paths: dict[str, str] = field(default_factory=dict)

    @property
    def at(self) -> str:
        return iso(self.now)


# The last time the source answered a dashboard's readiness check, in
# this process (direct mode); ``None`` until one did.
_last_success_lock = threading.Lock()
_last_success: dict[str, str] = {}


def _remember_success(url: str, at: str) -> str | None:
    with _last_success_lock:
        _last_success[url] = at
        return at


def _last_success_for(url: str) -> str | None:
    with _last_success_lock:
        return _last_success.get(url)


def _backend_check(config: AppConfig, now: datetime) -> tuple[Check, str | None]:
    from app.dependencies import container

    at = iso(now)
    try:
        ready = bool(container.adapter.ready())
    except Exception as exc:  # any failure is a failed check, never a crash
        logger.info("dashboard_backend_check_failed", extra={"error_type": type(exc).__name__})
        return Check(at, False, _why_not(config, "unavailable")), _last_success_for(
            config.backend.url
        )
    if not ready:
        return Check(at, False, _why_not(config, "not_ready")), _last_success_for(
            config.backend.url
        )
    return Check(at, True), _remember_success(config.backend.url, at)


def _why_not(config: AppConfig, otherwise: str) -> str:
    """``internal_not_confirmed`` when the source's name needs it (I-60), else ``otherwise``.

    Its name is resolved only, nothing is sent: the dashboard then
    proposes to confirm that the source is the institution's server.
    """
    from app.network.egress import preflight

    try:
        verdict = preflight(config.backend.url, config.backend.address_scope)
    except Exception:  # a reading that fails is not measured, never a crash
        return otherwise
    return "internal_not_confirmed" if verdict == "needs_confirmation" else otherwise


def _revision() -> tuple[Revision | None, bool]:
    """The active revision, and whether the seed changed since its import (I-31)."""
    from app.config.seed import seed_state
    from app.dependencies import container
    from app.errors import AppError

    store = container.config_manager.store
    try:
        pointer = store.pointer()
        if pointer is None:
            return None, False
        info = store.info(pointer.revision)
        changed = seed_state(pointer.seed_sha256).changed
    except (AppError, OSError, ValueError):
        return None, False
    return Revision(pointer.revision, info.created_at or None, info.origin), changed


def _run(job: Any) -> Run:
    return Run(
        job_id=job.id,
        state=job.state,
        ended_at=job.ended_at,
        error_code=job.error_code,
        partial=bool(job.partial),
        counters={k: int(v) for k, v in job.counters.items()},
    )


def _mirror(
    config: AppConfig, now: datetime
) -> tuple[tuple[MirrorSource, ...] | None, tuple[Job, ...]]:
    from app.dependencies import container
    from app.importers import PULLED_KINDS
    from app.sync.maintenance import source_states

    try:
        generations = container.mirror_store.active_generations()
        repository = container.jobs.repository
        unfinished = [j for j in repository.unfinished() if j.kind == "mirror_sync"]
        imports = {f"source-{s.id}": s for s in container.store.list_import_sources()}
        kinds = {s.id: s.kind for s in imports.values()}
        busy = {j.source_id for j in unfinished}
        states = {
            s.source_id: s
            for s in source_states(config, generations, kinds=kinds, busy=busy, now=now)
        }
        by_source = {g.source_id: g for g in generations}
        sources = []
        for source_id in sorted(set(imports) | set(by_source)):
            declared = imports.get(source_id)
            generation = by_source.get(source_id)
            status = states.get(source_id)
            history = [j for j in repository.for_source(source_id, 50) if j.kind == "mirror_sync"]
            finished = [j for j in history if j.state in {"activated", "failed", "cancelled"}]
            success = next((j for j in finished if j.state == "activated"), None)
            sources.append(
                MirrorSource(
                    source_id=source_id,
                    kind=declared.kind if declared else None,
                    label=declared.label if declared else None,
                    harvested=bool(declared and declared.kind in PULLED_KINDS),
                    records=generation.record_count if generation else None,
                    activated_at=generation.activated_at if generation else None,
                    state=status.state if status else None,
                    visibility_checked_at=status.visibility_checked_at if status else None,
                    visibility_deadline=status.visibility_deadline if status else None,
                    last_success=_run(success) if success else None,
                    last_finished=_run(finished[0]) if finished else None,
                )
            )
        jobs = tuple(
            Job(j.id, j.source_id, j.state, j.resumable, dict(j.counters)) for j in unfinished
        )
    except Exception as exc:  # unreadable store: not measured
        logger.warning("dashboard_mirror_unreadable", extra={"error_type": type(exc).__name__})
        return None, ()
    return tuple(sources), jobs


def _usage(now: datetime) -> tuple[Usage | None, dict[str, int] | None]:
    from app.dependencies import container

    store = container.store
    try:
        day = store.public_usage_window(iso(now - timedelta(days=1)))
        week = store.public_usage_window(iso(now - timedelta(days=7)))
        keys = store.active_key_counts()
    except Exception as exc:
        logger.warning("dashboard_usage_unreadable", extra={"error_type": type(exc).__name__})
        return None, None

    def window(raw: dict[str, int | None]) -> UsageWindow:
        return UsageWindow(
            total=int(raw["total"] or 0),
            status_429=int(raw["status_429"] or 0),
            status_5xx=int(raw["status_5xx"] or 0),
            p50_ms=raw["p50_ms"],
            p95_ms=raw["p95_ms"],
        )

    return Usage(window(day), window(week)), keys


def _backups() -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any] | None]:
    from app.maintenance import backups
    from app.runtime_paths import get_home_dir
    from app.update import restore

    try:
        retention = backups.retention()
        listed = backups.list_backups()
    except Exception as exc:
        logger.warning("dashboard_backups_unreadable", extra={"error_type": type(exc).__name__})
        retention, listed = None, []
    dated = [b for b in (listed or []) if b.get("created_at")]
    latest = max(dated, key=lambda b: str(b["created_at"])) if dated else None
    try:
        restore_state: dict[str, Any] | None = restore.state(get_home_dir())
    except Exception:
        restore_state = None
    return retention, latest, restore_state


def _release(config: AppConfig) -> dict[str, Any]:
    from app.admin_api import releases

    if not config.maintenance.release_check:
        return {"enabled": False}
    # At most one bounded call (5 s) per 24 hours; the answer is cached.
    return {"enabled": True, "payload": releases._get_payload_cached()}


def _selfcheck(now: datetime) -> Check:
    """What ``silene selfcheck`` checks that a serving process can check."""
    from app.runtime_paths import get_home_dir
    from app.store.environment import MIN_SQLITE, fts5_available, network_share, sqlite_version

    at = iso(now)
    try:
        if sqlite_version() < MIN_SQLITE:
            return Check(at, False, "sqlite_too_old")
        if not fts5_available():
            return Check(at, False, "fts5_missing")
        if network_share(get_home_dir()) is not None:
            return Check(at, False, "network_share")
    except Exception:
        return Check(at, False, "failed")
    return Check(at, True)


def collect(now: datetime | None = None) -> Readings:
    """Measure everything the dashboard shows, now."""
    from app import __version__
    from app.dependencies import container
    from app.maintenance.credentials import missing_credentials
    from app.network import service as network_service

    moment = now or datetime.now(timezone.utc)
    config = container.config_manager.config
    revision, seed_changed = _revision()
    backend: Check | None = None
    last_success: str | None = None
    mirror_sources: tuple[MirrorSource, ...] | None = None
    jobs: tuple[Job, ...] = ()
    if config.mirror_mode:
        mirror_sources, jobs = _mirror(config, moment)
    else:
        backend, last_success = _backend_check(config, moment)
    usage, keys = _usage(moment)
    retention, latest, restore_state = _backups()
    try:
        network = network_service.state(config)
    except Exception:
        network = {"state": None}
    return Readings(
        now=moment,
        config=config,
        version=__version__,
        revision=revision,
        seed_changed=seed_changed,
        network=network,
        backend=backend,
        last_backend_success=last_success,
        assessment=container.support_assessment,
        credentials_missing=missing_credentials(config),
        mirror_sources=mirror_sources,
        sync_jobs=jobs,
        usage=usage,
        keys=keys,
        retention=retention,
        latest_backup=latest,
        restore=restore_state,
        release=_release(config),
        selfcheck=_selfcheck(moment),
        paths=_paths(),
    )


def _paths() -> dict[str, str]:
    from app.dependencies import container
    from app.runtime_paths import get_home_dir

    return {
        "home": str(get_home_dir()),
        "config": str(container.config_manager.store.config_dir),
        "state_db": str(container.store.db_path),
    }
