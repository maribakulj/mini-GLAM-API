"""Lot L3-c: the job executor (spec V1 §10.2, decision I-4).

* §10.2 states, persisted; a partial failure is told from a success;
* pause and cancel are cooperative, between two pages; resume continues
  at the checkpoint;
* one write job at a time for the instance;
* a job cut off by a stop is ``failed (interrupted)`` at the next start,
  and resumable;
* the admin API reads and steers jobs behind the admin key.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.errors import AppError
from app.jobs.executor import MAX_ERRORS, Job, JobContext, JobExecutor, JobRepository
from app.storage.sqlite_store import SQLiteStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[SQLiteStore]:
    s = SQLiteStore(tmp_path / "state.sqlite3")
    s.initialize()
    yield s
    s.close()


class Pages:
    """A task writing ``pages`` pages; hooks run before a given page."""

    log: list[str]

    def __init__(self, job: Job, pages: int = 3, **hooks: Any) -> None:
        self.job = job
        self.pages = pages
        self.hooks = hooks
        self.log = []

    def run(self, ctx: JobContext) -> None:
        start = int(ctx.job.checkpoint or 0)
        for page in range(start, self.pages):
            hook = self.hooks.get(f"before_{page}")
            if hook:
                hook(ctx)
            ctx.check()
            self.log.append(f"page {page}")
            ctx.progress(checkpoint=str(page + 1), counters={"read": 10, "accepted": 10})

    def validate(self, ctx: JobContext) -> None:
        if self.hooks.get("invalid"):
            raise AppError("validation_failed", "generation is empty", status_code=422)

    def activate(self, ctx: JobContext) -> None:
        if self.hooks.get("activation_fails"):
            raise AppError("store_unavailable", "disk full", status_code=503)
        self.log.append("activated")

    def abandon(self, ctx: JobContext) -> None:
        self.log.append("abandoned")


def _executor(store: SQLiteStore, **hooks: Any) -> tuple[JobExecutor, list[Pages]]:
    executor = JobExecutor(JobRepository(store), start_thread=False)
    tasks: list[Pages] = []

    def factory(job: Job) -> Pages:
        task = Pages(job, **hooks)
        tasks.append(task)
        return task

    executor.register("sync", factory)
    return executor, tasks


def test_a_job_runs_to_activation(store: SQLiteStore) -> None:
    executor, tasks = _executor(store)
    job = executor.submit("sync", "oai-main", {"window": "full"}, policy_revision=3)
    assert job.state == "queued"
    assert executor.run_next() is True
    done = executor.repository.get(job.id)
    assert done.state == "activated"
    assert done.counters == {"read": 30, "accepted": 30}
    assert done.checkpoint == "3"
    assert not done.partial
    assert done.started_at and done.ended_at and done.policy_revision == 3
    assert tasks[-1].log[-1] == "activated"
    assert executor.run_next() is False


def test_rejected_records_make_a_partial_success(store: SQLiteStore) -> None:
    executor, _ = _executor(store, before_1=lambda ctx: ctx.progress(counters={"rejected": 2}))
    job = executor.submit("sync", "s")
    executor.run_next()
    done = executor.repository.get(job.id)
    assert done.state == "activated" and done.partial


def test_without_auto_activation_the_operator_activates(store: SQLiteStore) -> None:
    executor, _tasks = _executor(store)
    job = executor.submit("sync", "s", auto_activate=False)
    executor.run_next()
    assert executor.repository.get(job.id).state == "ready"
    assert executor.activate(job.id).state == "activated"
    with pytest.raises(AppError) as exc:
        executor.activate(job.id)
    assert exc.value.status_code == 409


def test_a_failed_activation_keeps_the_job_ready(store: SQLiteStore) -> None:
    executor, tasks = _executor(store, activation_fails=True)
    job = executor.submit("sync", "s")
    executor.run_next()
    kept = executor.repository.get(job.id)
    assert kept.state == "ready"
    assert kept.errors[-1]["code"] == "store_unavailable"
    assert "abandoned" not in tasks[-1].log


def test_pause_stops_between_pages_and_resume_continues(store: SQLiteStore) -> None:
    executor, tasks = _executor(store)
    job = executor.submit("sync", "s")
    tasks_hooks = {"before_1": lambda ctx: executor.pause(ctx.job.id)}
    executor._factories["sync"] = lambda j: tasks.append(Pages(j, **tasks_hooks)) or tasks[-1]
    executor.run_next()
    paused = executor.repository.get(job.id)
    assert paused.state == "paused" and paused.checkpoint == "1"
    assert tasks[-1].log == ["page 0"]
    executor._factories["sync"] = lambda j: tasks.append(Pages(j)) or tasks[-1]
    assert executor.resume(job.id).state == "queued"
    executor.run_next()
    assert tasks[-1].log == ["page 1", "page 2", "activated"]
    assert executor.repository.get(job.id).counters["read"] == 30


def test_cancel_stops_and_abandons(store: SQLiteStore) -> None:
    executor, tasks = _executor(store)
    job = executor.submit("sync", "s")
    executor._factories["sync"] = lambda j: (
        tasks.append(Pages(j, before_2=lambda ctx: executor.cancel(ctx.job.id))) or tasks[-1]
    )
    executor.run_next()
    assert executor.repository.get(job.id).state == "cancelled"
    assert tasks[-1].log == ["page 0", "page 1", "abandoned"]
    queued = executor.submit("sync", "s")
    assert executor.cancel(queued.id).state == "cancelled"
    with pytest.raises(AppError):
        executor.cancel(queued.id)


def test_a_failure_is_recorded_without_content_and_abandons(store: SQLiteStore) -> None:
    def boom(ctx: JobContext) -> None:
        raise ValueError("record 42 says: confidential donor letter")

    executor, tasks = _executor(store, before_1=boom)
    job = executor.submit("sync", "s")
    executor.run_next()
    failed = executor.repository.get(job.id)
    assert failed.state == "failed" and failed.error_code == "job_failed"
    assert "confidential" not in repr(failed.errors)
    assert tasks[-1].log[-1] == "abandoned"
    # Only an interrupted job resumes.
    with pytest.raises(AppError) as exc:
        executor.resume(job.id)
    assert exc.value.status_code == 409


def test_a_failed_validation_fails_the_job(store: SQLiteStore) -> None:
    executor, _ = _executor(store, invalid=True)
    job = executor.submit("sync", "s")
    executor.run_next()
    failed = executor.repository.get(job.id)
    assert failed.state == "failed" and failed.error_code == "validation_failed"


def test_errors_are_bounded(store: SQLiteStore) -> None:
    def many(ctx: JobContext) -> None:
        for i in range(MAX_ERRORS + 10):
            ctx.error("invalid_record", f"record {i}")

    executor, _ = _executor(store, before_0=many)
    job = executor.submit("sync", "s")
    executor.run_next()
    assert len(executor.repository.get(job.id).errors) == MAX_ERRORS


def test_a_job_cut_off_is_interrupted_at_the_next_start(store: SQLiteStore) -> None:
    executor, _ = _executor(store)
    job = executor.submit("sync", "s")
    executor.repository.transition(job.id, "running")
    executor.repository.update(job.id, checkpoint="2")
    # The process dies; a new one starts on the same state database.
    restarted, tasks = _executor(store)
    assert restarted.recovered == [job.id]
    cut = restarted.repository.get(job.id)
    assert cut.state == "failed" and cut.error_code == "interrupted"
    assert cut.as_dict()["resumable"] is True
    restarted.resume(job.id)
    restarted.run_next()
    assert tasks[-1].log == ["page 2", "activated"]
    assert restarted.repository.get(job.id).state == "activated"


def test_invalid_transitions_are_refused(store: SQLiteStore) -> None:
    executor, _ = _executor(store)
    job = executor.submit("sync", "s")
    with pytest.raises(AppError) as exc:
        executor.repository.transition(job.id, "activated")
    assert exc.value.status_code == 409
    with pytest.raises(AppError):
        executor.pause(job.id)  # only a running job pauses
    with pytest.raises(AppError):
        executor.submit("unknown", "s")


def test_one_write_job_at_a_time(store: SQLiteStore) -> None:
    executor = JobExecutor(JobRepository(store), start_thread=True)
    active = 0
    peak = 0
    order: list[str] = []
    lock = threading.Lock()

    class Slow(Pages):
        def run(self, ctx: JobContext) -> None:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            order.append(ctx.job.source_id)
            time.sleep(0.05)
            with lock:
                active -= 1

    executor.register("sync", lambda job: Slow(job))
    jobs = [executor.submit("sync", f"s{i}") for i in range(3)]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if all(executor.repository.get(j.id).state == "activated" for j in jobs):
            break
        time.sleep(0.02)
    executor.stop()
    assert peak == 1
    assert order == ["s0", "s1", "s2"]


def test_admin_api_reads_and_steers_jobs(client: TestClient, admin_headers: dict[str, str]) -> None:
    from app.dependencies import container

    executor = container.jobs
    executor._start_thread = False
    executor.register("sync", lambda job: Pages(job))
    job = executor.submit("sync", "s", auto_activate=False)
    assert client.get(f"/admin/v1/jobs/{job.id}").status_code == 401
    body = client.get(f"/admin/v1/jobs/{job.id}", headers=admin_headers).json()
    assert body["state"] == "queued" and body["resumable"] is False
    listed = client.get("/admin/v1/jobs", headers=admin_headers).json()["jobs"]
    assert job.id in {j["id"] for j in listed}
    assert client.get("/admin/v1/jobs/999999", headers=admin_headers).status_code == 404
    executor.run_next()
    activated = client.post(f"/admin/v1/jobs/{job.id}/activate", headers=admin_headers)
    assert activated.status_code == 200 and activated.json()["state"] == "activated"
    again = client.post(f"/admin/v1/jobs/{job.id}/cancel", headers=admin_headers)
    assert again.status_code == 409
