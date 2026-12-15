"""Lot L6-c acceptance: a backup restored on a clean installation (I-10, I-33).

Real processes all along: installation A is populated and served by
``silene run``, backed up hot by ``silene backup create`` while keys are
being written; a blank installation B restores it with ``silene backup
restore``, then ``silene run`` serves it:

* the API keys still open the API (their hashes came with the state);
* the public identifiers and the OAI identity are A's;
* the publication is suspended (``restored_from_backup: <archive>``)
  before the first request, and its resume follows the visibility clock:
  a fresh mirror resumes, a stale one is refused (``visibility_stale``);
* a restore prepared from the console of B is applied by "restart now"
  under a supervisor: the process exits 75, the next start switches it in.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from tests._uvicorn import free_port

REPO = Path(__file__).resolve().parents[2]
ADMIN_KEY = "clean-install-admin-key-0123456789"
REPOSITORY_IDENTIFIER = "archives.example.org"

# Installation A, before it is served: a mirror publication, one
# synchronised generation whose visibility was checked at argv[2].
_SETUP = r"""
import sys
from pathlib import Path

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.connectors.contracts import ChangeBatch, Generation
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.store.writer import MirrorWriter
from app.sync.projection import canonical, fingerprint, projection_spec
from app.sync.task import index_spec
from app.update.backup import Layout

home, checked_at = Path(sys.argv[1]), sys.argv[2]
config = AppConfig.model_validate({
    "backend": {"type": "mirror"},
    "publication": {
        "status": "partners",
        "scope": {"visibility": {
            "strategy": "verified_public_surface",
            "evidence": "clean-install test records, public by construction",
        }},
    },
    "oai": {
        "enabled": True,
        "repository_name": "Archives de test",
        "repository_identifier": "archives.example.org",
        "admin_email": "oai@example.org",
    },
})
ConfigManager(home).save(config, note=RevisionNote(reason="setup", origin="init"))
layout = Layout.of(home)
state = SQLiteStore(layout.state_db)
state.initialize()
source = f"source-{state.add_import_source(label='file', kind='csv_file').id}"
state.close()
mirror = MirrorStore(layout.mirror_db)
number = mirror.begin_generation(
    source,
    policy_revision=1,
    fingerprint=fingerprint(config),
    projection=canonical(projection_spec(config)),
    visibility_checked_at=checked_at,
)
generation = Generation(source, number)
mirror.sync_serving(True)
writer = MirrorWriter(mirror, index_spec(config))
docs = [
    {"source_record_id": "1", "collections": ["main"],
     "record": {"id": "ark:/12148/btv1b8490076p", "type": "map", "title": "Carte de Cassini"}},
    {"source_record_id": "2", "collections": ["main"],
     "record": {"id": "FRAD075_3Fi_12", "type": "photograph", "title": "Carte du Pont Neuf"}},
]
writer.apply(generation, ChangeBatch(upserts=tuple(docs)))
writer.activate(generation)
mirror.close()
print("ready")
"""


def _env(home: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env.update(
        SILENE_HOME=str(home),
        SILENE_ENV="development",
        SILENE_BOOTSTRAP_ADMIN_KEY=ADMIN_KEY,
        NO_PROXY="127.0.0.1,localhost",
        no_proxy="127.0.0.1,localhost",
        **extra,
    )
    return env


def _silene(home: Path, *args: str, **extra: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
        cwd=REPO,
        env=_env(home, **extra),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


@contextmanager
def _serving(home: Path, **extra: str) -> Iterator[tuple[httpx.Client, subprocess.Popen[bytes]]]:
    """``silene run`` on ``home``; the client and the process (stopped at the end)."""
    port = free_port()
    log = (home / f"run-{port}.log").open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "app", "run", "--host", "127.0.0.1", "--port", str(port)],
        cwd=REPO,
        env=_env(home, **extra),
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    client = httpx.Client(
        base_url=f"http://127.0.0.1:{port}", headers={"x-api-key": ADMIN_KEY}, timeout=10
    )
    try:
        deadline = time.monotonic() + 60
        while True:
            assert process.poll() is None, (home / f"run-{port}.log").read_text()
            try:
                if client.get("/v1/livez").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline, "silene run did not answer"
            time.sleep(0.2)
        yield client, process
    finally:
        client.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:  # pragma: no cover - defensive
                process.kill()
                process.wait()
        log.close()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _search(client: httpx.Client, key: str) -> httpx.Response:
    return client.get("/v1/search", params={"q": "carte"}, headers={"x-api-key": key})


def _installation_a(tmp_path: Path, checked_at: str) -> tuple[Path, str, Path]:
    """A served, a partner key made, backed up hot; (home, partner key, archive)."""
    home = tmp_path / "a"
    home.mkdir()
    setup = subprocess.run(
        [sys.executable, "-c", _SETUP, str(home), checked_at],
        cwd=REPO,
        env=_env(home),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert setup.returncode == 0 and "ready" in setup.stdout, setup.stderr
    with _serving(home) as (client, _process):
        made = client.post("/admin/v1/keys", json={"key_id": "partner"})
        assert made.status_code in {200, 201}, made.text
        partner = made.json()["key"]
        found = _search(client, partner)
        assert found.status_code == 200, found.text
        assert {r["id"] for r in found.json()["results"]} == {
            "ark:/12148/btv1b8490076p",
            "FRAD075_3Fi_12",
        }
        # A hot backup while keys are being written (I-10: the SQLite
        # backup API, never a file copy of a database in use).
        stop = threading.Event()
        written: list[int] = []

        def write_keys() -> None:
            with httpx.Client(base_url=client.base_url, headers=client.headers) as writer:
                while not stop.is_set():
                    answer = writer.post("/admin/v1/keys", json={"key_id": f"k{len(written)}"})
                    written.append(answer.status_code)

        thread = threading.Thread(target=write_keys)
        thread.start()
        try:
            created = _silene(home, "backup", "create", "--label", "a", "--json")
        finally:
            stop.set()
            thread.join(timeout=30)
        assert created.returncode == 0, created.stdout + created.stderr
        assert written and set(written) <= {200, 201}
    archive = home / "backups" / json.loads(created.stdout)["name"]
    with zipfile.ZipFile(archive) as z:
        extracted = tmp_path / "check.sqlite3"
        extracted.write_bytes(z.read("state.sqlite3"))
    conn = sqlite3.connect(extracted)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    return home, partner, archive


def _restored_b(tmp_path: Path, archive: Path) -> Path:
    home = tmp_path / "b"
    restored = _silene(home, "backup", "restore", str(archive), "--json")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    outcome = json.loads(restored.stdout)
    assert outcome["status"] == "restored" and outcome["publication"] == "suspended"
    # A blank installation: nothing to back up before.
    assert not list(home.glob("backups/auto-pre-restore-*"))
    return home


def _check_suspended(client: httpx.Client, partner: str, archive: Path) -> None:
    publication = client.get("/admin/v1/publication").json()
    assert publication["status"] == "suspended"
    assert publication["resume_status"] == "partners"
    assert publication["suspension_reason"] == f"restored_from_backup: {archive.name}"
    assert _search(client, partner).status_code == 503
    config = client.get("/admin/v1/config").json()
    assert config["oai"]["repository_identifier"] == REPOSITORY_IDENTIFIER
    assert config["oai"]["repository_name"] == "Archives de test"
    status = client.get("/admin/v1/status").json()
    assert status["credentials"]["missing"] == []


def test_a_restore_on_a_clean_installation_keeps_keys_ids_and_oai_identity(
    tmp_path: Path,
) -> None:
    _home_a, partner, archive = _installation_a(tmp_path, _now())
    home_b = _restored_b(tmp_path, archive)
    with _serving(home_b, SILENE_SUPERVISOR="container") as (client, process):
        _check_suspended(client, partner, archive)
        resumed = client.post("/admin/v1/publication/resume")
        assert resumed.status_code == 200, resumed.text
        found = _search(client, partner)
        assert found.status_code == 200, found.text
        assert {r["id"] for r in found.json()["results"]} == {
            "ark:/12148/btv1b8490076p",
            "FRAD075_3Fi_12",
        }
        assert _search(client, "not-a-key").status_code == 401
        record = client.get(
            "/v1/records/ark:%2F12148%2Fbtv1b8490076p", headers={"x-api-key": partner}
        )
        assert record.status_code == 200 and record.json()["id"] == "ark:/12148/btv1b8490076p"

        # A restore prepared from B's console, applied by "restart now".
        (home_b / "backups").mkdir(mode=0o700, exist_ok=True)
        shutil.copy(archive, home_b / "backups" / archive.name)
        prepared = client.post("/admin/v1/restore", json={"backup": archive.name})
        assert prepared.status_code == 202, prepared.text
        assert prepared.json()["restart"]["available"] is True
        assert prepared.json()["pending"]["pre_restore_backup"].startswith("auto-pre-restore-")
        assert client.post("/admin/v1/restart").status_code == 202
        assert process.wait(timeout=60) == 75
    with _serving(home_b) as (client, _process):
        state = client.get("/admin/v1/restore").json()
        assert state["pending"] is None and state["last"]["archive"] == archive.name
        # Resumed before; the restore suspended it again, past that revision.
        publication = client.get("/admin/v1/publication").json()
        assert publication["status"] == "suspended"
        assert state["restart"]["available"] is False  # no supervisor declared now


def test_a_stale_mirror_is_not_resumed_after_a_restore(tmp_path: Path) -> None:
    """Restored long after its last synchronisation: its visibility is too old to serve."""
    _home_a, partner, archive = _installation_a(tmp_path, _now())
    home_b = _restored_b(tmp_path, archive)
    conn = sqlite3.connect(home_b / "data" / "mirror.sqlite3")
    try:
        conn.execute("UPDATE generations SET visibility_checked_at = '2000-01-01T00:00:00.000Z'")
        conn.commit()
    finally:
        conn.close()
    with _serving(home_b) as (client, _process):
        _check_suspended(client, partner, archive)
        refused = client.post("/admin/v1/publication/resume")
        assert refused.status_code == 409, refused.text
        assert refused.json()["error"]["code"] == "visibility_stale"
        assert client.get("/admin/v1/publication").json()["status"] == "suspended"


def test_the_desktop_app_restarts_in_its_own_process_to_apply_a_restore(
    tmp_path: Path,
) -> None:
    """The launcher closes every handle, switches the restore in, serves again (I-33)."""
    home = tmp_path / "desktop"
    port = free_port()
    env = _env(home)
    env = {k: v for k, v in env.items() if not k.startswith("PYTHON")}
    env.update(
        SILENE_DESKTOP_HEADLESS="1",
        PYTHONPATH=os.pathsep.join([str(REPO), str(REPO / "packaging" / "desktop")]),
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "silene", "--port", str(port)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    client = httpx.Client(
        base_url=f"http://127.0.0.1:{port}", headers={"x-api-key": ADMIN_KEY}, timeout=10
    )

    def wait(check: Any) -> Any:
        deadline = time.monotonic() + 60
        while True:
            assert process.poll() is None, "the desktop app stopped"
            try:
                answer = check()
                if answer:
                    return answer
            except httpx.HTTPError:
                pass
            assert time.monotonic() < deadline
            time.sleep(0.2)

    try:
        wait(lambda: client.get("/v1/livez").status_code == 200)
        before = client.post("/admin/v1/keys", json={"key_id": "before"})
        assert before.status_code in {200, 201}, before.text
        job = client.post("/admin/v1/backups", json={"label": "desk"}).json()["job_id"]
        done = wait(
            lambda: (
                (j := client.get(f"/admin/v1/jobs/{job}").json())["state"]
                in {"activated", "failed", "cancelled"}
                and j
            )
        )
        assert done["state"] == "activated", done
        name = done["checkpoint"]
        assert client.post("/admin/v1/keys", json={"key_id": "after"}).status_code in {200, 201}
        prepared = client.post("/admin/v1/restore", json={"backup": name})
        assert prepared.status_code == 202, prepared.text
        assert prepared.json()["restart"] == {
            "available": True,
            "supervisor": "desktop",
            "requested": False,
        }
        assert client.post("/admin/v1/restart").status_code == 202
        state = wait(
            lambda: (
                (s := client.get("/admin/v1/restore").json())["last"]
                and s["last"]["archive"] == name
                and s
            )
        )
        assert state["pending"] is None
        assert client.get("/admin/v1/keys/before").status_code == 200
        assert client.get("/admin/v1/keys/after").status_code == 404
        assert process.poll() is None  # the same process
    finally:
        client.close()
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            process.kill()
            process.wait()
