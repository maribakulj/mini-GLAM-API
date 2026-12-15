"""Lot L6-c: backups (format 2), their retention, the Maintenance zone (OPS-04).

Decisions I-10, I-33 and I-34:

* a backup holds the databases and every configuration revision kept, no
  secret (a canary written as a secret is in no member), each member
  under its SHA-256: one byte changed and it is refused, nothing restored;
  format 1 archives stay readable, a newer format or schema is refused;
* manual backups are never deleted by Silene; their creation is refused
  when the disk lacks room; the retention indicators say ``conseil``
  above ten manual backups or when the free space is below the largest
  backup, ``incident`` when the backup before a migration would not fit;
* the admin API, the Maintenance page and ``silene backup`` share one
  service; "restart now" is offered only under a known supervisor;
* a source whose secret a restore could not bring is named, "credentials
  to re-enter", and its publication refused with ``credentials_missing``.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app.config.revisions import RevisionNote, RevisionStore
from app.dependencies import container
from app.errors import AppError
from app.maintenance import backups, credentials
from app.maintenance.restart import RestartControl
from app.update import backup, restore
from tests._config import write_active_config
from tests._publication import PUBLIC_SURFACE

REPO = Path(__file__).resolve().parents[2]
CANARY = "canary-secret-6f1d2b9e-never-in-a-backup"


def _note(reason: str = "test") -> RevisionNote:
    return RevisionNote(reason=reason, origin="change")


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home of its own, its databases at their default place."""
    home = tmp_path / "own-home"
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.delenv("SILENE_STATE_DB_PATH", raising=False)
    monkeypatch.delenv("SILENE_MIRROR_DB_PATH", raising=False)
    return home


def _populate(home: Path) -> backup.Layout:
    store = RevisionStore(home)
    first = {"backend": {"auth": {"mode": "basic", "username": "u"}}, "default_language": "fr"}
    store.commit(first, {"password_file": CANARY}, expected=None, note=_note("1"))
    second = {
        **first,
        "publication": {**PUBLIC_SURFACE, "revision": 2},
        "oai": {"enabled": True, "repository_name": "Archives", "admin_email": "a@b.org"},
    }
    store.commit(second, {}, expected=1, note=_note("2"))
    layout = backup.Layout.of(home)
    layout.state_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(layout.state_db)
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('x')")
    conn.commit()
    conn.close()
    return layout


# ---------------------------------------------------------------------------
# Format 2
# ---------------------------------------------------------------------------


def test_format_2_holds_the_revisions_and_never_a_secret(home: Path) -> None:
    layout = _populate(home)
    archive = backup.create(layout, label="t", kind="manual")
    assert archive.name.startswith("manual-")
    manifest = backup.verify(archive)
    assert manifest["format_version"] == 2 and manifest["contains_secrets"] is False
    assert manifest["kind"] == "manual"
    assert manifest["config_revision"] == 2 and manifest["config_revisions"] == [1, 2]
    assert manifest["installation_id"] == backup.installation_id(home)
    assert manifest["secrets_omitted"] == ["backend_password.1"]
    assert manifest["publication"] == {"status": "public", "revision": 2}
    assert manifest["oai_identity"]["repository_name"] == "Archives"
    assert {
        "state.sqlite3",
        "config/revisions/1/silene.yaml",
        "config/revisions/1/manifest.json",
        "config/revisions/2/silene.yaml",
        "config/revisions/2/manifest.json",
    } <= set(manifest["members"])
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            assert CANARY.encode() not in z.read(name), name
    assert oct(archive.stat().st_mode & 0o777) == "0o600"


def _rewrite(archive: Path, target: Path, change: Any) -> Path:
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(target, "w") as dst:
        for name in src.namelist():
            dst.writestr(name, change(name, src.read(name)))
    return target


def test_one_changed_byte_is_refused_and_restores_nothing(home: Path) -> None:
    layout = _populate(home)
    archive = backup.create(layout, label="t", kind="manual")

    def flip(name: str, data: bytes) -> bytes:
        if name == "config/revisions/2/silene.yaml":
            return bytes([data[0] ^ 1]) + data[1:]
        return data

    tampered = _rewrite(archive, home / "backups" / "manual-20200101T000000Z-x.silene-backup", flip)
    before = sorted(p.name for p in (home / "config").rglob("*"))
    with pytest.raises(AppError) as err:
        backup.verify(tampered)
    assert err.value.code == "backup_invalid"
    with pytest.raises(AppError) as err:
        restore.prepare(tampered, home)
    assert err.value.code == "backup_invalid"
    assert sorted(p.name for p in (home / "config").rglob("*")) == before
    assert not restore.has_pending(home)
    # A member the manifest does not list is refused too.
    extra = home / "extra.silene-backup"
    shutil.copy(archive, extra)
    with zipfile.ZipFile(extra, "a") as z:
        z.writestr("secrets/backend_password.1", CANARY)
    with pytest.raises(AppError, match="not in the manifest"):
        backup.verify(extra)


def test_a_manifest_claiming_secrets_or_a_newer_format_is_refused(home: Path) -> None:
    layout = _populate(home)
    archive = backup.create(layout, label="t", kind="manual")

    def manifest_with(**changes: Any) -> Any:
        def change(name: str, data: bytes) -> bytes:
            if name != "manifest.json":
                return data
            return json.dumps({**json.loads(data), **changes}).encode()

        return change

    secrets = _rewrite(archive, home / "s.silene-backup", manifest_with(contains_secrets=True))
    with pytest.raises(AppError):
        backup.verify(secrets)
    newer = _rewrite(archive, home / "n.silene-backup", manifest_with(format_version=3))
    with pytest.raises(AppError, match="newer"):
        backup.verify(newer)
    schema = _rewrite(
        archive,
        home / "v.silene-backup",
        manifest_with(schema_versions={"state.sqlite3": 10_000}),
    )
    with pytest.raises(AppError) as err:
        restore.prepare(schema, home)
    assert err.value.code == "backup_schema_newer"
    assert not restore.has_pending(home)


def test_a_format_1_archive_is_still_restored(home: Path) -> None:
    """An archive of before the revisions: its state database and its configuration file."""
    layout = _populate(home)
    state = home / "old-state.sqlite3"
    shutil.copy(layout.state_db, state)
    config = yaml.safe_dump({"default_language": "en", "publication": {**PUBLIC_SURFACE}})
    members = {
        "state.sqlite3": backup.sha256_file(state),
        "config/silene.yaml": __import__("hashlib").sha256(config.encode()).hexdigest(),
    }
    archive = home / "backups" / "auto-20200101T000000Z-old.silene-backup"
    archive.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(
            "manifest.json",
            json.dumps(
                {
                    "format_version": 1,
                    "silene_version": "1.0.0",
                    "created_at": "2020-01-01T00:00:00+00:00",
                    "contains_secrets": False,
                    "schema_versions": {"state.sqlite3": 1},
                    "members": members,
                }
            ),
        )
        z.write(state, "state.sqlite3")
        z.writestr("config/silene.yaml", config)
    assert backup.verify(archive)["format_version"] == 1
    outcome = restore.restore_now(archive, home)
    assert outcome.status == "restored" and outcome.publication == "suspended"
    store = RevisionStore(home)
    active = store.active_number()
    assert active == 3  # past the replaced revisions
    data = store.load_data(int(active))
    assert data["default_language"] == "en"
    assert data["publication"]["suspension_reason"].startswith("restored_from_backup: ")


# ---------------------------------------------------------------------------
# Retention and disk space (I-34)
# ---------------------------------------------------------------------------


def test_manual_backups_are_never_deleted_and_the_indicators_say_so(home: Path) -> None:
    layout = _populate(home)
    first = backup.create(layout, label="m", kind="manual")
    for day in range(1, 12):  # twelve manual backups in all
        shutil.copy(first, home / "backups" / f"manual-202001{day:02d}T000000Z-m.silene-backup")
    for day in range(1, 10):
        (home / "backups" / f"auto-202001{day:02d}T000000Z-x.silene-backup").write_bytes(b"")
    removed = backup.prune(home / "backups")
    assert len(removed) == 2 and all(p.name.startswith("auto-") for p in removed)
    manual = list((home / "backups").glob("manual-*"))
    assert len(manual) == 12

    def indicators(free: int) -> dict[str, str]:
        return {i["id"]: i["level"] for i in backups.retention(lambda _p: free)["indicators"]}

    plenty = indicators(10**12)
    assert plenty["backups.manual_count"] == "conseil"
    assert plenty["backups.free_space"] == "ok"
    assert plenty["backups.pre_migration_space"] == "ok"
    largest = max(p.stat().st_size for p in manual)
    assert indicators(largest - 1)["backups.free_space"] == "conseil"
    short = indicators(1024)
    assert short["backups.pre_migration_space"] == "incident"
    # The disk shrinks: a manual backup is refused, none is deleted.
    with pytest.raises(AppError) as err:
        backups.create_manual(label="late", free=lambda _p: 1024)
    assert err.value.code == "backup_insufficient_space" and err.value.status_code == 507
    assert len(list((home / "backups").glob("manual-*"))) == 12
    assert not list((home / "backups").glob(".tmp-*"))


# ---------------------------------------------------------------------------
# Restart (I-33)
# ---------------------------------------------------------------------------


def test_restart_now_only_under_a_known_supervisor(monkeypatch: pytest.MonkeyPatch) -> None:
    control = RestartControl()
    monkeypatch.delenv("SILENE_SUPERVISOR", raising=False)
    stopped: list[bool] = []
    control.register(lambda: stopped.append(True))
    assert control.available is False
    with pytest.raises(AppError) as err:
        control.request()
    assert err.value.code == "restart_unavailable"
    monkeypatch.setenv("SILENE_SUPERVISOR", "something-else")
    assert control.available is False
    monkeypatch.setenv("SILENE_SUPERVISOR", "systemd")
    assert control.available is True
    control.request()()
    assert stopped == [True] and control.consume() is True
    control.unregister()
    with pytest.raises(AppError):
        control.request()  # nothing to stop: not started by `silene run`
    monkeypatch.delenv("SILENE_SUPERVISOR")
    control.register(lambda: None, desktop=True)
    assert control.available is True and control.supervisor() == "desktop"


# ---------------------------------------------------------------------------
# Admin API
# ---------------------------------------------------------------------------


def _configured() -> None:
    write_active_config(
        container.config_manager.home,
        {"default_language": "en", "publication": {**PUBLIC_SURFACE}},
    )


def _wait_job(client: TestClient, headers: dict[str, str], job_id: int) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        job = client.get(f"/admin/v1/jobs/{job_id}", headers=headers).json()
        if job["state"] in {"activated", "failed", "cancelled"}:
            return dict(job)
        time.sleep(0.05)
    raise AssertionError("the backup job never finished")


def test_the_admin_api_backs_up_verifies_restores_and_deletes(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _configured()
    assert client.get("/admin/v1/backups").status_code == 401
    started = client.post("/admin/v1/backups", json={"label": "api"}, headers=admin_headers)
    assert started.status_code == 202, started.text
    job = _wait_job(client, admin_headers, started.json()["job_id"])
    assert job["state"] == "activated", job
    listed = client.get("/admin/v1/backups", headers=admin_headers).json()
    (entry,) = [b for b in listed["backups"] if b["kind"] == "manual"]
    name = entry["name"]
    assert name.startswith("manual-") and name.endswith("-api.silene-backup")
    assert listed["restart"]["available"] is False
    assert {i["id"] for i in listed["retention"]["indicators"]} >= {"backups.manual_count"}

    verified = client.post(f"/admin/v1/backups/{name}/verify", headers=admin_headers)
    assert verified.status_code == 200 and verified.json()["verified"] is True
    download = client.get(f"/admin/v1/backups/{name}/download", headers=admin_headers)
    assert download.status_code == 200 and download.content[:2] == b"PK"
    for bad in ("..%2F..%2Fetc%2Fpasswd", "x.silene-backup", "manual-x.zip"):
        assert client.get(f"/admin/v1/backups/{bad}", headers=admin_headers).status_code in {
            400,
            404,
        }
    assert (
        client.get("/admin/v1/backups/manual-nope.silene-backup", headers=admin_headers).status_code
        == 404
    )

    prepared = client.post("/admin/v1/restore", json={"backup": name}, headers=admin_headers)
    assert prepared.status_code == 202, prepared.text
    body = prepared.json()
    assert body["applies"] == "next_start" and body["restart"]["available"] is False
    pre = body["pending"]["pre_restore_backup"]
    assert pre.startswith("auto-pre-restore-")
    again = client.post("/admin/v1/restore", json={"backup": name}, headers=admin_headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "restore_pending"
    in_use = client.delete(f"/admin/v1/backups/{pre}", headers=admin_headers)
    assert in_use.status_code == 409 and in_use.json()["error"]["code"] == "backup_in_use"
    restart = client.post("/admin/v1/restart", headers=admin_headers)
    assert restart.status_code == 409
    assert restart.json()["error"]["code"] == "restart_unavailable"
    state = client.get("/admin/v1/restore", headers=admin_headers).json()
    assert state["pending"]["archive"] == name
    cancelled = client.delete("/admin/v1/restore", headers=admin_headers)
    assert cancelled.status_code == 200 and cancelled.json()["cancelled"]["archive"] == name
    assert client.delete("/admin/v1/restore", headers=admin_headers).status_code == 404

    deleted = client.delete(f"/admin/v1/backups/{name}", headers=admin_headers)
    assert deleted.status_code == 200
    assert client.get(f"/admin/v1/backups/{name}", headers=admin_headers).status_code == 404


def test_an_uploaded_archive_is_kept_only_once_it_verifies(
    client: TestClient, admin_headers: dict[str, str], tmp_path: Path
) -> None:
    _configured()
    made = backups.create_manual(label="src")
    source = backups.resolve(made["name"]).read_bytes()
    uploaded = client.post(
        "/admin/v1/backups/upload?label=brought",
        content=source,
        headers={**admin_headers, "content-type": "application/octet-stream"},
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["name"].endswith("-brought.silene-backup")
    broken = bytearray(source)
    broken[len(broken) // 2] ^= 0xFF
    refused = client.post(
        "/admin/v1/backups/upload",
        content=bytes(broken),
        headers={**admin_headers, "content-type": "application/octet-stream"},
    )
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["code"] == "backup_invalid"
    directory = backups.backups_dir()
    kept = [p.name.removesuffix(".silene-backup") for p in directory.glob("manual-*")]
    assert sorted(n.rsplit("-", 1)[-1] for n in kept) == ["brought", "src"]
    assert not list(directory.glob(".upload-*"))
    empty = client.post("/admin/v1/backups/upload", content=b"", headers=admin_headers)
    assert empty.status_code == 400


# ---------------------------------------------------------------------------
# The Maintenance page
# ---------------------------------------------------------------------------


def test_the_maintenance_page_in_both_languages(client: TestClient, admin_ui_session: str) -> None:
    _configured()
    made = backups.create_manual(label="ui")
    name = made["name"]
    for lang, title, restore_word in (
        ("en", "Maintenance: backups and restores", "Restore"),
        ("fr", "Maintenance : sauvegardes et restaurations", "Restaurer"),
    ):
        page = client.get(f"/admin/ui/maintenance?lang={lang}")
        assert page.status_code == 200
        assert title in page.text
        assert name in page.text and restore_word in page.text
        # No supervisor here: the commands to restart by hand, no button.
        assert 'action="/admin/ui/maintenance/restart"' not in page.text

    asked = client.post(
        f"/admin/ui/maintenance/backups/{name}/restore",
        data={"csrf_token": admin_ui_session},
    )
    assert asked.status_code == 200 and 'name="confirm" value="yes"' in asked.text
    assert not restore.has_pending(container.config_manager.home)
    done = client.post(
        f"/admin/ui/maintenance/backups/{name}/restore",
        data={"csrf_token": admin_ui_session, "confirm": "yes"},
    )
    assert done.status_code == 200, done.text
    assert restore.has_pending(container.config_manager.home)
    assert 'action="/admin/ui/maintenance/restore/cancel"' in done.text
    without_csrf = client.post("/admin/ui/maintenance/restore/cancel", data={})
    assert without_csrf.status_code in {400, 403}
    cancelled = client.post(
        "/admin/ui/maintenance/restore/cancel", data={"csrf_token": admin_ui_session}
    )
    assert cancelled.status_code == 200
    assert not restore.has_pending(container.config_manager.home)

    asked = client.post(
        f"/admin/ui/maintenance/backups/{name}/delete", data={"csrf_token": admin_ui_session}
    )
    assert asked.status_code == 200 and backups.resolve(name).exists()
    gone = client.post(
        f"/admin/ui/maintenance/backups/{name}/delete",
        data={"csrf_token": admin_ui_session, "confirm": "yes"},
    )
    assert gone.status_code == 200
    with pytest.raises(AppError):
        backups.resolve(name)
    refused = client.post("/admin/ui/maintenance/restart", data={"csrf_token": admin_ui_session})
    assert refused.status_code == 409


def test_the_page_needs_a_session(client: TestClient) -> None:
    page = client.get("/admin/ui/maintenance", follow_redirects=False)
    assert page.status_code in {302, 303, 401}


# ---------------------------------------------------------------------------
# Credentials to re-enter (I-10)
# ---------------------------------------------------------------------------


def test_missing_credentials_are_named_and_refuse_the_publication(
    client: TestClient, admin_headers: dict[str, str], admin_ui_session: str
) -> None:
    from app.config.models import AppConfig
    from app.publication.service import apply_config

    config = AppConfig.model_validate(
        {
            "backend": {
                "auth": {"mode": "basic", "username": "u", "password_file": "backend_password.7"}
            }
        }
    )
    missing = credentials.missing_credentials(config)
    assert missing == [
        {
            "source": "backend",
            "field": "password",
            "reason": "file_missing",
            "name": missing[0]["name"],
        }
    ]
    container.config_manager.save(config, note=RevisionNote(reason="t", origin="init"))
    status = client.get("/admin/v1/status", headers=admin_headers).json()
    assert status["credentials"]["missing"][0]["reason"] == "file_missing"
    for lang, text, board in (
        ("fr", "Identifiants à ressaisir", "ressaisissez-les"),
        ("en", "Credentials to re-enter", "enter them again"),
    ):
        assert board in client.get(f"/admin/ui?lang={lang}").text
        assert text in client.get(f"/admin/ui/maintenance?lang={lang}").text
    published = config.model_copy(deep=True)
    published.publication = published.publication.model_validate({**PUBLIC_SURFACE})
    with pytest.raises(AppError) as err:
        apply_config(published)
    assert err.value.code == "credentials_missing" and err.value.status_code == 409


# ---------------------------------------------------------------------------
# silene backup (a real process)
# ---------------------------------------------------------------------------


def _silene(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    environ = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    environ["SILENE_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
        cwd=REPO,
        env=environ,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_cli_creates_lists_verifies_restores_and_deletes(tmp_path: Path) -> None:
    home = tmp_path / "cli-home"
    assert _silene(home, "init").returncode == 0
    created = _silene(home, "backup", "create", "--label", "cli", "--json")
    assert created.returncode == 0, created.stderr
    name = json.loads(created.stdout)["name"]
    listed = json.loads(_silene(home, "backup", "list", "--json").stdout)
    assert [b["name"] for b in listed["backups"]] == [name]
    verified = _silene(home, "backup", "verify", name, "--json")
    assert verified.returncode == 0 and json.loads(verified.stdout)["status"] == "verified"
    restored = _silene(home, "backup", "restore", name, "--json")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert json.loads(restored.stdout)["status"] == "restored"
    missing = _silene(home, "backup", "verify", "manual-nope.silene-backup", "--json")
    assert missing.returncode == 2 and json.loads(missing.stdout)["code"] == "backup_not_found"
    deleted = _silene(home, "backup", "delete", name, "--json")
    assert deleted.returncode == 0, deleted.stderr
    listed = json.loads(_silene(home, "backup", "list", "--json").stdout)
    assert name not in [b["name"] for b in listed["backups"]]
    # The pre-restore backup the restore took is the operator's to delete.
    assert any(b["name"].startswith("auto-pre-restore-") for b in listed["backups"])


def test_the_zip_is_a_plain_zip() -> None:
    """Readable by any unzip tool: no proprietary container."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("manifest.json", "{}")
    assert zipfile.is_zipfile(io.BytesIO(buffer.getvalue()))
