"""Lot L7-a: Linux server archive (decision D-6, I-12, TST-23).

The archive itself is built and installed by the ``server-archive``
workflow (containers without network, then a real systemd). These tests
pin the guarantees that the scripts and the unit must keep: a hardened
unit, an installer that asks before changing anything and never uses the
network, an uninstaller that keeps the data, a pinned and checked runtime.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "server-archive"
PAYLOAD = ARCHIVE / "payload"
SCRIPTS = [
    ARCHIVE / "build.sh",
    ARCHIVE / "test-install.sh",
    ARCHIVE / "test-systemd.sh",
    PAYLOAD / "install.sh",
    PAYLOAD / "uninstall.sh",
    PAYLOAD / "bin" / "silene",
]


def _unit() -> dict[str, list[str]]:
    directives: dict[str, list[str]] = {}
    for line in (PAYLOAD / "systemd" / "silene.service").read_text().splitlines():
        if "=" in line and not line.startswith(("#", "[")):
            key, value = line.split("=", 1)
            directives.setdefault(key, []).append(value)
    return directives


def test_unit_is_hardened_and_runs_as_silene() -> None:
    unit = _unit()
    expected = {
        "User": "silene",
        "Group": "silene",
        "ProtectSystem": "strict",
        "ReadWritePaths": "/var/lib/silene",
        "NoNewPrivileges": "yes",
        "PrivateTmp": "yes",
        "ProtectHome": "yes",
        "PrivateDevices": "yes",
        "CapabilityBoundingSet": "",
        "Restart": "on-failure",
        "UMask": "0077",
    }
    for key, value in expected.items():
        assert unit.get(key) == [value], key
    assert any("SILENE_HOME=/var/lib/silene" in env for env in unit["Environment"])
    assert unit["ExecStart"][0].startswith("/opt/silene/current/bin/silene run ")
    assert unit["EnvironmentFile"] == ["-/etc/silene/silene.env"]


def test_default_settings_listen_on_loopback_in_production() -> None:
    settings = dict(
        line.split("=", 1)
        for line in (PAYLOAD / "share" / "silene.env").read_text().splitlines()
        if line and not line.startswith("#")
    )
    assert settings["SILENE_LISTEN_HOST"] == "127.0.0.1"
    assert settings["SILENE_HOME"] == "/var/lib/silene"
    assert settings["SILENE_ENV"] == "production"


def test_install_asks_first_refuses_without_root_and_stays_offline() -> None:
    script = (PAYLOAD / "install.sh").read_text()
    assert "--yes" in script and "Proceed? [y/N]" in script
    assert "rerun with --yes" in script  # no terminal: refuse, never assume yes
    assert 'die "run as root' in script
    assert "--dry-run" in script
    code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
    for tool in ("curl", "wget", "pip ", "apt-get", "dnf ", "yum ", "git "):
        assert tool not in code, tool
    # The confirmation comes before the first change of every flow.
    for flow in ("do_install", "do_assisted_upgrade", "do_offline_upgrade", "do_rollback"):
        body = script.split(f"{flow}() {{", 1)[1].split("\n}\n", 1)[0]
        first_change = min(
            body.index(step)
            for step in ("verify_payload", "ensure_account", "systemctl stop", "restore_data")
            if step in body
        )
        assert body.index("confirm") < first_change, flow


def test_install_runs_checks_as_silene_and_switches_atomically() -> None:
    script = (PAYLOAD / "install.sh").read_text()
    assert "silene_cli selfcheck" in script
    assert "silene_cli migrate" in script
    assert "runuser -u" in script
    assert 'mv -fT "$PREFIX/.$1.new" "$PREFIX/$1"' in script  # rename(2) over the link
    assert "update apply" in script  # assisted update of L7-b when available


def test_uninstall_keeps_data_unless_purge() -> None:
    script = (PAYLOAD / "uninstall.sh").read_text()
    purge_branch = script.split('if [ "$PURGE" = 1 ]; then\n    rm -rf', 1)
    assert len(purge_branch) == 2
    before_purge = purge_branch[0]
    assert '"$DATA_DIR"' not in before_purge.split('rm -rf -- "$PREFIX"', 1)[1]
    assert "userdel" not in before_purge


def test_launcher_runs_only_the_bundled_python() -> None:
    launcher = (PAYLOAD / "bin" / "silene").read_text()
    assert 'exec "$root/python/bin/python3" -I -B -m app.cli "$@"' in launcher
    assert "python3 " not in launcher.replace('/python/bin/python3" ', "")


def test_runtime_is_pinned_and_checked() -> None:
    lock = dict(
        line.split("=", 1)
        for line in (ARCHIVE / "runtime.lock").read_text().splitlines()
        if line and not line.startswith("#")
    )
    assert re.fullmatch(r"\d{8}", lock["PBS_RELEASE"])
    assert re.fullmatch(r"3\.\d+\.\d+", lock["PBS_PYTHON"])
    for arch in ("x86_64", "aarch64"):
        assert re.fullmatch(r"[0-9a-f]{64}", lock[f"PBS_SHA256_{arch}"]), arch
    build = (ARCHIVE / "build.sh").read_text()
    assert "sha256sum --quiet -c" in build
    assert "--require-hashes" in build and "--only-binary=:all:" in build
    assert "install_only_stripped" in build
    assert "--sort=name" in build and "gzip -n" in build


def test_workflow_tests_offline_and_never_publishes() -> None:
    text = (ROOT / ".github" / "workflows" / "server-archive.yml").read_text()
    workflow = yaml.safe_load(text)
    assert workflow["permissions"] == {"contents": "read"}
    assert "--network none" in text
    images = workflow["jobs"]["containers"]["strategy"]["matrix"]["image"]
    assert images == ["ubuntu:22.04", "ubuntu:24.04", "debian:12", "rockylinux:9"]
    assert "test-systemd.sh" in text
    for word in ("gh release", "action-gh-release", "docker push", "packages: write"):
        assert word not in text


def test_scripts_are_executable() -> None:
    for script in SCRIPTS:
        assert os.access(script, os.X_OK), script


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_scripts_pass_shellcheck() -> None:
    result = subprocess.run(
        ["shellcheck", *map(str, SCRIPTS)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout


@pytest.mark.skipif(platform.system() != "Linux", reason="the installer targets Linux")
def test_dry_run_changes_nothing(tmp_path: Path) -> None:
    src = tmp_path / "silene-server-9.9.9-linux-test"
    (src / "share").mkdir(parents=True)
    shutil.copy(PAYLOAD / "install.sh", src / "install.sh")
    shutil.copy(PAYLOAD / "share" / "silene.env", src / "share" / "silene.env")
    (src / "BUILDINFO").write_text(f"SILENE_VERSION=9.9.9\nSILENE_ARCH={platform.machine()}\n")
    result = subprocess.run(
        ["bash", str(src / "install.sh"), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode == 0, result.stderr
    assert "planned changes" in result.stdout
    assert "Dry run: nothing was changed." in result.stdout
    assert not Path("/opt/silene/9.9.9").exists()
