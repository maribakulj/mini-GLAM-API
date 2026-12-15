"""Review of lot L7: the assisted update and the manual restore (I-12, I-19).

- ``update apply`` reads ``update migrate``'s outcome strictly: only the
  error codes that guarantee the data is as before restart the previous
  version; anything else (a signal, no JSON, an unknown code, an argparse
  error) restores the backup ``migrate`` announced before migrating, or
  leaves the service stopped for a human;
- the new systemd unit is installed by ``update apply`` once the migration
  succeeded, and the old one is put back before the previous version is
  started again;
- the health check reaches a Silene that checks ``Host`` (IPv6 literal,
  non-loopback listen address with a declared public address) and never
  raises;
- ``update restore`` and ``update migrate`` resolve their paths without
  validating the whole configuration, and report a configuration they
  cannot read as JSON;
- a manual restore writes its publication marker before any file, and a
  failed placement is reported, never a traceback.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from app.config.models import NetworkConfig
from app.storage.sqlite_store import SQLiteStore
from app.update import backup, install, restore

REPO = Path(__file__).resolve().parents[2]
URL = "http://127.0.0.1:8000/v1/livez"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    monkeypatch.setenv("SILENE_HOME", str(home))
    for name in ("SILENE_STATE_DB_PATH", "SILENE_CONFIG_SEED", "SILENE_MIRROR_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    return home


def _layout(home: Path) -> backup.Layout:
    return backup.Layout(
        home=home,
        config=home / "config" / "silene.yaml",
        state_db=home / "data" / "silene_state.sqlite3",
        mirror_db=home / "data" / "mirror.sqlite3",
    )


def _state(home: Path, config: dict[str, Any] | None = None) -> None:
    layout = _layout(home)
    layout.config.write_text(yaml.safe_dump(config or {}))
    store = SQLiteStore(layout.state_db)
    store.initialize()
    store.close()


# ---------------------------------------------------------------------------
# update apply: a strict reading of migrate's outcome
# ---------------------------------------------------------------------------


def _installation(tmp_path: Path) -> install.Installation:
    root = tmp_path / "opt" / "silene"
    for version in ("1.0.0", "1.1.0"):
        (root / version / "systemd").mkdir(parents=True)
        (root / version / "systemd" / "silene.service").write_text(f"unit of {version}\n")
    os.symlink("1.0.0", root / "current")
    return install.Installation(root)


@dataclass
class Scripted:
    """A runner whose ``silene`` answers are scripted, one per call."""

    answers: list[subprocess.CompletedProcess[str]]
    healthy_answer: bool = True
    events: list[str] = field(default_factory=list)
    unit: bytes | None = b"unit of 1.0.0\n"
    unit_at_start: list[bytes | None] = field(default_factory=list)

    def service(self, action: str) -> None:
        self.events.append(action)
        if action == "start":
            self.unit_at_start.append(self.unit)

    def silene(self, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.events.append(" ".join(args[:2]) + (" --rollback" if "--rollback" in args else ""))
        return self.answers.pop(0)

    def healthy(self, url: str, timeout: float) -> bool:
        return self.healthy_answer

    def read_unit(self) -> bytes | None:
        return self.unit

    def write_unit(self, data: bytes) -> None:
        self.events.append("write-unit")
        self.unit = data


def _done(code: int, *lines: dict[str, Any], stderr: str = "") -> subprocess.CompletedProcess[str]:
    out = "\n".join(json.dumps(line) for line in lines)
    return subprocess.CompletedProcess(["silene"], code, out, stderr)


def _upgrade(tmp_path: Path, runner: Scripted, **kwargs: Any) -> install.Report:
    return install.upgrade(
        _installation(tmp_path), "1.1.0", runner, health_url=URL, health_timeout=1, **kwargs
    )


def test_a_migrate_killed_without_output_leaves_the_service_stopped(tmp_path: Path) -> None:
    """The reviewer's case: SIGKILL (OOM) mid-migration, no JSON at all."""
    runner = Scripted([_done(-9)])
    report = _upgrade(tmp_path, runner)
    assert report.exit_code == install.EXIT_ROLLBACK_FAILED
    assert report.status == "rollback_failed" and report.serving is None
    assert runner.events == ["stop", "update migrate"]  # never restarted
    assert report.detail["returncode"] == -9


@pytest.mark.parametrize(
    "answer",
    [
        _done(4, {"status": "failed", "code": "something_new"}),
        _done(2, stderr="usage: silene update migrate: error: unrecognized arguments"),
        _done(1, stderr="Traceback (most recent call last):\n  sqlite3.DatabaseError"),
        _done(0, {"status": "weird"}),  # success without an outcome is no success
    ],
)
def test_an_unknown_outcome_without_a_backup_needs_a_human(
    tmp_path: Path, answer: subprocess.CompletedProcess[str]
) -> None:
    runner = Scripted([answer])
    report = _upgrade(tmp_path, runner)
    assert report.exit_code == install.EXIT_ROLLBACK_FAILED and report.serving is None
    assert "start" not in runner.events
    assert os.readlink(tmp_path / "opt" / "silene" / "current") == "1.0.0"


@pytest.mark.parametrize("code", sorted(install.DATA_UNCHANGED_CODES))
def test_known_codes_restart_the_previous_version(tmp_path: Path, code: str) -> None:
    runner = Scripted([_done(4, {"status": "failed", "code": code})])
    report = _upgrade(tmp_path, runner)
    assert report.exit_code == install.EXIT_MIGRATION_FAILED and report.serving == "1.0.0"
    assert runner.events == ["stop", "update migrate", "start"]


def test_known_codes_are_the_ones_that_change_nothing() -> None:
    assert install.DATA_UNCHANGED_CODES == {
        "update_migration_failed",  # migrate restored its backup
        "update_schema_newer",
        "update_insufficient_space",
        "update_service_running",
        "update_config_unreadable",
        "configuration_error",  # the config could not be backed up: before any change
    }


def test_a_migrate_that_died_after_its_backup_is_restored_by_apply(tmp_path: Path) -> None:
    announced = {"status": "backup_taken", "backup": "/var/lib/silene/backups/auto-x.silene-backup"}
    runner = Scripted([_done(-9, announced), _done(0, {"status": "restored"})])
    report = _upgrade(tmp_path, runner)
    assert report.exit_code == install.EXIT_MIGRATION_FAILED
    assert report.status == "migration_failed" and report.serving == "1.0.0"
    assert report.backup == announced["backup"]
    assert report.detail["restored_by"] == "update apply"
    # Its own backup, minutes old, service stopped: --rollback (I-19 exemption).
    assert runner.events == ["stop", "update migrate", "update restore --rollback", "start"]


def test_a_failed_restore_after_a_dead_migrate_never_restarts(tmp_path: Path) -> None:
    announced = {"status": "backup_taken", "backup": "/b/auto-x.silene-backup"}
    runner = Scripted([_done(-9, announced), _done(3, {"code": "update_restore_failed"})])
    report = _upgrade(tmp_path, runner)
    assert report.exit_code == install.EXIT_ROLLBACK_FAILED and "start" not in runner.events


def test_migrate_announces_its_backup_before_migrating(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli
    from app.update import migrate

    _state(home)
    seen: list[str] = []

    def dies(path: Path) -> None:
        seen.append(capsys.readouterr().out)
        raise KeyboardInterrupt  # what a signal does: no error line follows

    step = migrate.Step("state", _layout(home).state_db, lambda p: 1, 2, dies)
    monkeypatch.setattr(migrate, "default_steps", lambda layout: [step])
    with pytest.raises(KeyboardInterrupt):
        cli.cmd_update_migrate(argparse.Namespace(label="from-1.0.0", json=True))
    (line,) = [json.loads(x) for x in seen[0].splitlines() if x.strip()]
    assert line["status"] == "backup_taken" and Path(line["backup"]).exists()


# ---------------------------------------------------------------------------
# The systemd unit follows the version in service (install.sh no longer
# installs the new one before update apply runs)
# ---------------------------------------------------------------------------


def test_the_new_unit_is_installed_only_after_the_migration(tmp_path: Path) -> None:
    runner = Scripted([_done(0, {"status": "migrated", "backup": "/b/x"})])
    unit = tmp_path / "opt" / "silene" / "1.1.0" / "systemd" / "silene.service"
    report = _upgrade(tmp_path, runner, unit_file=unit)
    assert report.exit_code == install.EXIT_UPDATED
    assert runner.events == ["stop", "update migrate", "write-unit", "start"]
    assert runner.unit_at_start == [b"unit of 1.1.0\n"]


def test_a_failed_migration_restarts_under_the_old_unit(tmp_path: Path) -> None:
    runner = Scripted([_done(1, {"code": "update_migration_failed"})])
    unit = tmp_path / "opt" / "silene" / "1.1.0" / "systemd" / "silene.service"
    _upgrade(tmp_path, runner, unit_file=unit)
    assert "write-unit" not in runner.events
    assert runner.unit_at_start == [b"unit of 1.0.0\n"]


def test_the_old_unit_is_back_before_the_previous_version_restarts(tmp_path: Path) -> None:
    runner = Scripted(
        [_done(0, {"status": "migrated", "backup": "/b/x"}), _done(0, {"status": "restored"})],
        healthy_answer=False,
    )
    unit = tmp_path / "opt" / "silene" / "1.1.0" / "systemd" / "silene.service"
    report = _upgrade(tmp_path, runner, unit_file=unit)
    assert report.status == "rollback_failed"  # healthy_answer is False for both
    assert runner.unit_at_start == [b"unit of 1.1.0\n", b"unit of 1.0.0\n"]


class StartFails(Scripted):
    """``systemctl start`` of the new version fails (Type=exec: exec refused)."""

    def service(self, action: str) -> None:
        super().service(action)
        if action == "start" and self.unit == b"unit of 1.1.0\n":
            raise subprocess.CalledProcessError(1, ["systemctl", "start", "silene.service"])


def test_a_new_version_that_does_not_start_is_rolled_back(tmp_path: Path) -> None:
    runner = StartFails(
        [_done(0, {"status": "migrated", "backup": "/b/x"}), _done(0, {"status": "restored"})]
    )
    unit = tmp_path / "opt" / "silene" / "1.1.0" / "systemd" / "silene.service"
    report = _upgrade(tmp_path, runner, unit_file=unit)
    assert report.exit_code == install.EXIT_ROLLED_BACK and report.serving == "1.0.0"
    assert report.detail["reason"] == "start_failed"
    assert runner.events == [
        "stop",
        "update migrate",
        "write-unit",
        "start",
        "stop",
        "update restore --rollback",
        "write-unit",
        "start",
    ]
    assert runner.unit_at_start[-1] == b"unit of 1.0.0\n"


def test_system_runner_swaps_the_unit_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(install.subprocess, "run", lambda argv, **kw: calls.append(list(argv)))
    units = tmp_path / "units"
    units.mkdir()
    path = units / "silene.service"
    path.write_bytes(b"old\n")
    runner = install.SystemRunner(unit="silene.service", home=tmp_path, unit_path=path)
    assert runner.read_unit() == b"old\n"
    runner.write_unit(b"new\n")
    assert path.read_bytes() == b"new\n" and oct(path.stat().st_mode & 0o777) == "0o644"
    assert calls[-1][1:] == ["daemon-reload"]
    assert [p.name for p in units.iterdir()] == ["silene.service"]  # no staging left


def test_cli_apply_passes_the_unit_and_the_contract_says_so(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from app import cli

    seen: dict[str, Any] = {}

    def fake(installation: Any, new: str, runner: Any, **kwargs: Any) -> install.Report:
        seen.update(kwargs, runner=runner)
        return install.Report("updated", 0, "1.0.0", "1.1.0", serving="1.1.0")

    monkeypatch.setattr(install, "upgrade", fake)
    args = cli.build_parser().parse_args(
        [
            "update",
            "apply",
            "--new",
            "1.1.0",
            "--home",
            str(tmp_path),
            "--unit-file",
            "/opt/silene/1.1.0/systemd/silene.service",
        ]
    )
    assert cli.cmd_update_apply(args) == 0
    assert seen["unit_file"] == Path("/opt/silene/1.1.0/systemd/silene.service")
    assert seen["runner"].unit_path == Path("/etc/systemd/system/silene.service")
    apply = cli.update_capabilities()["commands"]["apply"]  # type: ignore[index]
    assert "--unit-file" in apply["arguments"] and "--unit-path" in apply["arguments"]
    assert cli.UPDATE_CONTRACT_VERSION == 3  # 3: restore journalled, no marker (I-33)


# ---------------------------------------------------------------------------
# The health check reaches a Silene that checks Host
# ---------------------------------------------------------------------------


def _edge(network: NetworkConfig, peer: str, seen: list[str]) -> Any:
    """A transport that answers as the edge middleware would, from ``peer``."""

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["host"])
        admitted = network.admits_host(request.headers["host"], peer, request.headers.keys())
        return httpx.Response(200 if admitted else 400)

    return httpx.MockTransport(handler)


_REAL_CLIENT = httpx.Client


def _runner(monkeypatch: pytest.MonkeyPatch, transport: Any, **kwargs: Any) -> install.SystemRunner:
    monkeypatch.setattr(
        install.httpx, "Client", lambda **kw: _REAL_CLIENT(transport=transport, **kw)
    )
    return install.SystemRunner(unit="u", home=Path("/x"), sleep=lambda _s: None, **kwargs)


def test_health_check_sends_the_public_host_to_a_non_loopback_listener(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    network = NetworkConfig(public_base_url="https://collections.example.org")
    config = tmp_path / "silene.yaml"
    config.write_text(yaml.safe_dump({"network": {"public_base_url": network.public_base_url}}))
    host = install.health_host_header(config)
    assert host == "collections.example.org"
    seen: list[str] = []
    url = "http://192.0.2.10:8000/v1/livez"
    with_host = _runner(monkeypatch, _edge(network, "192.0.2.10", seen), health_host=host)
    assert with_host.healthy(url, timeout=0)
    without = _runner(monkeypatch, _edge(network, "192.0.2.10", seen))
    assert not without.healthy(url, timeout=0)  # what the review found: 400 invalid_host
    # Over the loopback, the loopback exception (I-17) admits it: Host left alone.
    loop = _runner(monkeypatch, _edge(network, "127.0.0.1", seen), health_host=host)
    assert loop.healthy(URL, timeout=0)
    assert seen == ["collections.example.org", "192.0.2.10:8000", "127.0.0.1:8000"]


def test_health_check_over_ipv6_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    network = NetworkConfig(public_base_url="https://collections.example.org")
    seen: list[str] = []
    runner = _runner(monkeypatch, _edge(network, "::1", seen), health_host="x.example")
    assert runner.healthy("http://[::1]:8000/v1/livez", timeout=0)
    assert seen == ["[::1]:8000"]


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (
            {"network": {"public_base_url": "http://collections.example.org:8080/"}},
            "collections.example.org:8080",
        ),
        ({"network": {"public_base_url": "https://[2001:db8::1]"}}, "[2001:db8::1]"),
        ({"network": {"allowed_hosts": ["*.example.org", "silene.lan"]}}, "silene.lan"),
        ({"network": {"public_base_url": None}}, None),
        ({"proxy": {"trusted": ["x"]}}, None),  # a leftover block: no Host, never a crash
        ("not: [valid", None),
    ],
)
def test_health_host_header_from_the_raw_config(
    tmp_path: Path, config: Any, expected: str | None
) -> None:
    path = tmp_path / "silene.yaml"
    path.write_text(config if isinstance(config, str) else yaml.safe_dump(config))
    assert install.health_host_header(path) == expected
    assert install.health_host_header(tmp_path / "missing.yaml") is None


def test_health_check_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise ValueError("not an httpx error")

    runner = _runner(monkeypatch, httpx.MockTransport(handler))
    assert runner.healthy(URL, timeout=0) is False
    assert runner.healthy("http://[::1:8000/v1/livez", timeout=0) is False  # invalid URL


# ---------------------------------------------------------------------------
# update restore / migrate on a configuration that no longer validates
# ---------------------------------------------------------------------------


def _cli(home: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env["SILENE_HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
        env=env,
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_restore_and_migrate_work_with_a_leftover_proxy_block(home: Path) -> None:
    custom = home / "elsewhere" / "state.sqlite3"
    custom.parent.mkdir()
    _state(home, {"storage": {"sqlite_path": str(custom)}})
    layout = backup.Layout(home, _layout(home).config, custom, _layout(home).mirror_db)
    SQLiteStore(custom).initialize()
    archive = backup.create(layout, label="t")
    # The block renamed by I-16: the full model refuses it, the paths do not need it.
    layout.config.write_text(
        yaml.safe_dump({"storage": {"sqlite_path": str(custom)}, "proxy": {"trusted": []}})
    )
    assert backup.Layout.current().state_db == custom
    migrated = _cli(home, "update", "migrate", "--json")
    assert migrated.returncode == 0, migrated.stderr
    assert json.loads(migrated.stdout.splitlines()[-1])["status"] == "up_to_date"
    restored = _cli(home, "update", "restore", "--backup", str(archive), "--json")
    assert restored.returncode == 0, restored.stderr
    assert json.loads(restored.stdout)["status"] == "restored"


def test_an_unreadable_config_is_a_json_error(home: Path) -> None:
    _layout(home).config.write_text("storage: [unclosed\n")
    for command in (
        ["update", "migrate", "--json"],
        ["update", "restore", "--backup", "x", "--json"],
    ):
        result = _cli(home, *command)
        assert result.returncode == 4, (result.stdout, result.stderr)
        assert "Traceback" not in result.stderr
        assert json.loads(result.stdout)["code"] == "update_config_unreadable"
    _layout(home).config.write_text("- a list\n")
    result = _cli(home, "update", "migrate", "--json")
    assert json.loads(result.stdout)["code"] == "update_config_unreadable"


def test_raw_storage_path_falls_back_to_the_default(home: Path) -> None:
    _layout(home).config.write_text(yaml.safe_dump({"storage": "nonsense"}))
    assert backup.Layout.current().state_db == home / "data" / "silene_state.sqlite3"


# ---------------------------------------------------------------------------
# update restore: one journalled switch, the suspension in it (I-19, I-33)
# ---------------------------------------------------------------------------

SERVING = {"publication": {"status": "public", "revision": 4}}


def _active(home: Path) -> dict[str, Any]:
    """The configuration in force: the active revision, else the file of before them."""
    from app.config.revisions import RevisionStore

    store = RevisionStore(home)
    number = store.active_number()
    if number is None:
        loaded = yaml.safe_load(store.legacy_path.read_text())
        assert isinstance(loaded, dict)
        return loaded
    return store.load_data(number)


def test_the_suspension_is_a_revision_written_in_the_switch(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    _state(home, SERVING)
    archive = backup.create(_layout(home), label="t")
    args = argparse.Namespace(backup=str(archive), json=True, rollback=False)
    assert cli.cmd_update_restore(args) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "restored" and out["publication"] == "suspended"
    pub = _active(home)["publication"]
    assert pub["status"] == "suspended" and pub["resume_status"] == "public"
    assert pub["suspension_reason"] == f"restored_from_backup: {archive.name}"
    assert pub["revision"] == 5  # never goes back (I-32)
    assert not (home / "data" / "restore_pending.json").exists()
    assert not restore.Paths(home).pending.exists()


def test_an_invalid_archive_changes_nothing(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from app import cli

    _state(home, SERVING)
    before = _layout(home).config.read_bytes()
    bogus = home / "bogus.silene-backup"
    bogus.write_bytes(b"not a zip")
    code = cli.cmd_update_restore(argparse.Namespace(backup=str(bogus), json=True, rollback=False))
    assert code == cli.EXIT_UPDATE_REFUSED
    assert json.loads(capsys.readouterr().out)["code"] == "backup_invalid"
    assert _layout(home).config.read_bytes() == before
    assert not restore.Paths(home).pending.exists()


def test_a_staging_error_changes_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    _state(home, SERVING)
    archive = backup.create(_layout(home), label="t")
    before = _layout(home).config.read_bytes()

    def full_disk(*_a: Any, **_k: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(restore, "_copy_member", full_disk)
    code = cli.cmd_update_restore(
        argparse.Namespace(backup=str(archive), json=True, rollback=False)
    )
    assert code == cli.EXIT_UPDATE_REFUSED
    out = json.loads(capsys.readouterr().out)
    assert out["code"] == "restore_staging_failed" and "nothing" in out["message"]
    assert _layout(home).config.read_bytes() == before
    paths = restore.Paths(home)
    assert not paths.pending.exists() and not paths.journal.exists()
    assert not [p for p in paths.root.iterdir() if p.name.startswith((".staging-", "staged-"))]


def test_a_switch_that_keeps_failing_keeps_the_previous_state(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    _state(home, SERVING)
    archive = backup.create(_layout(home), label="t")
    before = _layout(home).config.read_bytes()

    def fail(step: str) -> None:
        if step == "in":
            raise OSError(5, "EIO")

    monkeypatch.setattr(restore, "_checkpoint", fail)
    code = cli.cmd_update_restore(
        argparse.Namespace(backup=str(archive), json=True, rollback=False)
    )
    assert code == cli.EXIT_UPDATE_RESTORE_FAILED
    out = json.loads(capsys.readouterr().out)
    assert out["code"] == "restore_failed" and "previous state is kept" in out["message"]
    assert _layout(home).config.read_bytes() == before
    paths = restore.Paths(home)
    assert paths.failed.exists() and not paths.journal.exists() and not paths.pending.exists()
    assert json.loads(paths.failed.read_text())["attempts"] == 2


def test_rollback_restore_writes_no_revision(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import cli

    _state(home, SERVING)
    archive = backup.create(_layout(home), label="t")
    code = cli.cmd_update_restore(argparse.Namespace(backup=str(archive), json=True, rollback=True))
    assert code == 0, capsys.readouterr()
    assert json.loads(capsys.readouterr().out)["publication"] == "unchanged"
    assert yaml.safe_load(_layout(home).config.read_text())["publication"] == SERVING["publication"]
