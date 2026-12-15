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
  with the data, D-1);
* a partial failure (some records rejected) is told apart from a full
  success (``partial``).

A task is registered per kind and implements :class:`Task`.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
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

# §10.2, plus resume (paused -> queued) and resume after interruption
# (failed -> queued, only with error_code "interrupted").
TRANSITIONS: dict[str, frozenset[str]] = {
    "queued": frozenset({"running", "cancelled"}),
    "running": frozenset({"validating", "paused", "failed", "cancelled"}),
    "paused": frozenset({"queued", "cancelled"}),
    "validating": frozenset({"ready", "failed"}),
    "ready": frozenset({"activated", "cancelled"}),
    "failed": frozenset({"queued"}),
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

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "source_id": self.source_id,
            "state": self.state,
            "generation": self.generation,
            "policy_revision": self.policy_revision,
            "auto_activate": self.auto_activate,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "checkpoint": self.checkpoint,
            "counters": dict(self.counters),
            "errors": list(self.errors),
            "error_code": self.error_code,
            "partial": self.partial,
            "resumable": self.state == "paused"
            or (self.state == "failed" and self.error_code == "interrupted"),
        }


class JobRepository:
    """The ``jobs`` table of the state database."""

    def __init__(self, store: SQLiteStore) -> None:
        self.store = store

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
        )

    def create(
        self,
        kind: str,
        source_id: str,
        params: dict[str, Any],
        *,
        policy_revision: int | None,
        auto_activate: bool,
    ) -> Job:
        conn = self.store._connect()
        cursor = conn.execute(
            "INSERT INTO jobs (kind, source_id, state, params, policy_revision, auto_activate, "
            "created_at) VALUES (?, ?, 'queued', ?, ?, ?, ?)",
            (
                kind,
                source_id,
                json.dumps(params, sort_keys=True),
                policy_revision,
                int(auto_activate),
                _now(),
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
        if target not in allowed or (
            job.state == "failed" and target == "queued" and job.error_code != "interrupted"
        ):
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
                "UPDATE jobs SET state = 'failed', error_code = 'interrupted', ended_at = ? "
                "WHERE id = ?",
                (_now(), job_id),
            )
        conn.commit()
        return rows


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


class JobExecutor:
    """One worker thread, one write job at a time (I-4)."""

    def __init__(self, repository: JobRepository, *, start_thread: bool = True) -> None:
        self.repository = repository
        self._factories: dict[str, TaskFactory] = {}
        self._requests: dict[int, str] = {}
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._busy = threading.Lock()
        self._thread: threading.Thread | None = None
        self._start_thread = start_thread
        self.recovered = repository.interrupted_at_start()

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
        job = self.repository.create(
            kind,
            source_id,
            params or {},
            policy_revision=policy_revision,
            auto_activate=auto_activate,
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
        if job.state in {"queued", "paused", "ready"}:
            self._abandon(job)
            return self.repository.transition(job_id, "cancelled")
        raise AppError(
            "conflict", f"Job {job_id} is {job.state}: it cannot be cancelled", status_code=409
        )

    def resume(self, job_id: int) -> Job:
        """A paused job, or one interrupted by a stop: back in the queue, at its checkpoint."""
        job = self.repository.transition(job_id, "queued")
        self._kick()
        return job

    def activate(self, job_id: int) -> Job:
        """Activate a ``ready`` job that waited for the operator."""
        job = self.repository.get(job_id)
        if job.state != "ready":
            raise AppError("conflict", f"Job {job_id} is {job.state}, not ready", status_code=409)
        with self._busy:
            ctx = JobContext(job, self.repository, self._requests)
            self._task(job).activate(ctx)
            return self.repository.transition(job_id, "activated")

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
        self._stop.set()
        self._wake.set()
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
                task.activate(ctx)
                self.repository.transition(job.id, "activated")
        except JobStopped as stop:
            if stop.target == "cancelled":
                self._abandon(self.repository.get(job.id), task)
            self.repository.transition(job.id, stop.target)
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
                self.repository.transition(job.id, "failed", error_code=code)
        finally:
            self._requests.pop(job.id, None)
