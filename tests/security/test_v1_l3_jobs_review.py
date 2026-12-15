"""Lot L3 review: the job executor's lifetime, busy sources, stops and uploads.

* one executor per process: a configuration reload never rebuilds it, so a
  running job is neither marked interrupted nor run twice; recovery of jobs
  left running by a dead process happens once, at start;
* a source with an unfinished job, or a resumable new-generation job, takes
  no other write job (``409 source_busy``), from the API, the UI, an upload
  or the scheduler; deleting a source and the scheduler queueing a job for
  it do not interleave;
* stopping the executor pauses the running job; activating a ready job
  does not wait forever behind a running one;
* an uploaded file never outlives its job: removed at a terminal state, on
  a failed submit, and when the job is found interrupted at start.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import Job, JobContext, JobExecutor, JobRepository
from app.runtime_paths import staging_dir
from app.storage.sqlite_store import SQLiteStore

OAI_URL = "https://oai.example.org/oai"


def _wait(predicate: Callable[[], bool], timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class Blocking:
    """A task that turns pages until released, checking between two of them."""

    def __init__(self, job: Job, release: threading.Event, runs: list[int]) -> None:
        self.job = job
        self.release = release
        self.runs = runs

    def run(self, ctx: JobContext) -> None:
        self.runs.append(ctx.job.id)
        page = int(ctx.job.checkpoint or 0)
        deadline = time.monotonic() + 15
        while not self.release.is_set() and time.monotonic() < deadline:
            ctx.check()
            page += 1
            ctx.progress(checkpoint=str(page))
            time.sleep(0.01)

    def validate(self, ctx: JobContext) -> None:
        return None

    def activate(self, ctx: JobContext) -> None:
        return None

    def abandon(self, ctx: JobContext) -> None:
        return None


@pytest.fixture
def fresh_jobs() -> Iterator[None]:
    """The container builds its executor afresh, and it is stopped after."""
    previous = container._jobs
    container._jobs = None
    yield
    current = container._jobs
    if current is not None:
        current.stop(timeout=2.0)
    container._jobs = previous


@pytest.fixture
def enabled_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[JobExecutor]:
    """The store on, with an executor driven by the test (no worker thread)."""
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    container.config.backend.type = "mirror"
    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    executor.register("mirror_sync", container._sync_task)
    previous = container._jobs
    container._jobs = executor
    yield executor
    container._jobs = previous
    if container._mirror is not None:
        container._mirror.close()


def _uploads() -> list[Path]:
    from app.runtime_paths import get_home_dir

    return sorted((get_home_dir() / "tmp").glob("upload-*"))


# ---------------------------------------------------------------------------
# 1. One executor per process
# ---------------------------------------------------------------------------


def test_a_reload_keeps_the_executor_and_its_running_job(
    fresh_jobs: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.dependencies as dependencies

    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: container.adapter)
    recoveries: list[int] = []
    original = JobRepository.interrupted_at_start

    def counted(self: JobRepository) -> list[int]:
        recoveries.append(1)
        return original(self)

    monkeypatch.setattr(JobRepository, "interrupted_at_start", counted)

    executor = container.jobs
    release = threading.Event()
    runs: list[int] = []
    executor.register("block", lambda job: Blocking(job, release, runs))
    job = executor.submit("block", "source-1")
    try:
        assert _wait(lambda: executor.repository.get(job.id).state == "running")
        before = container.store
        container.reload(container.config_manager.config.model_copy(deep=True))
        assert container.store is not before  # the reload built a new state store
        assert container.jobs is executor
        current = container.jobs.repository.get(job.id)
        assert current.state == "running"
        assert current.error_code is None
    finally:
        release.set()
    assert _wait(lambda: container.jobs.repository.get(job.id).state == "activated")
    assert runs == [job.id]
    assert recoveries == [1]


# ---------------------------------------------------------------------------
# 2. A busy source takes no other write job
# ---------------------------------------------------------------------------


def test_running_a_busy_source_is_refused(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    first = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert first.status_code == 202
    again = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "source_busy"
    assert len(container.jobs.repository.for_source(f"source-{src.id}")) == 1


def test_an_upload_to_a_busy_source_is_refused_without_a_file(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="f", kind="csv_file")
    upload = f"/admin/v1/imports/upload?source_id={src.id}&mode=replace"
    before = set(_uploads())
    assert client.post(upload, headers=admin_headers, content=b"id\n1\n").status_code == 202
    kept = _uploads()
    assert len(set(kept) - before) == 1
    again = client.post(upload, headers=admin_headers, content=b"id\n2\n")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "source_busy"
    assert _uploads() == kept
    (job,) = container.jobs.repository.for_source(f"source-{src.id}")
    # A cancelled job keeps no copy of its file.
    assert enabled_store.cancel(job.id).state == "cancelled"
    assert set(_uploads()) == before


def _interrupted(executor: JobExecutor, source_id: str, mode: str) -> Job:
    """A job of ``mode`` cut off mid-way by a dead process, then recovered."""
    repo = executor.repository
    job = repo.create(
        "mirror_sync", source_id, {"mode": mode}, policy_revision=None, auto_activate=True
    )
    repo.transition(job.id, "running")
    repo.update(job.id, checkpoint='{"token": "p2"}')
    assert repo.interrupted_at_start() == [job.id]
    return repo.get(job.id)


def test_a_resumable_full_keeps_its_source_busy_until_cancelled(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    job = _interrupted(enabled_store, f"source-{src.id}", "full")
    assert job.as_dict()["resumable"] is True
    refused = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "source_busy"
    deleted = client.delete(f"/admin/v1/imports/{src.id}", headers=admin_headers)
    assert deleted.status_code == 409
    # The operator gives up the interrupted job: the source is free again.
    cancelled = client.post(f"/admin/v1/jobs/{job.id}/cancel", headers=admin_headers)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["state"] == "cancelled"
    assert client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers).status_code == 202


def test_a_resumable_replace_refuses_an_upload(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="f", kind="csv_file")
    _interrupted(enabled_store, f"source-{src.id}", "replace")
    before = _uploads()
    resp = client.post(
        f"/admin/v1/imports/upload?source_id={src.id}&mode=upsert",
        headers=admin_headers,
        content=b"id\n1\n",
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "source_busy"
    assert _uploads() == before


def test_an_interrupted_incremental_does_not_hold_its_source(
    client: TestClient, admin_headers: dict[str, str], enabled_store: JobExecutor
) -> None:
    src = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    _interrupted(enabled_store, f"source-{src.id}", "incremental")
    resp = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert resp.status_code == 202


def test_the_scheduler_queues_nothing_for_a_busy_source(enabled_store: JobExecutor) -> None:
    from app.admin_api.imports import submit_source
    from app.main import build_scheduler

    due = container.store.add_import_source(
        label="due",
        kind="oaipmh",
        url=OAI_URL,
        schedule="daily",
        next_run_at="2000-01-01T00:00:00+00:00",
    )
    submit_source(due)
    build_scheduler().run_pending()
    assert len(container.jobs.repository.for_source(f"source-{due.id}")) == 1


def test_the_admin_ui_refuses_to_delete_a_busy_source(
    client: TestClient, admin_ui_session: str, enabled_store: JobExecutor
) -> None:
    from app.admin_api.imports import submit_source

    src = container.store.add_import_source(label="o", kind="oaipmh", url=OAI_URL)
    submit_source(src)
    resp = client.post(f"/admin/ui/imports/{src.id}/delete", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 409
    assert container.store.get_import_source(src.id) is not None


def test_deleting_a_source_and_the_scheduler_do_not_interleave(
    client: TestClient,
    admin_headers: dict[str, str],
    enabled_store: JobExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.main import build_scheduler

    src = container.store.add_import_source(
        label="due",
        kind="oaipmh",
        url=OAI_URL,
        schedule="daily",
        next_run_at="2000-01-01T00:00:00+00:00",
    )
    store = container.mirror_store
    retire = store.retire_source
    tick = threading.Thread(target=build_scheduler().run_pending)

    def between_check_and_delete(source_id: str) -> list[int]:
        # The scheduler ticks while the source is being deleted.
        tick.start()
        tick.join(timeout=0.5)
        return retire(source_id)

    monkeypatch.setattr(store, "retire_source", between_check_and_delete)
    resp = client.delete(f"/admin/v1/imports/{src.id}", headers=admin_headers)
    assert resp.status_code == 204
    tick.join(timeout=10)
    assert not tick.is_alive()
    assert container.store.get_import_source(src.id) is None
    assert container.jobs.repository.for_source(f"source-{src.id}") == []


# ---------------------------------------------------------------------------
# 3a. Stop pauses; activate does not wait forever
# ---------------------------------------------------------------------------


@pytest.fixture
def state(tmp_path: Path) -> Iterator[SQLiteStore]:
    s = SQLiteStore(tmp_path / "jobs.sqlite3")
    s.initialize()
    yield s
    s.close()


def test_stopping_the_executor_pauses_the_running_job(state: SQLiteStore) -> None:
    executor = JobExecutor(JobRepository(state))
    release = threading.Event()
    runs: list[int] = []
    executor.register("block", lambda job: Blocking(job, release, runs))
    job = executor.submit("block", "s")
    try:
        assert _wait(lambda: executor.repository.get(job.id).state == "running")
        executor.stop(timeout=5.0)
        stopped = executor.repository.get(job.id)
        assert stopped.state == "paused"
        assert stopped.checkpoint is not None
    finally:
        release.set()
        executor.stop(timeout=5.0)


def test_activating_while_a_job_runs_does_not_wait_forever(state: SQLiteStore) -> None:
    executor = JobExecutor(JobRepository(state), start_thread=False)
    executor.activate_wait = 0.2
    release = threading.Event()
    runs: list[int] = []
    executor.register("block", lambda job: Blocking(job, release, runs))
    ready = executor.submit("block", "a", auto_activate=False)
    release.set()
    assert executor.run_next()
    assert executor.repository.get(ready.id).state == "ready"
    release.clear()
    executor.submit("block", "b")
    worker = threading.Thread(target=executor.run_next)
    worker.start()
    outcome: list[object] = []

    def activate() -> None:
        try:
            outcome.append(executor.activate(ready.id))
        except AppError as exc:
            outcome.append(exc)

    caller = threading.Thread(target=activate)
    try:
        assert _wait(lambda: len(runs) == 2)
        caller.start()
        caller.join(timeout=3.0)
        assert not caller.is_alive()
    finally:
        release.set()
        worker.join(timeout=10)
        caller.join(timeout=10)
    (result,) = outcome
    assert isinstance(result, AppError)
    assert result.status_code == 409 and result.code == "executor_busy"
    assert executor.repository.get(ready.id).state == "ready"
    assert executor.activate(ready.id).state == "activated"


# ---------------------------------------------------------------------------
# 3b. An uploaded file never outlives its job
# ---------------------------------------------------------------------------


def _upload_file(tmp_path: Path) -> Path:
    # Staged where the upload route puts it: a job reads or deletes a file
    # only under SILENE_HOME/tmp (L6 review, finding 8).
    staging = staging_dir()
    staging.mkdir(parents=True, exist_ok=True)
    path = staging / "upload-test"
    path.write_bytes(b"id\n1\n")
    return path


def test_an_interrupted_upload_discards_its_file_at_start(
    state: SQLiteStore, tmp_path: Path
) -> None:
    path = _upload_file(tmp_path)
    repo = JobRepository(state)
    job = repo.create(
        "mirror_sync",
        "source-1",
        {"mode": "replace", "file_path": str(path), "uploaded": True},
        policy_revision=None,
        auto_activate=True,
    )
    repo.transition(job.id, "running")
    # The process dies; the next one starts on the same state database.
    restarted = JobExecutor(JobRepository(state), start_thread=False)
    assert restarted.recovered == [job.id]
    assert not path.exists()
    cut = restarted.repository.get(job.id)
    assert cut.state == "failed"
    # The file is gone: the job cannot resume, the operator uploads again.
    assert cut.as_dict()["resumable"] is False
    with pytest.raises(AppError):
        restarted.resume(job.id)


def test_a_job_failing_before_its_task_exists_discards_its_upload(
    state: SQLiteStore, tmp_path: Path
) -> None:
    path = _upload_file(tmp_path)
    executor = JobExecutor(JobRepository(state), start_thread=False)

    def broken(job: Job) -> Any:
        raise RuntimeError("cannot open the store")

    executor.register("mirror_sync", broken)
    job = executor.submit(
        "mirror_sync", "source-1", {"mode": "replace", "file_path": str(path), "uploaded": True}
    )
    executor.run_next()
    assert executor.repository.get(job.id).state == "failed"
    assert not path.exists()


def test_a_failed_submit_removes_the_uploaded_file(
    client: TestClient,
    admin_headers: dict[str, str],
    enabled_store: JobExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_a: Any, **_k: Any) -> Job:
        raise AppError("store_unavailable", "disk full", status_code=503)

    monkeypatch.setattr(enabled_store, "submit", refuse)
    src = container.store.add_import_source(label="f", kind="csv_file")
    before = _uploads()
    resp = client.post(
        f"/admin/v1/imports/upload?source_id={src.id}&mode=replace",
        headers=admin_headers,
        content=b"id\n1\n",
    )
    assert resp.status_code == 503
    assert _uploads() == before
