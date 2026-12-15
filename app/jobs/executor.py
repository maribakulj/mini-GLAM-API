"""The job executor (spec V1 §10.2, decision I-4).

* one worker thread in the Silene process; one write job at a time for
  the whole instance, the others wait in ``queued``;
* jobs persist in the state database and follow §10.2::

      queued -> running -> validating -> ready -> activated
                  |-> paused (-> queued on resume)
                  |-> failed      validating -> failed
                  |-> cancelled   ready -> cancelled

* pause and cancel are cooperative: a task calls :meth:`JobContext.check`
  between two pages, and stops there;
* a job found ``running`` or ``validating`` at start-up was cut off: it
  becomes ``failed`` with ``error_code = "interrupted"`` and can be
  resumed from its checkpoint (the mirror holds the authoritative one,
  with the data, D-1), or cancelled. This recovery runs once, when the
  process builds its one executor; an interrupted upload job loses its
  file then (``error_code = "upload_interrupted"``, not resumable);
* stopping the executor pauses the running job at its next check;
* a job may own an uploaded file (``params``: ``file_path`` and
  ``uploaded``): it is removed as soon as the job can no longer resume;
* a partial failure (some records rejected) is told apart from a full
  success (``partial``).

A task is registered per kind and implements :class:`Task`.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from app.errors import AppError
from app.storage.sqlite_store import SQLiteStore

logger = logging.getLogger(__name__)

JobState = Literal[
    "queued", "running", "paused", "validating", "ready", "activated", "failed", "cancelled"
]
TERMINAL: frozenset[str] = frozenset({"activated", "failed", "cancelled"})
MAX_ERRORS = 20

# Error code of a job cut off by the end of its process: it may resume.
INTERRUPTED = "interrupted"
# Error code of an upload job cut off by the end of its process: its file is
# gone, it cannot resume (the operator uploads the file again).
UPLOAD_INTERRUPTED = "upload_interrupted"

# §10.2, plus resume (paused -> queued) and, only with error_code
# "interrupted", resume after interruption (failed -> queued) or giving it
# up (failed -> cancelled).
TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelled"}),
    "running": frozenset({"validating", "paused", "failed", "cancelled"}),
    "paused": frozenset({"queued", "cancelled"}),
    "validating": frozenset({"ready", "failed"}),
    "ready": frozenset({"activated", "cancelled"}),
    "failed": frozenset({"queued", "cancelled"}),
    "activated": frozenset(),
    "cancelled": frozenset(),
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    source_id: str
    state: JobState
    params: dict[str, Any]
    generation: int | None
    policy_revision: int | None
    auto_activate: bool
    created_at: str
    started_at: str | None
    ended_at: str | None
    checkpoint: str | None
    counters: dict[str, int]
    errors: list[dict[str, str]]
    error_code: str | None
    partial: bool
    # The configuration revision live when the job was submitted (OPS-02).
    config_revision: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "source_id": self.source_id,
            "state": self.state,
            "generation": self.generation,
            "policy_revision": self.policy_revision,
            "config_revision": self.config_revision,
            "auto_activate": self.auto_activate,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "checkpoint": self.checkpoint,
            "counters": dict(self.counters),
            "errors": list(self.errors),
            "error_code": self.error_code,
            "partial": self.partial,
            "resumable": self.resumable,
        }

    @property
    def resumable(self) -> bool:
        """Paused, or cut off by the end of its process (resumes at its checkpoint)."""
        return self.state == "paused" or (self.state == "failed" and self.error_code == INTERRUPTED)

    @property
    def upload_path(self) -> str | None:
        """The uploaded file this job owns, if any (removed when it ends)."""
        path = self.params.get("file_path")
        return str(path) if path and self.params.get("uploaded") else None


class JobRepository:
    """The ``jobs`` table of the state database.

    ``store`` may be a callable: the repository then follows the live state
    store across configuration reloads (one executor per process).
    """

    def __init__(self, store: SQLiteStore | Callable[[], SQLiteStore]) -> None:
        self._store_ref = store

    @property
    def store(self) -> SQLiteStore:
        ref = self._store_ref
        return ref if isinstance(ref, SQLiteStore) else ref()

    @staticmethod
    def _job(row: Any) -> Job:
        return Job(
            id=int(row["id"]),
            kind=str(row["kind"]),
            source_id=str(row["source_id"]),
            state=row["state"],
            params=json.loads(row["params"] or "{}"),
            generation=row["generation"],
            policy_revision=row["policy_revision"],
            auto_activate=bool(row["auto_activate"]),
            created_at=str(row["created_at"]),
            started_at=row["started_at"],
            ended_at=row["ended_at"],
            checkpoint=row["checkpoint"],
            counters=json.loads(row["counters"] or "{}"),
            errors=json.loads(row["errors"] or "[]"),
            error_code=row["error_code"],
            partial=bool(row["partial"]),
            config_revision=row["config_revision"],
        )

    def create(
        self,
        kind: str,
        source_id: str,
        params: dict[str, Any],
        *,
        policy_revision: int | None,
        auto_activate: bool,
        config_revision: int | None = None,
    ) -> Job:
        conn = self.store._connect()
        cursor = conn.execute(
            "INSERT INTO jobs (kind, source_id, state, params, policy_revision, auto_activate, "
            "created_at, config_revision) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?)",
            (
                kind,
                source_id,
                json.dumps(params, sort_keys=True),
                policy_revision,
                int(auto_activate),
                _now(),
                config_revision,
            ),
        )
        conn.commit()
        return self.get(int(cursor.lastrowid or 0))

    def get(self, job_id: int) -> Job:
        row = self.store._connect().execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise AppError("not_found", f"No job {job_id}", {"job_id": job_id}, status_code=404)
        return self._job(row)

    def recent(self, limit: int = 50) -> list[Job]:
        rows = self.store._connect().execute(
            "SELECT * FROM jobs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)
        )
        return [self._job(r) for r in rows]

    def for_source(self, source_id: str, limit: int = 20) -> list[Job]:
        rows = self.store._connect().execute(
            "SELECT * FROM jobs WHERE source_id = ? ORDER BY id DESC LIMIT ?",
            (source_id, max(1, min(limit, 200))),
        )
        return [self._job(r) for r in rows]

    def unfinished(self, source_id: str | None = None) -> list[Job]:
        """Jobs not in a terminal state, oldest first; of ``source_id`` if given."""
        marks = ",".join("?" * len(TERMINAL))
        sql = f"SELECT * FROM jobs WHERE state NOT IN ({marks})"  # noqa: S608
        params: list[Any] = sorted(TERMINAL)
        if source_id is not None:
            sql += " AND source_id = ?"
            params.append(source_id)
        rows = self.store._connect().execute(f"{sql} ORDER BY id", params)
        return [self._job(r) for r in rows]

    def blocking(self, source_id: str | None, resumable_modes: Collection[str]) -> list[Job]:
        """Jobs that keep ``source_id`` (or any source) from taking another write job.

        Every unfinished job, and every job interrupted with a partial new
        generation (``params.mode`` in ``resumable_modes``, a checkpoint or
        a generation recorded): resuming it must not race a newer one.
        """
        out = self.unfinished(source_id)
        sql = "SELECT * FROM jobs WHERE state = 'failed' AND error_code = ?"
        params: list[Any] = [INTERRUPTED]
        if source_id is not None:
            sql += " AND source_id = ?"
            params.append(source_id)
        for row in self.store._connect().execute(f"{sql} ORDER BY id", params):
            job = self._job(row)
            if job.params.get("mode") in resumable_modes and (
                job.checkpoint is not None or job.generation is not None
            ):
                out.append(job)
        return sorted(out, key=lambda j: j.id)

    def next_queued(self) -> Job | None:
        row = (
            self.store._connect()
            .execute("SELECT * FROM jobs WHERE state = 'queued' ORDER BY id LIMIT 1")
            .fetchone()
        )
        return self._job(row) if row is not None else None

    def transition(self, job_id: int, target: JobState, **fields: Any) -> Job:
        """Move ``job_id`` to ``target`` if §10.2 allows it (``409`` otherwise)."""
        conn = self.store._connect()
        job = self.get(job_id)
        allowed = TRANSITIONS[job.state]
        if target not in allowed or (job.state == "failed" and job.error_code != INTERRUPTED):
            raise AppError(
                "conflict",
                f"Job {job_id} is {job.state}: it cannot become {target}",
                {"job_id": job_id, "state": job.state, "target": target},
                status_code=409,
            )
        updates: dict[str, Any] = {"state": target, **fields}
        if target == "running" and job.started_at is None:
            updates.setdefault("started_at", _now())
        if target in TERMINAL:
            updates.setdefault("ended_at", _now())
        if target == "queued":
            updates.setdefault("error_code", None)
            updates.setdefault("ended_at", None)
        sets = ", ".join(f"{name} = ?" for name in updates)
        values = [
            json.dumps(v, sort_keys=True) if name in {"counters", "errors"} else v
            for name, v in updates.items()
        ]
        # Compare-and-set on the state read above: no lost transition.
        cursor = conn.execute(
            f"UPDATE jobs SET {sets} WHERE id = ? AND state = ?",  # noqa: S608 - fixed names
            [*values, job_id, job.state],
        )
        conn.commit()
        if cursor.rowcount != 1:
            raise AppError("conflict", f"Job {job_id} changed meanwhile", status_code=409)
        return self.get(job_id)

    def update(self, job_id: int, **fields: Any) -> None:
        """Progress fields only (checkpoint, counters, errors, generation, partial)."""
        allowed = {"checkpoint", "counters", "errors", "generation", "partial"}
        if not fields or set(fields) - allowed:
            raise ValueError(f"not a progress field: {sorted(set(fields) - allowed)}")
        sets = ", ".join(f"{name} = ?" for name in fields)
        values = [
            json.dumps(v, sort_keys=True) if name in {"counters", "errors"} else v
            for name, v in fields.items()
        ]
        conn = self.store._connect()
        conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", [*values, job_id])  # noqa: S608
        conn.commit()

    def interrupted_at_start(self) -> list[int]:
        """``running``/``validating`` jobs from a previous process: ``failed (interrupted)``."""
        conn = self.store._connect()
        rows = [
            int(r[0])
            for r in conn.execute("SELECT id FROM jobs WHERE state IN ('running', 'validating')")
        ]
        for job_id in rows:
            conn.execute(
                "UPDATE jobs SET state = 'failed', error_code = ?, ended_at = ? WHERE id = ?",
                (INTERRUPTED, _now(), job_id),
            )
        conn.commit()
        return rows

    # -- the stop of synchronisations (lot L6-g, spec V1 §13.4) -------------

    def halt(self, key_id: str | None) -> dict[str, Any]:
        """Record that synchronisations are stopped (kept across restarts)."""
        conn = self.store._connect()
        conn.execute(
            "INSERT INTO jobs_halt (id, halted_at, key_id) VALUES (1, ?, ?) "
            "ON CONFLICT (id) DO NOTHING",
            (_now(), key_id),
        )
        conn.commit()
        return self.halted() or {}

    def halted(self) -> dict[str, Any] | None:
        """When and by whom synchronisations were stopped; ``None`` if they run."""
        row = (
            self.store._connect()
            .execute("SELECT halted_at, key_id FROM jobs_halt WHERE id = 1")
            .fetchone()
        )
        if row is None:
            return None
        return {"halted_at": str(row["halted_at"]), "key_id": row["key_id"]}

    def unhalt(self) -> bool:
        """Synchronisations may run again; ``False`` if they were not stopped."""
        conn = self.store._connect()
        cursor = conn.execute("DELETE FROM jobs_halt WHERE id = 1")
        conn.commit()
        return cursor.rowcount > 0

    def upload_lost(self, job_id: int) -> None:
        """An interrupted upload job whose file was removed: it cannot resume."""
        job = self.get(job_id)
        errors = [
            *job.errors,
            {"code": UPLOAD_INTERRUPTED, "message": "Interrupted: upload the file again"},
        ][:MAX_ERRORS]
        conn = self.store._connect()
        conn.execute(
            "UPDATE jobs SET error_code = ?, errors = ? WHERE id = ? AND state = 'failed' "
            "AND error_code = ?",
            (UPLOAD_INTERRUPTED, json.dumps(errors, sort_keys=True), job_id, INTERRUPTED),
        )
        conn.commit()


class JobStopped(Exception):
    """Raised by :meth:`JobContext.check` when a pause or cancel was asked."""

    def __init__(self, target: Literal["paused", "cancelled"]) -> None:
        super().__init__(target)
        self.target = target


@dataclass
class JobContext:
    """What a task sees: its job, and how to report and stop."""

    job: Job
    repository: JobRepository
    _requests: dict[int, str]
    counters: dict[str, int] = field(default_factory=dict)
    errors: list[dict[str, str]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.counters = dict(self.job.counters)
        self.errors = list(self.job.errors)

    def check(self) -> None:
        """Between two pages: stop here if a pause or a cancel was asked."""
        wanted = self._requests.get(self.job.id)
        if wanted in {"paused", "cancelled"}:
            raise JobStopped(wanted)  # type: ignore[arg-type]

    def progress(
        self,
        *,
        checkpoint: str | None = None,
        counters: dict[str, int] | None = None,
        generation: int | None = None,
    ) -> None:
        if counters:
            for name, value in counters.items():
                self.counters[name] = self.counters.get(name, 0) + int(value)
        fields: dict[str, Any] = {"counters": self.counters}
        if checkpoint is not None:
            fields["checkpoint"] = checkpoint
        if generation is not None:
            fields["generation"] = generation
            self.job = self.repository.get(self.job.id)
        self.repository.update(self.job.id, **fields)

    def error(self, code: str, message: str) -> None:
        """A bounded list of errors (never record content)."""
        if len(self.errors) < MAX_ERRORS:
            self.errors.append({"code": code, "message": message[:500]})
            self.repository.update(self.job.id, errors=self.errors)

    @property
    def generation(self) -> int | None:
        return self.repository.get(self.job.id).generation


class Task(Protocol):
    def run(self, ctx: JobContext) -> None:
        """Write pages; call ``ctx.check()`` between two of them."""

    def validate(self, ctx: JobContext) -> None:
        """Raise :class:`~app.errors.AppError` when the result must not be activated."""

    def activate(self, ctx: JobContext) -> None:
        """Make the result visible (an atomic generation switch)."""

    def abandon(self, ctx: JobContext) -> None:
        """A cancelled or failed job: discard what it built, if anything."""


TaskFactory = Callable[[Job], Task]


def discard_staged(value: object) -> None:
    """Remove a staged upload, if it is one (never a path outside the staging directory)."""
    from app.runtime_paths import staged_file

    try:
        path = staged_file(value)
    except AppError:
        logger.warning("staged_file_not_confined: not removed", extra={"path": str(value)[:300]})
        return
    with contextlib.suppress(OSError):
        os.remove(path)


def _discard_upload(job: Job) -> None:
    """No raw copy of an upload outlives its job (I-8, SEC-04)."""
    path = job.upload_path
    if path is not None:
        discard_staged(path)


class JobExecutor:
    """One worker thread, one write job at a time (I-4).

    Build one per process: the constructor recovers the jobs a previous
    process left running (:meth:`JobRepository.interrupted_at_start`).
    """

    # Seconds :meth:`activate` waits for a running job before answering 409.
    activate_wait: float = 5.0

    def __init__(
        self,
        repository: JobRepository,
        *,
        start_thread: bool = True,
        factories: Mapping[str, TaskFactory] | None = None,
        config_revision: Callable[[], int | None] | None = None,
        haltable: Collection[str] = (),
    ) -> None:
        self.repository = repository
        # Kinds refused while synchronisations are stopped (L6-g): what
        # copies from the source. A backup still runs: it is how the
        # operator exports before removing Silene.
        self.haltable: frozenset[str] = frozenset(haltable)
        # The live configuration revision, recorded on each job (OPS-02).
        self._config_revision = config_revision or (lambda: None)
        self._factories: dict[str, TaskFactory] = dict(factories or {})
        self._requests: dict[int, str] = {}
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._busy = threading.Lock()
        self._current: int | None = None
        self._thread: threading.Thread | None = None
        self._start_thread = start_thread
        # Held while a source is checked for jobs then given one, or deleted
        # (API, UI, scheduler, maintenance): the two never interleave.
        self.sources_lock = threading.RLock()
        self.recovered = self._recover()

    def _recover(self) -> list[int]:
        """Jobs cut off by the end of the previous process (once, at start)."""
        recovered = self.repository.interrupted_at_start()
        for job_id in recovered:
            job = self.repository.get(job_id)
            if job.upload_path is None:
                continue
            # The file is not kept for a resume: what was built is given up.
            self._abandon(job)
            _discard_upload(job)
            self.repository.upload_lost(job_id)
        return recovered

    # -- registration and submission ---------------------------------------

    def register(self, kind: str, factory: TaskFactory) -> None:
        self._factories[kind] = factory

    def submit(
        self,
        kind: str,
        source_id: str,
        params: dict[str, Any] | None = None,
        *,
        policy_revision: int | None = None,
        auto_activate: bool = True,
    ) -> Job:
        if kind not in self._factories:
            raise AppError("invalid_parameter", f"Unknown job kind: {kind}", status_code=400)
        self._refuse_if_halted(kind)
        job = self.repository.create(
            kind,
            source_id,
            params or {},
            policy_revision=policy_revision,
            auto_activate=auto_activate,
            config_revision=self._config_revision(),
        )
        self._kick()
        return job

    # -- operator controls -------------------------------------------------

    def pause(self, job_id: int) -> Job:
        job = self.repository.get(job_id)
        if job.state != "running":
            raise AppError(
                "conflict",
                f"Job {job_id} is {job.state}: only a running job pauses",
                status_code=409,
            )
        self._requests[job_id] = "paused"
        return job

    def cancel(self, job_id: int) -> Job:
        job = self.repository.get(job_id)
        if job.state == "running":
            self._requests[job_id] = "cancelled"
            return job
        if job.state in {"queued", "paused", "ready"} or (
            job.state == "failed" and job.error_code == INTERRUPTED
        ):
            self._abandon(job)
            return self._end(job_id, "cancelled")
        raise AppError(
            "conflict", f"Job {job_id} is {job.state}: it cannot be cancelled", status_code=409
        )

    def resume(self, job_id: int) -> Job:
        """A paused job, or one interrupted by a stop: back in the queue, at its checkpoint."""
        self._refuse_if_halted(self.repository.get(job_id).kind)
        job = self.repository.transition(job_id, "queued")
        self._kick()
        return job

    @property
    def halted(self) -> dict[str, Any] | None:
        """When synchronisations were stopped (:meth:`stop_all`); ``None`` if they run."""
        return self.repository.halted()

    def _refuse_if_halted(self, kind: str) -> None:
        if kind in self.haltable and self.repository.halted() is not None:
            raise AppError(
                "jobs_halted",
                "Synchronisations are stopped: resume them first",
                {"kind": kind},
                status_code=409,
            )

    def stop_all(
        self, key_id: str | None = None, *, kinds: Collection[str] | None = None
    ) -> dict[str, list[int]]:
        """Stop synchronisations until :meth:`resume_all` (spec V1 §13.4, lot L6-g).

        The stop is recorded first, so nothing new is queued meanwhile;
        then every unfinished job (of ``kinds`` if given) is cancelled: at
        once when it waits (queued, paused, ready, interrupted), at its
        next check when it runs or validates (``stopping``). Idempotent.
        """
        self.repository.halt(key_id)
        cancelled: list[int] = []
        stopping: list[int] = []
        interrupted = self.repository.store._connect().execute(
            "SELECT id FROM jobs WHERE state = 'failed' AND error_code = ?", (INTERRUPTED,)
        )
        ids = sorted(
            {j.id for j in self.repository.unfinished()} | {int(r[0]) for r in interrupted}
        )
        for job_id in ids:
            job = self.repository.get(job_id)
            if kinds is not None and job.kind not in kinds:
                continue
            if job.state in {"running", "validating"}:
                self._requests[job_id] = "cancelled"
                stopping.append(job_id)
                continue
            try:
                self.cancel(job_id)
            except AppError:
                # Ended meanwhile (it was the running one): nothing to stop.
                continue
            cancelled.append(job_id)
        logger.warning(
            "jobs_stopped", extra={"cancelled": cancelled, "stopping": stopping, "key_id": key_id}
        )
        return {"cancelled": cancelled, "stopping": stopping}

    def resume_all(self) -> bool:
        """Let synchronisations run again; ``False`` if they were not stopped.

        Cancelled jobs stay cancelled: the scheduler queues the next run.
        """
        resumed = self.repository.unhalt()
        if resumed:
            logger.info("jobs_resumed")
        return resumed

    def activate(self, job_id: int) -> Job:
        """Activate a ``ready`` job that waited for the operator.

        Activation writes: it waits :attr:`activate_wait` seconds at most for
        a running job, then answers ``409 executor_busy``.
        """
        job = self.repository.get(job_id)
        self._refuse_if_halted(job.kind)
        if job.state != "ready":
            raise AppError("conflict", f"Job {job_id} is {job.state}, not ready", status_code=409)
        if not self._busy.acquire(timeout=self.activate_wait):
            raise AppError(
                "executor_busy",
                "Another job is writing: activate this one once it has finished",
                {"job_id": job_id},
                status_code=409,
            )
        try:
            job = self.repository.get(job_id)
            if job.state != "ready":
                raise AppError(
                    "conflict", f"Job {job_id} is {job.state}, not ready", status_code=409
                )
            ctx = JobContext(job, self.repository, self._requests)
            self._task(job).activate(ctx)
            return self._end(job_id, "activated")
        finally:
            self._busy.release()

    # -- the worker --------------------------------------------------------

    def _kick(self) -> None:
        if not self._start_thread:
            return
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="silene-jobs", daemon=True)
            self._thread.start()
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if not self.run_next():
                self._wake.wait(timeout=5.0)
                self._wake.clear()

    def stop(self, timeout: float = 10.0) -> None:
        """Stop the worker; the running job pauses at its next check (resumable)."""
        self._stop.set()
        self._wake.set()
        current = self._current
        if current is not None and self._requests.get(current) != "cancelled":
            self._requests[current] = "paused"
        for job_id, state in list(self._requests.items()):
            if state != "cancelled":
                self._requests[job_id] = "paused"
        if self._thread is not None:
            self._thread.join(timeout)

    def _task(self, job: Job) -> Task:
        factory = self._factories.get(job.kind)
        if factory is None:
            raise AppError("invalid_parameter", f"Unknown job kind: {job.kind}", status_code=400)
        return factory(job)

    def _end(self, job_id: int, target: JobState, **fields: Any) -> Job:
        """Transition ``job_id``; a job that can no longer resume loses its upload."""
        job = self.repository.transition(job_id, target, **fields)
        if job.state in TERMINAL and not job.resumable:
            _discard_upload(job)
        return job

    def _abandon(self, job: Job, task: Task | None = None) -> None:
        if task is None and job.kind not in self._factories:
            return
        try:
            (task or self._task(job)).abandon(JobContext(job, self.repository, self._requests))
        except Exception:
            logger.exception("job_abandon_failed", extra={"job_id": job.id})

    def run_next(self) -> bool:
        """Run the oldest queued job to its end, in this thread. ``False``: none."""
        with self._busy:
            job = self.repository.next_queued()
            if job is None:
                return False
            self._run(job)
            return True

    def _run(self, job: Job) -> None:
        job = self.repository.transition(job.id, "running")
        self._current = job.id
        ctx = JobContext(job, self.repository, self._requests)
        task: Task | None = None
        try:
            task = self._task(job)
            task.run(ctx)
            self.repository.transition(job.id, "validating")
            task.validate(ctx)
            partial = bool(ctx.counters.get("rejected") or ctx.counters.get("invalid"))
            self.repository.transition(job.id, "ready", partial=int(partial))
            if job.auto_activate:
                # A cancel asked while it validated (stop_all) stops it here,
                # before anything becomes visible.
                ctx.check()
                task.activate(ctx)
                self._end(job.id, "activated")
        except JobStopped as stop:
            if stop.target == "cancelled":
                self._abandon(self.repository.get(job.id), task)
                if self.repository.get(job.id).state == "validating":
                    # Cancelled while it validated (stop_all): never activated.
                    self.repository.transition(job.id, "ready")
            self._end(job.id, stop.target)
        except Exception as exc:
            code = exc.code if isinstance(exc, AppError) else "job_failed"
            message = exc.message if isinstance(exc, AppError) else type(exc).__name__
            ctx.error(code, message)
            logger.warning("job_failed", extra={"job_id": job.id, "code": code})
            current = self.repository.get(job.id)
            # A failed activation leaves the job ready, its result intact,
            # for the operator to activate again.
            if current.state in {"running", "validating"}:
                self._abandon(current, task)
                self._end(job.id, "failed", error_code=code)
        finally:
            self._current = None
            self._requests.pop(job.id, None)
