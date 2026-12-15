"""Lot L6-g: the server uninstaller offers ``silene backup create`` (INS-09, OPS-04).

``uninstall.sh --backup-to DIR`` exports a backup before removing
anything, and ``--purge`` needs a choice (``--backup-to DIR`` or
``--no-backup``) instead of printing a ``tar`` command. The script runs
here on a copy whose paths point into a temporary directory, with a
stand-in ``bin/silene``; the real one runs in the ``server-archive``
workflow (``test-install.sh``, ``test-systemd.sh``: export, purge,
reinstall, restore).
"""

from __future__ import annotations

import os
import platform
import pwd
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
UNINSTALL = ROOT / "scripts" / "server-archive" / "payload" / "uninstall.sh"

needs_root = pytest.mark.skipif(
    platform.system() != "Linux" or os.geteuid() != 0,
    reason="the uninstaller runs as root on Linux (runuser)",
)

BACKUP_NAME = "manual-20261215T120000Z-uninstall.silene-backup"


@dataclass
class Host:
    script: Path
    prefix: Path
    data: Path
    conf: Path

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.script), *args],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
        )


def _host(tmp_path: Path, *, backup_fails: bool = False) -> Host:
    """An installed Silene under ``tmp_path``: program, data, settings."""
    prefix, data, conf = tmp_path / "opt", tmp_path / "var-lib", tmp_path / "etc"
    text = UNINSTALL.read_text()
    user = pwd.getpwuid(os.geteuid()).pw_name
    for old, new in {
        "PREFIX=/opt/silene\n": f"PREFIX={prefix}\n",
        "DATA_DIR=/var/lib/silene\n": f"DATA_DIR={data}\n",
        "CONF_DIR=/etc/silene\n": f"CONF_DIR={conf}\n",
        "UNIT_PATH=/etc/systemd/system/$UNIT\n": f"UNIT_PATH={tmp_path}/unit/$UNIT\n",
        "SERVICE_USER=silene\n": f"SERVICE_USER={user}\n",
        "have_systemd() {": "have_systemd() { return 1; }\n_unused() {",
        'userdel "$SERVICE_USER"': 'echo userdel "$SERVICE_USER"',
        'groupdel "$SERVICE_USER"': 'echo groupdel "$SERVICE_USER"',
    }.items():
        assert old in text, old
        text = text.replace(old, new)
    script = tmp_path / "uninstall.sh"
    script.write_text(text)
    program = prefix / "1.0.0" / "bin" / "silene"
    program.parent.mkdir(parents=True)
    if backup_fails:
        program.write_text("#!/bin/sh\necho 'No room for the backup' >&2\nexit 2\n")
    else:
        program.write_text(
            "#!/bin/sh\n"
            '[ "$1 $2" = "backup create" ] || exit 9\n'
            "mkdir -p backups\n"
            f"echo archive > backups/{BACKUP_NAME}\n"
            f'echo \'{{"status": "created", "name": "{BACKUP_NAME}", "label": "uninstall"}}\'\n'
        )
    program.chmod(0o755)
    (prefix / "current").symlink_to("1.0.0")
    (data / "data").mkdir(parents=True)
    (data / "data" / "bootstrap_admin.key").write_text("key")
    conf.mkdir()
    (conf / "silene.env").write_text("SILENE_HOME=/var/lib/silene\n")
    return Host(script, prefix, data, conf)


def test_the_purge_offers_a_backup_not_a_tar_command() -> None:
    text = UNINSTALL.read_text()
    assert "tar -C" not in text and "silene-data.tar.gz" not in text
    assert '"$cli" backup create --label uninstall --json' in text
    for option in ("--backup-to DIR", "--no-backup"):
        assert option in text


def test_dry_run_says_a_choice_is_needed(tmp_path: Path) -> None:
    host = _host(tmp_path)
    result = host.run("--dry-run", "--purge")
    assert result.returncode == 0, result.stderr
    assert "no backup chosen: add --backup-to DIR" in result.stdout
    planned = host.run("--dry-run", "--purge", "--backup-to", str(tmp_path / "export"))
    assert "export a backup first (silene backup create)" in planned.stdout
    assert not (tmp_path / "export").exists() and host.prefix.exists()


@needs_root
def test_purge_without_a_choice_is_refused(tmp_path: Path) -> None:
    host = _host(tmp_path)
    result = host.run("--yes", "--purge")
    assert result.returncode == 1
    assert "--backup-to DIR" in result.stderr and "--no-backup" in result.stderr
    assert host.prefix.exists() and host.data.exists() and host.conf.exists()


@needs_root
def test_uninstall_with_export_keeps_the_data(tmp_path: Path) -> None:
    host = _host(tmp_path)
    export = tmp_path / "export"
    result = host.run("--yes", "--backup-to", str(export))
    assert result.returncode == 0, result.stderr
    exported = export / BACKUP_NAME
    assert f"Backup exported: {exported}" in result.stdout
    assert exported.read_text() == "archive\n"
    assert oct(exported.stat().st_mode & 0o777) == "0o600"
    assert oct(export.stat().st_mode & 0o777) == "0o700"
    assert not host.prefix.exists()
    assert (host.data / "data" / "bootstrap_admin.key").exists() and host.conf.exists()


@needs_root
def test_purge_with_export(tmp_path: Path) -> None:
    host = _host(tmp_path)
    export = tmp_path / "export"
    result = host.run("--yes", "--purge", f"--backup-to={export}")
    assert result.returncode == 0, result.stderr
    assert (export / BACKUP_NAME).exists()
    for path in (host.prefix, host.data, host.conf):
        assert not path.exists(), path
    assert "Silene removed, data deleted." in result.stdout


@needs_root
def test_purge_without_backup_when_asked(tmp_path: Path) -> None:
    host = _host(tmp_path)
    result = host.run("--yes", "--purge", "--no-backup")
    assert result.returncode == 0, result.stderr
    assert "no backup exported (--no-backup)" in result.stdout
    assert not host.data.exists()


@needs_root
def test_a_failed_backup_removes_nothing(tmp_path: Path) -> None:
    host = _host(tmp_path, backup_fails=True)
    result = host.run("--yes", "--purge", "--backup-to", str(tmp_path / "export"))
    assert result.returncode == 1
    assert "the backup failed" in result.stderr and "nothing was removed" in result.stderr
    assert host.prefix.exists() and host.data.exists() and host.conf.exists()


@needs_root
@pytest.mark.parametrize(
    ("place", "args"),
    [
        ("data", ("--purge", "--backup-to")),
        ("prefix", ("--backup-to",)),
        ("conf", ("--backup-to",)),
    ],
)
def test_the_export_must_outlive_the_uninstall(
    tmp_path: Path, place: str, args: tuple[str, ...]
) -> None:
    host = _host(tmp_path)
    inside = getattr(host, place) / "export"
    result = host.run("--yes", *args, str(inside))
    assert result.returncode == 1
    assert "is inside what Silene uses" in result.stderr
    assert host.prefix.exists() and host.data.exists() and not inside.exists()


@needs_root
def test_backup_to_and_no_backup_exclude_each_other(tmp_path: Path) -> None:
    host = _host(tmp_path)
    result = host.run("--yes", "--purge", "--no-backup", "--backup-to", str(tmp_path / "x"))
    assert result.returncode == 1 and "exclude each other" in result.stderr
    assert host.data.exists()
