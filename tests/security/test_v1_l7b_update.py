"""Lot L7-b: assisted update (decision I-12) and its backups (I-10, OPS-04).

Backup before migration, restore on a failed migration, rollback of a
server-archive install (``<root>/<version>`` + ``current``) when the new
version does not answer, and the version that keeps serving afterwards.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from app.errors import AppError
from app.storage.sqlite_store import SQLiteStore
from app.store.environment import LOCK_FILE, InstanceLock
from app.store.mirror import MirrorStore
from app.update import backup, install
from app.update.migrate import Step, migrate_with_backup

REPO = Path(__file__).resolve().parents[2]
SECRET = "inline-backend-password-0123456789"


# ---------------------------------------------------------------------------
# A home with a state database one migration behind, and optionally a
# mirror store whose schema version was reset (its migration then fails:
# the tables already exist).
# ---------------------------------------------------------------------------


def _layout(home: Path) -> backup.Layout:
    return backup.Layout(
        home=home,
        config=home / "config" / "silene.yaml",
        state_db=home / "data" / "silene_state.sqlite3",
        mirror_db=home / "data" / "mirror.sqlite3",
    )


def _state_versions(path: Path) -> list[int]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT version FROM schema_version ORDER BY version")]
    finally:
        conn.close()


def _user_version(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _make_home(home: Path, *, broken_mirror: bool = False, inline_secret: bool = False) -> None:
    layout = _layout(home)
    layout.config.parent.mkdir(parents=True)
    config: dict[str, Any] = {"storage": {"sqlite_path": str(layout.state_db)}}
    if inline_secret:
        config["backend"] = {"auth": {"mode": "basic", "username": "u", "password": SECRET}}
    layout.config.write_text(yaml.safe_dump(config))
    store = SQLiteStore(layout.state_db)
    store.initialize()
    store.close()
    conn = sqlite3.connect(layout.state_db)
    conn.execute("DELETE FROM schema_version WHERE version = 16")
    conn.execute("CREATE TABLE import_runs (id INTEGER)")
    conn.commit()
    conn.close()
    if broken_mirror:
        MirrorStore(layout.mirror_db).close()
        conn = sqlite3.connect(layout.mirror_db)
        conn.execute("PRAGMA user_version = 0")
        conn.close()


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.delenv("SILENE_STATE_DB_PATH", raising=False)
    monkeypatch.delenv("SILENE_CONFIG_PATH", raising=False)
    monkeypatch.delenv("SILENE_MIRROR_DB_PATH", raising=False)
    return home


# ---------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------


def test_backup_is_consistent_redacted_and_restorable(home: Path) -> None:
    _make_home(home, broken_mirror=True, inline_secret=True)
    layout = _layout(home)
    archive = backup.create(layout, label="manual test")
    assert archive.parent == home / "backups"
    assert archive.name.startswith("auto-") and archive.name.endswith(".silene-backup")
    assert oct(archive.stat().st_mode & 0o777) == "0o600"
    assert oct((home / "backups").stat().st_mode & 0o777) == "0o700"
    manifest = backup.verify(archive)
    assert manifest["contains_secrets"] is False
    assert manifest["config_redacted"] is True
    assert set(manifest["members"]) == {"state.sqlite3", "mirror.sqlite3", "config/silene.yaml"}
    with zipfile.ZipFile(archive) as z:
        assert all(SECRET.encode() not in z.read(n) for n in z.namelist())

    # The databases change; the restore puts them back. The config did
    # not change: it is left as is, with the secret written in it.
    conn = sqlite3.connect(layout.state_db)
    conn.execute("INSERT INTO schema_version VALUES (99, 'x', 'now')")
    conn.commit()
    conn.close()
    layout.mirror_db.unlink()
    report = backup.restore(archive, layout)
    assert report.restored == ["state.sqlite3", "mirror.sqlite3"]
    assert 99 not in _state_versions(layout.state_db)
    assert layout.mirror_db.exists()
    assert report.config_restored is False
    assert SECRET in layout.config.read_text()


def test_restore_rewrites_a_changed_config_and_sets_aside_new_databases(home: Path) -> None:
    _make_home(home)
    layout = _layout(home)
    archive = backup.create(layout, label="t")
    layout.config.write_text("schema_profile: museum\n")
    MirrorStore(layout.mirror_db).close()
    report = backup.restore(archive, layout)
    assert report.config_restored is True
    assert "museum" not in layout.config.read_text()
    assert not layout.mirror_db.exists()
    assert len(report.set_aside) == 1 and ".rolled-back-" in report.set_aside[0]


def test_tampered_or_newer_backups_are_refused(home: Path) -> None:
    _make_home(home)
    layout = _layout(home)
    archive = backup.create(layout, label="t")
    tampered = home / "tampered.silene-backup"
    with zipfile.ZipFile(archive) as src, zipfile.ZipFile(tampered, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            dst.writestr(name, data + b"x" if name == "state.sqlite3" else data)
    with pytest.raises(AppError) as err:
        backup.restore(tampered, layout)
    assert err.value.code == "backup_invalid"

    newer = home / "newer.silene-backup"
    with zipfile.ZipFile(newer, "w") as z:
        z.writestr("manifest.json", json.dumps({"format_version": 99, "members": {}}))
    with pytest.raises(AppError, match="newer"):
        backup.verify(newer)
    (home / "junk.silene-backup").write_text("not a zip")
    with pytest.raises(AppError, match="unreadable"):
        backup.verify(home / "junk.silene-backup")
    with zipfile.ZipFile(home / "list.silene-backup", "w") as z:
        z.writestr("manifest.json", "[]")
    with pytest.raises(AppError, match="not an object"):
        backup.verify(home / "list.silene-backup")
    with zipfile.ZipFile(home / "nomembers.silene-backup", "w") as z:
        z.writestr("manifest.json", json.dumps({"format_version": 1}))
    with pytest.raises(AppError, match="no members"):
        backup.verify(home / "nomembers.silene-backup")


def test_a_non_mapping_config_is_refused(home: Path) -> None:
    _make_home(home)
    _layout(home).config.write_text("- a list\n")
    with pytest.raises(AppError):
        backup.create(_layout(home), label="t")


def test_prune_keeps_the_last_seven_automatic_backups(tmp_path: Path) -> None:
    for i in range(10):
        (tmp_path / f"auto-2026010{i}T000000Z-x.silene-backup").write_text("")
    (tmp_path / "manual.silene-backup").write_text("")
    removed = backup.prune(tmp_path)
    assert [p.name[:14] for p in removed] == [
        "auto-20260100T",
        "auto-20260101T",
        "auto-20260102T",
    ]
    assert (tmp_path / "manual.silene-backup").exists()
    assert len(list(tmp_path.glob("auto-*"))) == 7
    assert len(backup.prune(tmp_path, keep=0)) == 7


def test_a_backup_is_refused_when_space_is_short(home: Path) -> None:
    _make_home(home)
    layout = _layout(home)
    with pytest.raises(AppError) as err:
        backup.create(layout, label="t", free=lambda _p: 1024)
    assert err.value.code == "update_insufficient_space"
    assert err.value.details["available_bytes"] == 1024
    assert not list((home / "backups").glob("*.silene-backup"))


# ---------------------------------------------------------------------------
# Migration behind a backup
# ---------------------------------------------------------------------------


def _fake_step(path: Path, apply: Any, target: int = 2) -> Step:
    return Step("fake", path, _user_version, target, apply)


def _make_fake_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.execute("INSERT INTO t VALUES ('before')")
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()


def test_nothing_to_migrate_writes_nothing(home: Path) -> None:
    layout = _layout(home)
    store = SQLiteStore(layout.state_db)
    store.initialize()
    store.close()
    outcome = migrate_with_backup(layout)
    assert outcome.status == "up_to_date"
    assert outcome.backup is None
    assert not (home / "backups").exists()


def test_a_failed_migration_restores_the_backup(home: Path) -> None:
    layout = _layout(home)
    _make_fake_db(layout.state_db)

    def half_then_fail(path: Path) -> None:
        conn = sqlite3.connect(path)
        conn.execute("UPDATE t SET v = 'half-migrated'")
        conn.execute("PRAGMA user_version = 2")
        conn.commit()
        conn.close()
        raise RuntimeError("boom")

    with pytest.raises(AppError) as err:
        migrate_with_backup(layout, steps=[_fake_step(layout.state_db, half_then_fail)])
    assert err.value.code == "update_migration_failed"
    assert err.value.details["cause"] == "RuntimeError"
    assert Path(str(err.value.details["backup"])).exists()
    conn = sqlite3.connect(layout.state_db)
    assert conn.execute("SELECT v FROM t").fetchone()[0] == "before"
    conn.close()
    assert _user_version(layout.state_db) == 1


def test_a_failed_restore_is_reported_loudly(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layout = _layout(home)
    _make_fake_db(layout.state_db)

    def fail(path: Path) -> None:
        raise RuntimeError("boom")

    def broken_restore(*_a: object) -> None:
        raise OSError("disk gone")

    monkeypatch.setattr(backup, "restore", broken_restore)
    with pytest.raises(AppError) as err:
        migrate_with_backup(layout, steps=[_fake_step(layout.state_db, fail)])
    assert err.value.code == "update_restore_failed"
    assert "silene update restore --backup" in err.value.message


def test_a_newer_schema_is_refused_before_anything(home: Path) -> None:
    layout = _layout(home)
    _make_fake_db(layout.state_db)
    with pytest.raises(AppError) as err:
        migrate_with_backup(layout, steps=[_fake_step(layout.state_db, print, target=0)])
    assert err.value.code == "update_schema_newer"
    assert not (home / "backups").exists()


def test_migrating_under_a_running_service_is_refused(home: Path) -> None:
    layout = _layout(home)
    _make_fake_db(layout.state_db)
    running = InstanceLock(home / LOCK_FILE)
    # Another open file description: what a running service holds.
    held = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl,sys,time;f=open(sys.argv[1],'a+');"
            "fcntl.flock(f,fcntl.LOCK_EX);print('ok',flush=True);time.sleep(30)",
            str(running.path),
        ],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert held.stdout is not None and held.stdout.readline().strip() == "ok"
        with pytest.raises(AppError) as err:
            migrate_with_backup(layout, steps=[_fake_step(layout.state_db, print)])
        assert err.value.code == "update_service_running"
    finally:
        held.kill()
        held.wait()


def test_real_schemas_migrate_behind_a_backup_and_prune(home: Path) -> None:
    _make_home(home)
    layout = _layout(home)
    for i in range(8):
        (home / "backups").mkdir(exist_ok=True)
        (home / "backups" / f"auto-2000010{i}T000000Z-old.silene-backup").write_text("")
    outcome = migrate_with_backup(layout)
    assert outcome.status == "migrated"
    assert outcome.migrated == ["state"]
    assert 16 in _state_versions(layout.state_db)
    assert len(outcome.pruned) == 2
    manifest = backup.verify(Path(str(outcome.backup)))
    assert manifest["reason"] == "pre-update"
    # The state database records its schema in ``schema_version`` (16 was
    # removed by _make_home), not in user_version (L7-c, TST-19).
    assert manifest["schema_versions"]["state.sqlite3"] == 15


def test_real_failing_mirror_migration_restores_both_databases(home: Path) -> None:
    _make_home(home, broken_mirror=True)
    layout = _layout(home)
    with pytest.raises(AppError) as err:
        migrate_with_backup(layout)
    assert err.value.code == "update_migration_failed"
    assert err.value.details["step"] == "mirror"
    # The state migration that had succeeded is undone too.
    assert 16 not in _state_versions(layout.state_db)
    assert _user_version(layout.mirror_db) == 0


# ---------------------------------------------------------------------------
# CLI: start, migrate, restore
# ---------------------------------------------------------------------------


def _silene(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("SILENE_")},
        "SILENE_HOME": str(home),
    }
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
        env=env,
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_cli_migrate_and_restore(home: Path) -> None:
    _make_home(home)
    migrated = _silene(home, "update", "migrate", "--json", "--label", "from-1.0")
    assert migrated.returncode == 0, migrated.stderr
    outcome = json.loads(migrated.stdout.strip().splitlines()[-1])
    assert outcome["status"] == "migrated"
    assert "from-1.0" in outcome["backup"]
    assert 16 in _state_versions(_layout(home).state_db)

    restored = _silene(home, "update", "restore", "--backup", outcome["backup"], "--json")
    assert restored.returncode == 0, restored.stderr
    payload = json.loads(restored.stdout)
    assert payload["status"] == "restored"
    assert payload["publication"] == "suspended_at_next_start"
    assert 16 not in _state_versions(_layout(home).state_db)
    # Decision I-19: a manual restore leaves a private marker for the next start.
    marker = home / "data" / "restore_pending.json"
    assert oct(marker.stat().st_mode & 0o777) == "0o600"
    recorded = json.loads(marker.read_text())
    assert recorded["archive"] == Path(outcome["backup"]).name
    assert recorded["backup_created_at"] and recorded["restored_at"]
    marker.unlink()

    again = _silene(home, "update", "migrate")
    assert again.returncode == 0 and '"migrated"' in again.stdout


def test_cli_restore_with_rollback_leaves_the_publication_alone(home: Path) -> None:
    _make_home(home)
    archive = backup.create(_layout(home), label="t")
    restored = _silene(home, "update", "restore", "--backup", str(archive), "--rollback", "--json")
    assert restored.returncode == 0, restored.stderr
    assert json.loads(restored.stdout)["publication"] == "unchanged"
    assert not (home / "data" / "restore_pending.json").exists()


def test_cli_restore_reports_a_marker_it_could_not_write(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.update import restore_marker

    _make_home(home)
    archive = backup.create(_layout(home), label="t")

    def refuse(*_a: Any, **_k: Any) -> Path:
        raise PermissionError("read-only")

    monkeypatch.setattr(restore_marker, "write", refuse)
    code = cli.cmd_update_restore(
        argparse.Namespace(backup=str(archive), json=True, rollback=False)
    )
    # The marker comes first (review of L7): without it, nothing is restored.
    assert code == cli.EXIT_UPDATE_REFUSED
    assert json.loads(capsys.readouterr().out)["code"] == "update_restore_marker_failed"


def test_cli_migrate_failure_exit_codes(home: Path) -> None:
    _make_home(home, broken_mirror=True)
    failed = _silene(home, "update", "migrate", "--json")
    assert failed.returncode == 1
    announced, last = (json.loads(line) for line in failed.stdout.splitlines())
    assert announced["status"] == "backup_taken"  # before any migration step
    assert last["code"] == "update_migration_failed"
    bad = _silene(home, "update", "restore", "--backup", str(home / "nope.silene-backup"))
    assert bad.returncode == 4
    assert "backup_invalid" in bad.stderr


def test_cli_restore_refused_while_running(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.store.environment import StoreUnavailable

    def held(self: InstanceLock) -> None:
        raise StoreUnavailable("held")

    monkeypatch.setattr(InstanceLock, "acquire", held)
    code = cli.cmd_update_restore(argparse.Namespace(backup="x", json=True, rollback=False))
    assert code == 4
    assert json.loads(capsys.readouterr().out)["code"] == "update_service_running"


def test_start_migrates_behind_a_backup_or_refuses(
    home: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import cli

    _make_home(home)
    cli.prepare_storage()
    assert "backup taken first" in capsys.readouterr().out
    assert list((home / "backups").glob("auto-*.silene-backup"))

    _make_home(home / "broken", broken_mirror=True)
    monkeypatch.setenv("SILENE_HOME", str(home / "broken"))
    with pytest.raises(SystemExit) as exit_info:
        cli.prepare_storage()
    assert exit_info.value.code == 1
    assert "update_migration_failed" in capsys.readouterr().err


def test_restore_report_is_restorable_with_restore_failure_code(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    def fail(*_a: Any, **_k: Any) -> None:
        raise AppError("update_restore_failed", "both failed")

    monkeypatch.setattr("app.update.migrate.migrate_with_backup", fail)
    code = cli.cmd_update_migrate(argparse.Namespace(label=None, json=False))
    assert code == 3
    assert "both failed" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Server-archive upgrade: <root>/<version> + current, rollback
# ---------------------------------------------------------------------------


@dataclass
class FakeSystem(install.SystemRunner):
    """systemd and the health check simulated; the CLI really runs."""

    healthy_versions: set[str] = field(default_factory=set)
    root: Path = Path()
    events: list[str] = field(default_factory=list)
    running: str | None = None
    fail_restore: bool = False

    def service(self, action: str) -> None:
        self.events.append(action)
        if action == "start":
            self.running = os.readlink(self.root / "current")
        else:
            self.running = None

    def silene(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.events.append(" ".join(args[:2]))
        if self.fail_restore and args[1] == "restore":
            return subprocess.CompletedProcess(list(args), 4, '{"code": "backup_invalid"}', "")
        return super().silene(args)

    def healthy(self, url: str, timeout: float) -> bool:
        return self.running in self.healthy_versions


def _installation(tmp_path: Path) -> install.Installation:
    root = tmp_path / "opt" / "silene"
    for version in ("1.0.0", "1.1.0"):
        (root / version / "bin").mkdir(parents=True)
    os.symlink("1.0.0", root / "current")
    return install.Installation(root)


def _system(inst: install.Installation, home: Path, **kwargs: Any) -> FakeSystem:
    return FakeSystem(unit="silene.service", home=home, root=inst.root, **kwargs)


def test_upgrade_switches_to_the_new_version(tmp_path: Path, home: Path) -> None:
    _make_home(home)
    inst = _installation(tmp_path)
    system = _system(inst, home, healthy_versions={"1.1.0"})
    report = install.upgrade(inst, "1.1.0", system, health_url="http://x/v1/livez")
    assert report.exit_code == install.EXIT_UPDATED
    assert report.serving == "1.1.0"
    assert os.readlink(inst.current) == "1.1.0"
    assert report.backup and Path(report.backup).exists()
    assert system.events == ["stop", "update migrate", "start"]
    assert 16 in _state_versions(_layout(home).state_db)


def test_failed_migration_leaves_the_previous_version_serving(tmp_path: Path, home: Path) -> None:
    _make_home(home, broken_mirror=True)
    inst = _installation(tmp_path)
    system = _system(inst, home, healthy_versions={"1.0.0", "1.1.0"})
    report = install.upgrade(inst, "1.1.0", system, health_url="http://x/v1/livez")
    assert report.status == "migration_failed"
    assert report.exit_code == install.EXIT_MIGRATION_FAILED
    assert report.detail["code"] == "update_migration_failed"
    assert os.readlink(inst.current) == "1.0.0"
    assert system.running == "1.0.0" and report.serving == "1.0.0"
    assert 16 not in _state_versions(_layout(home).state_db)
    assert _user_version(_layout(home).mirror_db) == 0


def test_unhealthy_new_version_is_rolled_back(tmp_path: Path, home: Path) -> None:
    _make_home(home)
    inst = _installation(tmp_path)
    system = _system(inst, home, healthy_versions={"1.0.0"})
    report = install.upgrade(inst, "1.1.0", system, health_url="http://x/v1/livez")
    assert report.status == "rolled_back"
    assert report.exit_code == install.EXIT_ROLLED_BACK
    assert system.events == [
        "stop",
        "update migrate",
        "start",
        "stop",
        "update restore",
        "start",
    ]
    assert os.readlink(inst.current) == "1.0.0"
    assert system.running == "1.0.0" and report.serving == "1.0.0"
    # The data is back at the previous version's schema.
    assert 16 not in _state_versions(_layout(home).state_db)
    # Its own backup, minutes old: the automatic rollback does not suspend (I-19).
    assert not (home / "data" / "restore_pending.json").exists()


def test_rollback_failures_ask_for_a_human(tmp_path: Path, home: Path) -> None:
    _make_home(home)
    inst = _installation(tmp_path)
    system = _system(inst, home, healthy_versions=set(), fail_restore=True)
    report = install.upgrade(inst, "1.1.0", system, health_url="http://x/v1/livez")
    assert report.exit_code == install.EXIT_ROLLBACK_FAILED
    assert system.running is None  # never started on data it cannot read

    _make_home(home / "b")
    inst_b = _installation(tmp_path / "b")
    system_b = _system(inst_b, home / "b", healthy_versions=set())
    report_b = install.upgrade(inst_b, "1.1.0", system_b, health_url="http://x/v1/livez")
    assert report_b.status == "rollback_failed"
    assert os.readlink(inst_b.current) == "1.0.0"


def test_migration_failure_with_unhealthy_previous_needs_a_human(
    tmp_path: Path, home: Path
) -> None:
    _make_home(home, broken_mirror=True)
    inst = _installation(tmp_path)
    report = install.upgrade(inst, "1.1.0", _system(inst, home), health_url="http://x/v1/livez")
    assert report.exit_code == install.EXIT_ROLLBACK_FAILED and report.serving is None


def test_migration_whose_restore_failed_does_not_restart(tmp_path: Path, home: Path) -> None:
    inst = _installation(tmp_path)
    system = _system(inst, home, healthy_versions={"1.0.0"})

    def restore_failed(args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        system.events.append("update migrate")
        out = json.dumps({"status": "failed", "code": "update_restore_failed"})
        return subprocess.CompletedProcess(list(args), 3, "noise\n" + out, "")

    system.silene = restore_failed  # type: ignore[method-assign]
    report = install.upgrade(inst, "1.1.0", system, health_url="http://x/v1/livez")
    assert report.exit_code == install.EXIT_ROLLBACK_FAILED
    assert system.events == ["stop", "update migrate"]


def test_upgrade_refusals_change_nothing(tmp_path: Path) -> None:
    inst = _installation(tmp_path)
    for bad in ("1.0.0", "current", "../elsewhere", str(tmp_path)):
        with pytest.raises(AppError) as err:
            install.upgrade(inst, bad, None, health_url="x")  # type: ignore[arg-type]
        assert err.value.code == "update_refused"
    plain = install.Installation(tmp_path / "plain")
    (tmp_path / "plain" / "current").mkdir(parents=True)
    with pytest.raises(AppError, match="not a symbolic link"):
        plain.target()
    assert os.readlink(inst.current) == "1.0.0"


def test_switch_is_atomic_and_relative(tmp_path: Path) -> None:
    inst = _installation(tmp_path)
    os.symlink("stale", inst.root / f".current-{os.getpid()}")
    inst.switch(inst.root / "1.1.0")
    assert os.readlink(inst.current) == "1.1.0"
    assert not (inst.root / f".current-{os.getpid()}").is_symlink()


def test_cli_apply_reports_json_and_exit_code(
    tmp_path: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    _make_home(home)
    inst = _installation(tmp_path)

    def system(**kwargs: Any) -> FakeSystem:
        return FakeSystem(**kwargs, root=inst.root, healthy_versions={"1.0.0"})

    monkeypatch.setattr(install, "SystemRunner", system)
    args = argparse.Namespace(
        install_root=str(inst.root),
        new="1.1.0",
        service="silene.service",
        home=str(home),
        user="",
        group="",
        health_url="http://127.0.0.1:8000/v1/livez",
        health_timeout=1.0,
        unit_file=None,
        unit_path=str(tmp_path / "silene.service"),
    )
    assert cli.cmd_update_apply(args) == install.EXIT_ROLLED_BACK
    assert json.loads(capsys.readouterr().out)["status"] == "rolled_back"
    args.new = "1.0.0"
    assert cli.cmd_update_apply(args) == install.EXIT_REFUSED
    assert json.loads(capsys.readouterr().out)["code"] == "update_refused"

    def broken(*_a: Any, **_k: Any) -> None:
        raise subprocess.CalledProcessError(1, ["systemctl"])

    monkeypatch.setattr(install, "upgrade", broken)
    assert cli.cmd_update_apply(args) == install.EXIT_ROLLBACK_FAILED
    assert json.loads(capsys.readouterr().out)["code"] == "update_unexpected"


def test_cli_parser_knows_the_update_commands() -> None:
    from app.cli import build_parser

    args = build_parser().parse_args(["update", "apply", "--new", "1.1.0"])
    assert args.install_root == "/opt/silene" and args.home == "/var/lib/silene"
    assert args.user == "silene" and args.health_url.endswith("/v1/livez")
    restore = build_parser().parse_args(["update", "restore", "--backup", "x"])
    assert restore.rollback is False
    assert build_parser().parse_args(["update", "restore", "--backup", "x", "--rollback"]).rollback


# ---------------------------------------------------------------------------
# The real system runner, without systemd
# ---------------------------------------------------------------------------


def test_system_runner_calls_systemctl(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        install.subprocess,
        "run",
        lambda argv, **kw: calls.append(argv),  # type: ignore[misc]
    )
    install.SystemRunner(unit="silene.service", home=Path("/x")).service("stop")
    assert calls[0][0].endswith("systemctl") and calls[0][1:] == ["stop", "silene.service"]


def test_system_runner_health_check(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([httpx.ConnectError("refused"), 503, 200])

    def handler(request: httpx.Request) -> httpx.Response:
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)

    real_client = httpx.Client
    monkeypatch.setattr(
        install.httpx,
        "Client",
        lambda **kw: real_client(transport=httpx.MockTransport(handler)),
    )
    sleeps: list[float] = []
    runner = install.SystemRunner(unit="u", home=Path("/x"), sleep=sleeps.append)
    assert runner.healthy("http://127.0.0.1:1/v1/livez", timeout=30)
    assert sleeps == [1.0, 1.0]
    answers = iter([503])
    assert not runner.healthy("http://127.0.0.1:1/v1/livez", timeout=0)


# ---------------------------------------------------------------------------
# Publication after a manual restore (decision I-19)
# ---------------------------------------------------------------------------


@pytest.fixture
def restore_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """SILENE_HOME for the marker; the container keeps its own test state."""
    home = tmp_path / "restore-home"
    (home / "data").mkdir(parents=True)
    monkeypatch.setenv("SILENE_HOME", str(home))
    return home


def _start() -> None:
    """A start of the application: its lifespan runs, then it stops."""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as client:
        client.get("/v1/livez")


def _pending(home: Path, name: str = "auto-x-t.silene-backup") -> Path:
    from app.update import restore_marker

    return restore_marker.write(
        home, archive=Path(name), backup_created_at="2026-12-01T00:00:00+00:00"
    )


def test_start_after_a_manual_restore_suspends_the_publication(restore_home: Path) -> None:
    from fastapi.testclient import TestClient

    from app.dependencies import container
    from app.main import app

    marker = _pending(restore_home)
    assert container.config_manager.config.publication.status == "public"
    with TestClient(app) as client:
        # Suspended before the first request is served.
        assert client.get("/v1/search", params={"q": "x"}).status_code == 503
    pub = container.config_manager.config.publication
    assert pub.status == "suspended"
    assert pub.resume_status == "public"
    assert pub.suspension_reason == "restored_from_backup: auto-x-t.silene-backup"
    assert not marker.exists()


def test_start_after_a_manual_restore_leaves_an_unpublished_status(restore_home: Path) -> None:
    from app.dependencies import container

    container.config_manager.config.publication.status = "unpublished"
    marker = _pending(restore_home)
    _start()
    assert container.config_manager.config.publication.status == "unpublished"
    assert not marker.exists()


def test_a_failed_suspension_refuses_to_start_and_keeps_the_marker(
    restore_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.dependencies import container
    from app.publication import service

    def broken(*_a: Any, **_k: Any) -> None:
        raise OSError("read-only configuration")

    monkeypatch.setattr(service, "suspend", broken)
    marker = _pending(restore_home)
    with pytest.raises(RuntimeError, match="Silene cannot start") as err:
        _start()
    assert "restore_suspension_failed" in str(err.value)
    assert marker.exists()
    assert container.config_manager.config.publication.status == "public"


def test_an_unreadable_marker_still_suspends(restore_home: Path) -> None:
    from app.dependencies import container
    from app.update import restore_marker

    restore_marker.marker_path(restore_home).write_text("{not json")
    _start()
    pub = container.config_manager.config.publication
    assert pub.status == "suspended"
    assert pub.suspension_reason == "restored_from_backup: unknown"


def test_a_restored_config_never_undoes_a_suspension(
    restore_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backup says public; an emergency suspension came after it."""
    from app import cli
    from app.config.manager import ConfigManager
    from app.dependencies import container
    from app.update import restore_marker
    from tests._publication import published

    data_dir = restore_home / "data"
    monkeypatch.setenv("SILENE_STATE_DB_PATH", str(data_dir / "state.sqlite3"))
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(data_dir / "mirror.sqlite3"))
    monkeypatch.delenv("SILENE_CONFIG_PATH", raising=False)
    layout = backup.Layout.current()
    layout.config.parent.mkdir(parents=True)
    SQLiteStore(layout.state_db).initialize()
    public = published().model_dump(mode="json")
    layout.config.write_text(yaml.safe_dump(public))
    archive = backup.create(layout, label="before-emergency")
    suspended = published(status="suspended", resume_status="public").model_dump(mode="json")
    layout.config.write_text(yaml.safe_dump(suspended))

    code = cli.cmd_update_restore(
        argparse.Namespace(backup=str(archive), json=True, rollback=False)
    )
    assert code == 0
    restored = ConfigManager(layout.config, require_existing=True).config
    assert restored.publication.status == "public"  # the file went back...
    assert restore_marker.read(restore_home) is not None

    container.config = restored  # ...and the next start loads it
    _start()
    pub = container.config_manager.config.publication
    assert pub.status == "suspended"
    assert pub.suspension_reason == f"restored_from_backup: {archive.name}"


def _harvested_generation(checked_at: str) -> None:
    from app.connectors.contracts import ChangeBatch, Generation
    from app.dependencies import container
    from app.store.writer import IndexSpec, MirrorWriter
    from app.sync.projection import canonical, fingerprint, projection_spec

    cfg = container.config
    store = container.mirror_store
    src = container.store.add_import_source(
        label="oai", kind="oaipmh", url="https://oai.example.org/oai"
    )
    source = f"source-{src.id}"
    writer = MirrorWriter(store, IndexSpec(search=("title",), values=()))
    number = store.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(cfg),
        projection=canonical(projection_spec(cfg)),
        visibility_checked_at=checked_at,
    )
    record = {"id": "pub-1", "type": "book", "title": "Un"}
    upsert = {"source_record_id": "1", "record": record, "collections": ["main"]}
    writer.apply(Generation(source, number), ChangeBatch(upserts=(upsert,)))
    writer.activate(Generation(source, number))


@pytest.mark.parametrize("fresh", [True, False])
def test_resume_after_a_restore_follows_the_visibility_clock(
    restore_home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fresh: bool
) -> None:
    from datetime import datetime, timezone

    from app.adapters.factory import build_adapter
    from app.dependencies import container
    from app.main import apply_pending_restore
    from app.publication import service

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    # No synchronisation job from the maintenance pass in this test.
    monkeypatch.setattr(service, "_maintain_mirror", lambda: None)
    container.config.backend.type = "mirror"
    container.adapter = build_adapter(container.config)
    try:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        _harvested_generation(now if fresh else "2000-01-01T00:00:00.000Z")
        _pending(restore_home)
        apply_pending_restore()
        assert container.config_manager.config.publication.status == "suspended"
        if fresh:
            service.resume()
            assert container.config_manager.config.publication.status == "public"
        else:
            with pytest.raises(AppError) as exc:
                service.resume()
            assert exc.value.code == "visibility_stale"
            assert container.config_manager.config.publication.status == "suspended"
    finally:
        container.mirror_store.close()
