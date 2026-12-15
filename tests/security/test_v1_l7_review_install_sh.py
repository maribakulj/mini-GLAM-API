"""Review of L7: install.sh, run for real with its privileged steps stubbed.

``install.sh`` defines its functions and runs ``main`` only when it is
executed, so these tests source it, replace what needs root or systemd
(``as_silene`` runs the command as the test user, ``systemctl`` is never
called) and drive the real functions: what ``--rollback`` puts back, the
restore marker of a raw copy (I-19), the reading of ``update apply``'s
exit code, the health URL, the order of the assisted upgrade.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
INSTALL = ROOT / "scripts" / "server-archive" / "payload" / "install.sh"

pytestmark = pytest.mark.skipif(platform.system() != "Linux", reason="the installer targets Linux")

STUBS = """
as_silene() { (cd "$DATA_DIR" && env -i "PATH=$SYS_PATH" LANG=C.UTF-8 "$@"); }
install_unit() { echo "install_unit" >>"$TRACE"; }
relabel() { :; }
have_systemd() { return 1; }
"""


def _sh(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    """Source install.sh under ``tmp_path`` (prefix, data, backups) and run ``body``."""
    program = f"""
source "$1"
PREFIX=$2/opt/silene
DATA_DIR=$2/var/lib/silene
CONF_DIR=$2/etc/silene
ENV_FILE=$CONF_DIR/silene.env
UNIT_PATH=$2/etc/systemd/system/$UNIT
BACKUP_DIR=$DATA_DIR/backups
SYS_PATH=/usr/local/bin:/usr/bin:/bin
TRACE=$2/trace
ASSUME_YES=1 DRY_RUN=0 ENABLE=0 WAS_ACTIVE=0 ARCH=test
{STUBS}
{body}
"""
    return subprocess.run(
        ["bash", "-c", program, "test", str(INSTALL), str(tmp_path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
        stdin=subprocess.DEVNULL,
    )


def _version(tmp_path: Path, version: str, silene: str | None = None) -> Path:
    """``/opt/silene/<version>`` with the bundled python3 and a ``bin/silene``."""
    tree = tmp_path / "opt" / "silene" / version
    (tree / "python" / "bin").mkdir(parents=True, exist_ok=True)
    (tree / "bin").mkdir(exist_ok=True)
    python = tree / "python" / "bin" / "python3"
    if not python.exists():
        os.symlink(sys.executable, python)
    if silene is not None:
        launcher = tree / "bin" / "silene"
        launcher.write_text(f"#!/bin/sh\n{silene}\n")
        launcher.chmod(0o755)
    return tree


def _real_cli(tmp_path: Path) -> str:
    """A ``bin/silene`` running this tree's CLI on the test data directory."""
    data = tmp_path / "var" / "lib" / "silene"
    return f'export SILENE_HOME="{data}"\ncd "{ROOT}" && exec "{sys.executable}" -B -m app.cli "$@"'


def _installed(tmp_path: Path, previous: str = "1.0.0", current: str = "1.1.0") -> Path:
    _version(tmp_path, previous)
    _version(tmp_path, current)
    prefix = tmp_path / "opt" / "silene"
    os.symlink(current, prefix / "current")
    os.symlink(previous, prefix / "previous")
    backups = tmp_path / "var" / "lib" / "silene" / "backups"
    backups.mkdir(parents=True)
    return backups


def _copy(backups: Path, stamp: str, marker: str = "old") -> Path:
    copy = backups / f"pre-upgrade-{stamp}-1.0.0-to-1.1.0"
    (copy / "data").mkdir(parents=True)
    (copy / "data" / "what").write_text(marker)
    return copy


def _report(backups: Path, stamp: str, backup: str | None) -> Path:
    report = backups / f"upgrade-{stamp}-1.0.0-to-1.1.0.json"
    report.write_text(json.dumps({"status": "updated", "backup": backup}) + "\n")
    return report


def _pick(tmp_path: Path) -> tuple[str, str]:
    result = _sh(tmp_path, 'pick_rollback 1.0.0 1.1.0; printf "%s|%s\\n" "$RB_KIND" "$RB_PATH"')
    assert result.returncode == 0, result.stderr
    kind, path = result.stdout.strip().split("|", 1)
    return kind, path


# ---------------------------------------------------------------------------
# --rollback puts back what the most recent upgrade between the two took
# ---------------------------------------------------------------------------


def test_a_newer_report_without_backup_restores_nothing(tmp_path: Path) -> None:
    # The review's case: an old offline copy, then an assisted upgrade
    # that migrated nothing. Putting the copy back would lose everything
    # done since it was taken.
    backups = _installed(tmp_path)
    _copy(backups, "20260101T000000Z")
    _report(backups, "20261201T000000Z", None)
    assert _pick(tmp_path) == ("none", "")


def test_a_newer_report_with_a_backup_wins_over_an_older_copy(tmp_path: Path) -> None:
    backups = _installed(tmp_path)
    _copy(backups, "20260101T000000Z")
    _report(backups, "20261201T000000Z", "/b/auto-x.silene-backup")
    assert _pick(tmp_path) == ("backup", "/b/auto-x.silene-backup")


def test_a_newer_copy_wins_over_an_older_report(tmp_path: Path) -> None:
    backups = _installed(tmp_path)
    _report(backups, "20260101T000000Z", "/b/auto-x.silene-backup")
    copy = _copy(backups, "20261201T000000Z")
    assert _pick(tmp_path) == ("copy", str(copy))


def test_only_a_copy_or_only_a_report_or_nothing(tmp_path: Path) -> None:
    backups = _installed(tmp_path)
    assert _pick(tmp_path) == ("none", "")
    copy = _copy(backups, "20260101T000000Z")
    assert _pick(tmp_path) == ("copy", str(copy))
    copy.rename(backups / "elsewhere")
    _report(backups, "20260101T000000Z", "/b/auto-x.silene-backup")
    assert _pick(tmp_path) == ("backup", "/b/auto-x.silene-backup")


def test_the_reviewer_simulation(tmp_path: Path) -> None:
    # rb/sim.sh of the review: copy 20260101, report 20261201 with a null
    # backup -> the old copy went back. Now: nothing.
    backups = _installed(tmp_path)
    _copy(backups, "20260101T101010Z")
    _report(backups, "20261201T101010Z", None)
    result = _sh(
        tmp_path,
        "CURRENT=1.1.0; VERSION=1.1.0\n"
        'silene_cli() { echo "silene_cli $*" >>"$TRACE"; }\n'
        "do_rollback",
    )
    assert result.returncode == 0, result.stderr
    assert "nothing to put back" in result.stdout
    assert not (tmp_path / "var" / "lib" / "silene" / "data").exists()
    assert os.readlink(tmp_path / "opt" / "silene" / "current") == "1.0.0"


# ---------------------------------------------------------------------------
# A raw copy put back leaves the publication suspended (I-19, I-33)
# ---------------------------------------------------------------------------


def test_rollback_from_a_copy_suspends_the_publication(tmp_path: Path) -> None:
    backups = _installed(tmp_path)
    _version(tmp_path, "1.0.0", _real_cli(tmp_path))
    data = tmp_path / "var" / "lib" / "silene"
    (data / "data").mkdir()
    (data / "data" / "what").write_text("new")
    copy = _copy(backups, "20261201T101010Z", "old")
    (copy / "config").mkdir()
    (copy / "config" / "silene.yaml").write_text(
        yaml.safe_dump({"publication": {"status": "public", "revision": 7}})
    )
    result = _sh(
        tmp_path,
        "CURRENT=1.1.0; VERSION=1.1.0\n"
        'silene_cli() { echo "silene_cli $*" >>"$TRACE"; }\n'
        "do_rollback",
    )
    assert result.returncode == 0, result.stderr
    assert "leave the publication suspended" in result.stdout
    assert (data / "data" / "what").read_text() == "old"
    # A configuration written by the restore itself, no marker (I-33).
    assert not (data / "data" / "restore_pending.json").exists()
    pub = yaml.safe_load((data / "config" / "silene.yaml").read_text())["publication"]
    assert pub["status"] == "suspended" and pub["resume_status"] == "public"
    assert pub["suspension_reason"] == f"restored_from_backup: {copy.name}"
    assert pub["revision"] == 8
    # The data in service before the rollback is kept aside, unchanged.
    (aside,) = backups.glob("rolled-back-*-1.1.0")
    assert (aside / "data" / "what").read_text() == "new"


def test_a_suspension_that_cannot_be_written_stops_the_rollback(tmp_path: Path) -> None:
    backups = _installed(tmp_path)
    caps = json.dumps(_capabilities())
    _version(
        tmp_path,
        "1.0.0",
        f"[ \"$2\" = capabilities ] && {{ echo '{caps}'; exit 0; }}\n"
        'echo \'{"status": "failed", "code": "update_service_running"}\'; exit 4',
    )
    _copy(backups, "20261201T101010Z")
    result = _sh(
        tmp_path,
        "CURRENT=1.1.0; VERSION=1.1.0\n"
        'silene_cli() { echo "silene_cli $*" >>"$TRACE"; }\n'
        "do_rollback",
    )
    assert result.returncode == 1
    assert "the restore could not be recorded" in result.stderr
    # Not switched, not started: a human decides.
    assert os.readlink(tmp_path / "opt" / "silene" / "current") == "1.1.0"
    trace = tmp_path / "trace"
    assert not trace.exists() or "selfcheck" not in trace.read_text()


def test_a_previous_version_that_cannot_suspend_is_said_before_confirming(
    tmp_path: Path,
) -> None:
    backups = _installed(tmp_path)
    _version(tmp_path, "1.0.0", "echo 'usage: silene update {migrate,restore}' >&2; exit 2")
    _copy(backups, "20261201T101010Z")
    result = _sh(tmp_path, "CURRENT=1.1.0; VERSION=1.1.0; DRY_RUN=1\ndo_rollback")
    assert result.returncode == 0, result.stderr
    assert "the publication is NOT suspended" in result.stdout
    assert "Dry run: nothing was changed." in result.stdout


def _capabilities() -> dict[str, object]:
    from app.cli import update_capabilities

    return update_capabilities()


# ---------------------------------------------------------------------------
# The exit code of update apply and its report must agree
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rc", "status", "expected"),
    [
        (0, "updated", ""),
        (1, "migration_failed", "the data was restored and 1.0.0 is in service"),
        (2, "rolled_back", "did not answer on http://u; the data was restored"),
        (3, "rollback_failed", "the automatic rollback too"),
        (3, "", "the automatic rollback too"),
        (4, "failed", "refused the upgrade; nothing was changed"),
        # A Python that died: exit 1 with a traceback, no report.
        (1, "", "ended with exit code 1 and status 'none'"),
        # Killed (OOM, SIGKILL): 137.
        (137, "", "ended with exit code 137"),
        # argparse refusing an argument exits 2: not a rollback.
        (2, "", "ended with exit code 2 and status 'none'"),
        (0, "", "ended with exit code 0 and status 'none'"),
        (4, "updated", "ended with exit code 4 and status 'updated'"),
        (1, "rolled_back", "ended with exit code 1"),
    ],
)
def test_apply_exit_codes_are_read_with_the_report(
    tmp_path: Path, rc: int, status: str, expected: str
) -> None:
    result = _sh(tmp_path, f'CURRENT=1.0.0; VERSION=1.1.0\napply_failure {rc} "{status}" http://u')
    assert result.returncode == 0, result.stderr
    if expected:
        assert expected in result.stdout
    else:
        assert result.stdout == ""


def test_report_status_reads_the_last_json_line(tmp_path: Path) -> None:
    for text, status in {
        '{"status": "updated"}': "updated",
        '{"status": "backup_taken"}\n{"status": "rolled_back"}': "rolled_back",
        "Traceback (most recent call last):": "",
        "": "",
        "[1, 2]": "",
    }.items():
        (tmp_path / "report").write_text(text)
        result = _sh(tmp_path, f'report_status "{sys.executable}" "$(cat "$2/report")"')
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == status, text


# ---------------------------------------------------------------------------
# The health URL
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "url"),
    [
        ("", "http://127.0.0.1:8000/v1/livez"),
        ("0.0.0.0", "http://127.0.0.1:8000/v1/livez"),
        ("::", "http://[::1]:8000/v1/livez"),
        ("[::]", "http://[::1]:8000/v1/livez"),
        ("::1", "http://[::1]:8000/v1/livez"),
        ("[::1]", "http://[::1]:8000/v1/livez"),
        ("2001:db8::1", "http://[2001:db8::1]:8000/v1/livez"),
        ("192.0.2.10", "http://192.0.2.10:8000/v1/livez"),
    ],
)
def test_livez_url(tmp_path: Path, host: str, url: str) -> None:
    conf = tmp_path / "etc" / "silene"
    conf.mkdir(parents=True)
    (conf / "silene.env").write_text(f"SILENE_LISTEN_HOST={host}\nSILENE_LISTEN_PORT=8000\n")
    result = _sh(tmp_path, "livez_url")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == url


# ---------------------------------------------------------------------------
# The assisted upgrade
# ---------------------------------------------------------------------------


def _assisted(tmp_path: Path, apply_script: str) -> subprocess.CompletedProcess[str]:
    _installed(tmp_path)
    _version(
        tmp_path,
        "1.1.0",
        f'echo "silene $*" >>"{tmp_path}/trace"\n{apply_script}',
    )
    return _sh(
        tmp_path,
        "CURRENT=1.0.0; VERSION=1.1.0; WAS_ACTIVE=1\n"
        "for f in verify_payload ensure_account ensure_dirs copy_payload ensure_key; do\n"
        '  eval "$f() { echo $f >>\\"\\$TRACE\\"; }"\n'
        "done\n"
        'save_report() { echo "$BACKUP_DIR/$2"; }\n'
        "do_assisted_upgrade",
    )


def test_the_unit_is_left_to_update_apply(tmp_path: Path) -> None:
    result = _assisted(tmp_path, 'echo \'{"status": "updated"}\'')
    assert result.returncode == 0, result.stderr
    trace = (tmp_path / "trace").read_text()
    assert "install_unit" not in trace  # update apply installs it after the migration
    (apply,) = [line for line in trace.splitlines() if line.startswith("silene update apply")]
    unit_file = f"{tmp_path}/opt/silene/1.1.0/systemd/silene.service"
    assert f"--unit-file {unit_file}" in apply
    assert f"--unit-path {tmp_path}/etc/systemd/system/silene.service" in apply
    assert os.readlink(tmp_path / "opt" / "silene" / "previous") == "1.0.0"


def test_a_dead_update_apply_is_never_read_as_restored(tmp_path: Path) -> None:
    result = _assisted(tmp_path, "echo 'Traceback (most recent call last):' >&2; exit 1")
    assert result.returncode == 1
    assert "ended with exit code 1 and status 'none'" in result.stderr
    assert "the data was restored" not in result.stderr


def test_the_archive_is_checked_before_its_cli_runs(tmp_path: Path) -> None:
    result = _sh(
        tmp_path,
        "CURRENT=1.0.0; VERSION=1.1.0; WAS_ACTIVE=1; SRC=$2/src\n"
        'verify_payload() { echo verify_payload >>"$TRACE"; }\n'
        'has_update_apply() { echo has_update_apply >>"$TRACE"; return 1; }\n'
        'do_offline_upgrade() { echo offline >>"$TRACE"; }\n'
        "do_upgrade",
    )
    assert result.returncode == 0, result.stderr
    trace = (tmp_path / "trace").read_text().split()
    assert trace[:2] == ["verify_payload", "has_update_apply"]


def test_old_copies_are_pruned_as_the_service_user(tmp_path: Path) -> None:
    backups = tmp_path / "var" / "lib" / "silene" / "backups"
    for day in range(1, 10):
        (backups / f"pre-upgrade-202601{day:02d}T000000Z-1.0.0-to-1.1.0").mkdir(parents=True)
    result = _sh(
        tmp_path,
        'as_silene() { echo "as_silene $*" >>"$TRACE"; }\n'
        'rm() { echo "root rm $*" >>"$TRACE"; }\n'
        "prune_backups",
    )
    assert result.returncode == 0, result.stderr
    trace = (tmp_path / "trace").read_text().splitlines()
    assert trace == [
        f"as_silene rm -rf -- {backups}/pre-upgrade-20260101T000000Z-1.0.0-to-1.1.0",
        f"as_silene rm -rf -- {backups}/pre-upgrade-20260102T000000Z-1.0.0-to-1.1.0",
    ]
