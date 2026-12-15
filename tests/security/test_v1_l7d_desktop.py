"""Lot L7-d: unsigned desktop preview installers (decisions D-6, I-12, I-19, I-24, I-25).

The installers are built and exercised in GitHub Actions only (a Windows
and a macOS runner). These tests pin what must hold there: valid
Briefcase 0.4.8 targets (output format ``app``, ``-p msi`` / ``-p pkg``),
an install test on the same runner after packaging (install, ``selfcheck``
with no Python on the ``PATH``, headless launch, assistant probed on
loopback, stop, uninstall), preview naming, pinned runners, no secret
and no signing in ``desktop`` (signing jobs: lot L7-e), no Linux desktop
package. They also exercise the launcher: ``--selfcheck``, ``--headless``,
backup before migration at start (I-12) and the restore marker (I-19), in
process and for real.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from app import desktop
from app.errors import AppError
from tests._publication import PUBLIC_SURFACE

try:
    import tomllib as _toml  # Python 3.11+
except ImportError:  # pragma: no cover - Python 3.10 fallback
    import tomli as _toml  # type: ignore[import-not-found]

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
SCRIPTS = ROOT / "scripts" / "desktop"
PYPROJECT = _toml.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
BRIEFCASE = PYPROJECT["tool"]["briefcase"]

# Briefcase 0.4.8, read from its source (platforms/*/__init__.py and the
# ``briefcase.formats.*`` entry points): output formats per platform, and
# the packaging formats ``briefcase package -p`` accepts for ``app``.
BRIEFCASE_0_4_8 = {
    "windows": {"outputs": {"app", "VisualStudio"}, "packaging": {"msi", "zip"}},
    "macOS": {"outputs": {"app", "Xcode"}, "packaging": {"zip", "dmg", "pkg"}},
}
EXPECTED = {
    "Windows": {"platform": "windows", "package_format": "msi", "slug": "windows-x64"},
    "macOS": {"platform": "macOS", "package_format": "pkg", "slug": "macos-arm64"},
}
PINNED = {"Windows": "windows-2025", "macOS": "macos-15"}


def _workflow(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    if True in data:  # PyYAML reads ``on`` as True
        data["on"] = data.pop(True)
    return data


RELEASE = _workflow("release.yml")
PACKAGE = _workflow("desktop-package.yml")
DESKTOP_JOBS = {
    "release.yml": RELEASE["jobs"]["desktop"],
    "desktop-package.yml": PACKAGE["jobs"]["package"],
}


def _steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return list(job.get("steps", []))


def _runs(job: dict[str, Any]) -> str:
    return "\n".join(str(s.get("run", "")) for s in _steps(job))


def _index(job: dict[str, Any], predicate: Any) -> int:
    for i, step in enumerate(_steps(job)):
        if predicate(step):
            return i
    raise AssertionError("step not found")


# ---------------------------------------------------------------------------
# Workflows: Briefcase targets, matrix, runners
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("workflow", sorted(DESKTOP_JOBS))
def test_matrix_is_windows_msi_and_macos_pkg_only(workflow: str) -> None:
    matrix = DESKTOP_JOBS[workflow]["strategy"]["matrix"]["include"]
    assert {m["name"] for m in matrix} == set(EXPECTED)
    for entry in matrix:
        expected = EXPECTED[entry["name"]]
        for key, value in expected.items():
            assert entry[key] == value, (workflow, entry["name"], key)
        allowed = BRIEFCASE_0_4_8[entry["platform"]]
        assert entry["package_format"] in allowed["packaging"]
        assert entry["runner"] == PINNED[entry["name"]]


@pytest.mark.parametrize("workflow", sorted(DESKTOP_JOBS))
def test_sdist_only_dependencies_are_built_as_wheels_before_create(workflow: str) -> None:
    """Briefcase installs with ``--only-binary :all:``; proxy-tools (from
    pywebview) has no wheel, so ``create`` failed on Windows (PR #43)."""
    job = DESKTOP_JOBS[workflow]
    wheels = _index(job, lambda s: "scripts/desktop/build-wheels.sh" in str(s.get("run", "")))
    create = _index(job, lambda s: "briefcase create" in str(s.get("run", "")))
    assert wheels < create
    app = BRIEFCASE["app"]["silene"]
    assert app["requirement_installer_args"] == ["--find-links", "./build/desktop-wheels"]
    script = (SCRIPTS / "build-wheels.sh").read_text(encoding="utf-8")
    assert "build/desktop-wheels" in script
    # Pinned by hash, built with the pinned setuptools (review of L7).
    assert "-r scripts/desktop/sdist-requirements.txt" in script
    for flag in ("--no-deps", "--require-hashes", "--no-build-isolation"):
        assert flag in script, flag
    sdists = (SCRIPTS / "sdist-requirements.txt").read_text(encoding="utf-8")
    assert "proxy-tools==0.1.0 \\\n    --hash=sha256:" in sdists


@pytest.mark.parametrize("workflow", sorted(DESKTOP_JOBS))
def test_briefcase_commands_are_valid_for_0_4_8(workflow: str) -> None:
    """``create windows MSI`` and ``create linux -p AppImage`` were invalid."""
    job = DESKTOP_JOBS[workflow]
    runs = _runs(job)
    calls = re.findall(r"briefcase (create|build|package|update|run)\b([^\n]*)", runs)
    assert {c[0] for c in calls} == {"create", "build", "package"}
    for command, rest in calls:
        args = rest.split()
        platform = args[0].strip('"')
        assert platform in {"$PLATFORM", "macOS"}, rest
        assert args[1] == "app", rest  # the output format, never MSI or AppImage
        assert "--no-input" in args, rest
        if command in {"create", "build"}:
            assert "-p" not in args, rest  # -p belongs to `package`
        else:
            fmt = args[args.index("-p") + 1].strip('"')
            assert fmt in {"$PACKAGE_FORMAT", "pkg"}, rest
    # $PLATFORM and $PACKAGE_FORMAT come from the matrix checked above.
    assert job["env"]["PLATFORM"] == "${{ matrix.platform }}"
    assert job["env"]["PACKAGE_FORMAT"] == "${{ matrix.package_format }}"
    unsigned = [s for s in _steps(job) if s.get("name") == "Package (unsigned)"]
    assert len(unsigned) == 1 and "--adhoc-sign" in unsigned[0]["run"]


def test_no_linux_desktop_package() -> None:
    for name in ("release.yml", "desktop-package.yml"):
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert "AppImage" not in text and "appimage" not in text, name
        assert "linux -p" not in text and "webkit2gtk" not in text, name
    assert "linux" not in BRIEFCASE["app"]["silene"]


def test_no_latest_runner_in_the_release_chain() -> None:
    """I-24: pinned runners, in release.yml, what it calls, desktop-package.yml."""
    for name in ("release.yml", "ci.yml", "server-archive.yml", "desktop-package.yml"):
        text = (WORKFLOWS / name).read_text(encoding="utf-8")
        assert not re.search(r"(runs-on|runner):\s*\S*-latest", text), name


def test_desktop_paths_trigger_the_pull_request_runs() -> None:
    package_paths = PACKAGE["on"]["pull_request"]["paths"]
    release_paths = RELEASE["on"]["pull_request"]["paths"]
    for path in (
        ".github/workflows/desktop-package.yml",
        "app/desktop.py",
        "packaging/desktop/**",
        "scripts/desktop/**",
    ):
        assert path in package_paths and path in release_paths, path
    assert "pyproject.toml" in package_paths and "workflow_dispatch" in PACKAGE["on"]


def test_desktop_stays_a_gate_of_the_bundle() -> None:
    assert "desktop" in RELEASE["jobs"]["bundle"]["needs"]
    assemble = _runs(RELEASE["jobs"]["bundle"])
    assert "AppImage" not in assemble
    assert "silene-$VERSION-preview-windows-x64.msi" in assemble
    assert "silene-$VERSION-preview-macos-arm64.pkg" in assemble


# ---------------------------------------------------------------------------
# Workflows: install test on the same runner, preview naming, signing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("workflow", sorted(DESKTOP_JOBS))
def test_install_test_runs_after_packaging_before_upload(workflow: str) -> None:
    job = DESKTOP_JOBS[workflow]
    package = _index(job, lambda s: "briefcase package" in str(s.get("run", "")))
    name = _index(job, lambda s: s.get("name") == "Name the preview")
    hide = _index(job, lambda s: s.get("run") == "mv build build.hidden")
    windows = _index(job, lambda s: "install-test-windows.ps1" in str(s.get("run", "")))
    macos = _index(job, lambda s: "install-test-macos.sh" in str(s.get("run", "")))
    upload = _index(
        job,
        lambda s: (
            str(s.get("uses", "")).startswith("actions/upload-artifact")
            and "preview" in str(s.get("with", {}).get("path", ""))
        ),
    )
    assert package < name < hide < min(windows, macos) and max(windows, macos) < upload
    steps = _steps(job)
    assert steps[windows]["if"] == "matrix.platform == 'windows'"
    assert steps[windows]["shell"] == "pwsh"
    assert steps[macos]["if"] == "matrix.platform == 'macOS'"
    for i in (windows, macos):
        assert steps[i]["env"]["INSTALLER"] == "${{ steps.preview.outputs.path }}"
    # The release bundle downloads desktop-*: logs must not be swept in.
    logs = [s for s in steps if "install-test-logs" in json.dumps(s)]
    assert logs and all(s["if"] == "always()" for s in logs)


@pytest.mark.parametrize("workflow", sorted(DESKTOP_JOBS))
def test_previews_are_named_as_unsigned_previews(workflow: str) -> None:
    job = DESKTOP_JOBS[workflow]
    naming = next(s for s in _steps(job) if s.get("name") == "Name the preview")
    assert 'name="silene-$VERSION-preview-$SLUG.$PACKAGE_FORMAT"' in naming["run"]
    assert naming["env"]["SLUG"] == "${{ matrix.slug }}"
    uploads = [
        s
        for s in _steps(job)
        if str(s.get("uses", "")).startswith("actions/upload-artifact")
        and s["with"]["path"] == "${{ steps.preview.outputs.path }}"
    ]
    assert len(uploads) == 1 and uploads[0]["with"]["if-no-files-found"] == "error"


def test_desktop_package_reads_no_secret_and_signs_nothing() -> None:
    text = (WORKFLOWS / "desktop-package.yml").read_text(encoding="utf-8")
    assert "secrets." not in text
    for word in ("--identity", "signtool", "notarytool", "security import"):
        assert word not in text, word
    assert PACKAGE["permissions"] == {"contents": "read"}


def test_release_desktop_signs_nothing_and_sign_macos_packages_a_pkg() -> None:
    """I-25, I-30: desktop builds unsigned on every run and reads no secret;
    sign-macos (release environment, publishing tag push) signs a .pkg."""
    job = RELEASE["jobs"]["desktop"]
    text = json.dumps(job)
    assert "secrets." not in text and "SIGN_" not in text
    for word in ("--identity", "notarytool", "security import"):
        assert word not in text, word
    by_name = {s.get("name"): s for s in _steps(job)}
    assert "if" not in by_name["Package (unsigned)"]
    sign = RELEASE["jobs"]["sign-macos"]
    assert sign["environment"] == "release"
    package = next(s for s in _steps(sign) if "briefcase package" in str(s.get("run", "")))
    assert "-p pkg" in package["run"]  # without it Briefcase makes a .dmg
    # The install test and the naming read no secret, in either job.
    for step in _steps(job):
        if step.get("name", "").startswith(("Install test", "Name the preview")):
            assert "secrets." not in json.dumps(step), step["name"]


# ---------------------------------------------------------------------------
# The install-test scripts
# ---------------------------------------------------------------------------


def test_windows_install_test_covers_install_selfcheck_launch_and_uninstall() -> None:
    text = (SCRIPTS / "install-test-windows.ps1").read_text(encoding="utf-8")
    for fragment in (
        "'msiexec.exe'",
        "'/i'",
        "'/qn'",
        "'ALLUSERS=2', 'MSIINSTALLPERUSER=1'",  # per user, documented in INSTALL
        "'/l*v'",
        "'/x'",
        "$env:LOCALAPPDATA 'Programs'",
        "not a per-user install",
        "app\\silene\\__main__.py",
        "python3*.dll",
        # No Python resolves on the PATH the app runs with.
        "'python', 'python3', 'py', 'pip'",
        "hostedtoolcache|WindowsApps",
        "'PYTHONHOME', 'PYTHONPATH'",
        "@('--selfcheck')",
        "'\"fts5\": true'",
        "$env:SILENE_DESKTOP_HEADLESS = '1'",
        "http://127.0.0.1:$Port",
        "/admin/ui/setup",
        'action="/admin/ui/setup/start"',
        "/v1/livez",
        "Stop-Process",
        "the uninstall removed the user data",
    ):
        assert fragment in text, fragment
    # The admin key never reaches a command line or the log.
    assert "api_key@$form" in text and "Write-Output $key" not in text
    # A clean runner, checked before installing.
    assert text.index("not a clean runner") < text.index("Write-Output '== Install (msiexec /i")


def test_macos_install_test_covers_install_selfcheck_launch_and_uninstall() -> None:
    text = (SCRIPTS / "install-test-macos.sh").read_text(encoding="utf-8")
    for fragment in (
        'sudo installer -pkg "$pkg" -target /',
        "pkgutil --forget",
        'pkgutil --files "$receipts"',  # macOS has no --pkg-files (PR #43)
        'sudo rm -rf "$app"',
        "clean_path=/bin:/usr/sbin:/sbin",
        "env -u PYTHONHOME -u PYTHONPATH",
        "for name in python python3",
        '"$binary" --selfcheck',
        '"fts5": true',
        "SILENE_DESKTOP_HEADLESS=1",
        'probe.sh" --desktop "http://127.0.0.1:$port"',
        "kill -TERM",
        "Application shutdown complete",
        "uninstall removed the user data",
        "uname -m",
    ):
        assert fragment in text, fragment
    assert text.index("not a clean runner") < text.index("install_pkg installer.log")
    probe = (SCRIPTS / "probe.sh").read_text(encoding="utf-8")
    for fragment in ("/admin/login", "/admin/ui/setup", "/v1/livez", 'api_key@-"'):
        assert fragment in probe, fragment


def test_scripts_are_executable_and_parse() -> None:
    for name in ("install-test-macos.sh", "probe.sh"):
        path = SCRIPTS / name
        assert os.access(path, os.X_OK), name
        subprocess.run(["bash", "-n", str(path)], check=True)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_scripts_pass_shellcheck() -> None:
    result = subprocess.run(
        ["shellcheck", *map(str, sorted(SCRIPTS.glob("*.sh")))],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_probe_refuses_a_non_loopback_url(tmp_path: Path) -> None:
    key = tmp_path / "key"
    key.write_text("k")
    result = subprocess.run(
        ["bash", str(SCRIPTS / "probe.sh"), "http://example.org", str(key), "1"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 2 and "not a loopback URL" in result.stderr


# ---------------------------------------------------------------------------
# Briefcase configuration
# ---------------------------------------------------------------------------


def test_briefcase_app_module_is_a_source_package() -> None:
    """The app ``silene`` needs a source package ``silene`` (Briefcase 0.4.8)."""
    app_cfg = BRIEFCASE["app"]["silene"]
    names = {source.rsplit("/", 1)[-1] for source in app_cfg["sources"]}
    assert "silene" in names and "app" in names
    entry = ROOT / "packaging" / "desktop" / "silene" / "__main__.py"
    assert "from app.desktop import main" in entry.read_text(encoding="utf-8")
    # Not part of the wheel.
    assert PYPROJECT["tool"]["setuptools"]["packages"]["find"]["include"] == ["app*"]


def test_briefcase_license_is_pep639_and_matches_the_file() -> None:
    assert BRIEFCASE["license"] == "Apache-2.0"
    assert BRIEFCASE["license-files"] == ["LICENSE"]
    assert (ROOT / "LICENSE").read_text(encoding="utf-8").lstrip().startswith("Apache License")
    assert "author" not in BRIEFCASE and BRIEFCASE["authors"][0]["name"]


def test_briefcase_platform_settings() -> None:
    app_cfg = BRIEFCASE["app"]["silene"]
    assert app_cfg["windows"]["system_installer"] is False  # per user
    assert app_cfg["windows"]["console_app"] is False
    assert app_cfg["macOS"]["universal_build"] is False  # arm64 preview


def test_bundle_entry_runs_the_launcher(monkeypatch: pytest.MonkeyPatch) -> None:
    import runpy

    called: list[bool] = []
    monkeypatch.setattr(desktop, "main", lambda: called.append(True) or 0)
    monkeypatch.syspath_prepend(str(ROOT / "packaging" / "desktop"))
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_module("silene", run_name="__main__")
    assert exit_info.value.code == 0 and called


# ---------------------------------------------------------------------------
# Launcher: options
# ---------------------------------------------------------------------------


def test_options_and_headless_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    args = desktop.parse_args(["--selfcheck", "--port", "8765", "-psn_0_12345"])
    assert args.selfcheck and args.port == 8765 and not args.headless
    monkeypatch.delenv("SILENE_DESKTOP_HEADLESS", raising=False)
    assert not desktop.headless_requested(desktop.parse_args([]))
    assert desktop.headless_requested(desktop.parse_args(["--headless"]))
    monkeypatch.setenv("SILENE_DESKTOP_HEADLESS", "1")
    assert desktop.headless_requested(desktop.parse_args([]))
    for bad in (["--port", "0"], ["--port", "70000"], ["--unknown"]):
        with pytest.raises(SystemExit):
            desktop.parse_args(bad)


def test_environment_is_read_through_app_env() -> None:
    source = (ROOT / "app" / "desktop.py").read_text(encoding="utf-8")
    assert "os.getenv" not in source and "os.environ.get" not in source
    assert 'env_flag("DESKTOP_HEADLESS")' in source


# ---------------------------------------------------------------------------
# Launcher: selfcheck
# ---------------------------------------------------------------------------


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.setenv("SILENE_DESKTOP_CONSOLE", "1")  # keep stdio for capsys
    for name in (
        "SILENE_STATE_DB_PATH",
        "SILENE_CONFIG_SEED",
        "SILENE_MIRROR_DB_PATH",
        "SILENE_BOOTSTRAP_ADMIN_KEY",
        "SILENE_DESKTOP_HEADLESS",
    ):
        monkeypatch.delenv(name, raising=False)
    return home


def test_selfcheck_runs_silene_selfcheck_and_never_launches(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_launch(**_: Any) -> int:
        raise AssertionError("--selfcheck must not launch")

    monkeypatch.setattr(desktop, "launch", no_launch)
    monkeypatch.setattr(desktop, "show_native_dialog", no_launch)
    assert desktop.main(["--selfcheck"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True and report["fts5"] is True
    assert report["home"] == str(home)


def test_selfcheck_failure_is_the_exit_code(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import app.store.environment as environment

    monkeypatch.setattr(environment, "fts5_available", lambda: False)
    assert desktop.main(["--selfcheck"]) == 1
    assert json.loads(capsys.readouterr().out)["fts5"] is False


# ---------------------------------------------------------------------------
# Launcher: backup before migration at start (I-12)
# ---------------------------------------------------------------------------


def _old_home(home: Path, *, broken_mirror: bool = False) -> None:
    """A home whose state database is one migration behind (as in L7-b)."""
    from app.storage.sqlite_store import SQLiteStore
    from app.store.mirror import MirrorStore

    state = home / "data" / "silene_state.sqlite3"
    config = home / "config" / "silene.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(yaml.safe_dump({"storage": {"sqlite_path": str(state)}}))
    store = SQLiteStore(state)
    store.initialize()
    store.close()
    conn = sqlite3.connect(state)
    latest = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
    conn.execute("DELETE FROM schema_version WHERE version = ?", (latest,))
    conn.execute("CREATE TABLE import_runs (id INTEGER)")
    conn.commit()
    conn.close()
    if broken_mirror:
        MirrorStore(home / "data" / "mirror.sqlite3").close()
        conn = sqlite3.connect(home / "data" / "mirror.sqlite3")
        conn.execute("PRAGMA user_version = 0")
        conn.close()


def _backups(home: Path) -> list[Path]:
    return sorted((home / "backups").glob("auto-*.silene-backup"))


def test_first_start_of_a_new_version_backs_up_before_migrating(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.update import backup

    _old_home(home)
    _, otp = desktop.prepare_state_and_mint_otp()
    assert otp
    archives = _backups(home)
    assert len(archives) == 1
    manifest = backup.verify(archives[0])
    assert manifest["reason"] == "pre-update"
    assert "backup taken first" in capsys.readouterr().out
    # Up to date now: the next start writes no second backup.
    desktop.prepare_state_and_mint_otp()
    assert _backups(home) == archives


def test_a_fresh_install_writes_no_backup(home: Path) -> None:
    desktop.prepare_state_and_mint_otp()
    assert not (home / "backups").exists() or not _backups(home)


def test_the_backup_is_taken_before_any_store_opens(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    monkeypatch.setattr(desktop, "migrate_before_start", lambda: order.append("migrate"))
    real_initialize = desktop.SQLiteStore.initialize

    def initialize(self: Any) -> None:
        order.append("initialize")
        real_initialize(self)

    monkeypatch.setattr(desktop.SQLiteStore, "initialize", initialize)
    desktop.prepare_state()
    assert order[0] == "migrate" and "initialize" in order


def test_a_failed_migration_restores_and_refuses_the_start(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _old_home(home, broken_mirror=True)
    served: list[Any] = []
    monkeypatch.setattr(desktop, "_run_server", lambda *a: served.append(a))
    dialogs: list[tuple[str, str]] = []
    monkeypatch.setattr(desktop, "show_native_dialog", lambda t, b: dialogs.append((t, b)))

    assert desktop.main(["--headless"]) == desktop.EXIT_START_REFUSED
    assert not served and not dialogs  # headless: never a dialog
    err = capsys.readouterr().err
    assert "Silene cannot start" in err and "update_migration_failed" in err
    assert len(_backups(home)) == 1  # taken, then restored from

    # Windowed: the operator is told why, in a native dialog.
    assert desktop.main([]) == desktop.EXIT_START_REFUSED
    assert not served
    assert dialogs and "update_migration_failed" in dialogs[-1][1]


def test_a_running_instance_refuses_the_migration(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.store.environment import LOCK_FILE, InstanceLock

    _old_home(home)
    lock = InstanceLock(home / LOCK_FILE)
    lock.acquire()
    try:
        with pytest.raises(AppError) as err:
            desktop.migrate_before_start()
    finally:
        lock.release()
    assert err.value.code == "update_service_running"
    assert not _backups(home)


# ---------------------------------------------------------------------------
# Launcher: headless, windowed start failures, server target
# ---------------------------------------------------------------------------


def test_headless_serves_in_this_thread_without_window_dialog_or_link(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    served: list[tuple[str, int]] = []
    monkeypatch.setattr(
        desktop, "_run_server", lambda host, port: served.append((host, port)) or True
    )
    monkeypatch.setattr(desktop, "show_native_dialog", lambda *_: pytest.fail("dialog"))
    monkeypatch.setitem(sys.modules, "webview", None)  # importing it would raise
    minted: list[bool] = []
    monkeypatch.setattr(
        desktop, "prepare_state_and_mint_otp", lambda **_: minted.append(True) or ("k", "o")
    )
    monkeypatch.setenv("SILENE_DESKTOP_HEADLESS", "yes")
    port = desktop.find_free_port(start=28765, count=32)

    assert desktop.main(["--port", str(port)]) == 0
    assert served == [("127.0.0.1", port)]
    assert not minted  # no one-time link nobody would see
    out = capsys.readouterr().out
    assert f"http://127.0.0.1:{port}/admin/login" in out
    assert "setup-otp" not in out
    assert (home / "data" / "bootstrap_admin.key").exists()


def test_a_busy_explicit_port_is_an_explicit_error(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(desktop, "_run_server", lambda *a: pytest.fail("served"))
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        assert desktop.main(["--headless", "--port", str(port)]) == desktop.EXIT_PORT_BUSY
    assert "already in use" in capsys.readouterr().err


def test_server_is_app_main_with_lifespan_and_no_proxy_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configs: list[Any] = []

    class Server:
        def __init__(self, config: Any) -> None:
            configs.append(config)
            self.started = True

        def run(self) -> None:
            return None

    monkeypatch.setattr(desktop.uvicorn, "Server", Server)
    assert desktop._run_server("127.0.0.1", 8765) is True
    (config,) = configs
    assert config.app == "app.main:app"
    assert config.host == "127.0.0.1" and config.port == 8765
    assert config.proxy_headers is False and config.reload is False
    assert config.lifespan != "off"  # the I-19 marker runs there


def _started(server: Any) -> Any:
    server.start()
    return server


def test_a_window_never_opens_on_a_server_that_did_not_start(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused lifespan (e.g. I-19 suspension failed) ends the thread."""

    class Refused(desktop.BackgroundServer):
        def start(self) -> None:
            # What uvicorn.Server.run does when the lifespan fails: returns
            # without serving.
            self.thread = threading.Thread(target=lambda: None)
            self.thread.start()

    monkeypatch.setattr(desktop, "_start_server", lambda h, p: _started(Refused(h, p)))
    webview = type(sys)("webview")
    webview.create_window = lambda *a, **k: pytest.fail("window opened")  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "webview", webview)
    dialogs: list[str] = []
    monkeypatch.setattr(desktop, "show_native_dialog", lambda _t, body: dialogs.append(body))
    port = desktop.find_free_port(start=29765, count=32)

    started = time.monotonic()
    assert desktop.launch(port=port) == desktop.EXIT_START_REFUSED
    assert time.monotonic() - started < 10  # not the full start timeout
    assert dialogs and "launcher.log" in dialogs[0]
    assert "setup-otp" not in dialogs[0]


# ---------------------------------------------------------------------------
# For real: the bundle's entry module, headless, with a prepared restore (I-33)
# ---------------------------------------------------------------------------


def test_headless_bundle_entry_serves_the_assistant_and_honours_a_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.storage.sqlite_store import SQLiteStore
    from app.update import backup, restore

    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    monkeypatch.delenv("SILENE_STATE_DB_PATH", raising=False)
    # A published instance, backed up, then a restore prepared from the
    # console: it is switched in by the launcher's pre-start.
    (home / "config").mkdir()
    (home / "config" / "silene.yaml").write_text(
        yaml.safe_dump(
            {
                "storage": {"sqlite_path": str(home / "data" / "silene_state.sqlite3")},
                "publication": PUBLIC_SURFACE,
            }
        )
    )
    SQLiteStore(home / "data" / "silene_state.sqlite3").initialize()
    archive = backup.create(backup.Layout.of(home), label="t", kind="manual")
    restore.prepare(archive, home)
    assert restore.has_pending(home)
    port = desktop.find_free_port(start=30765, count=64)
    env = {
        key: value for key, value in os.environ.items() if not key.startswith(("SILENE_", "PYTHON"))
    }
    env.update(
        SILENE_HOME=str(home),
        SILENE_DESKTOP_HEADLESS="1",
        PYTHONPATH=os.pathsep.join([str(ROOT), str(ROOT / "packaging" / "desktop")]),
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "silene", "--port", str(port)],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        status = 0
        while time.monotonic() < deadline and process.poll() is None:
            try:
                status = httpx.get(f"{base}/admin/login", timeout=2).status_code
            except httpx.HTTPError:
                status = 0
            if status == 200:
                break
            time.sleep(0.3)
        assert status == 200, (process.poll(), _log(home))
        key = (home / "data" / "bootstrap_admin.key").read_text().strip()
        with httpx.Client(base_url=base, timeout=5) as client:
            signed_in = client.post("/admin/login", data={"api_key": key})
            assert signed_in.status_code == 303
            # The launcher's loopback server leaves Secure out (I-28), in
            # --headless too; HttpOnly and SameSite=Strict stay.
            set_cookie = signed_in.headers["set-cookie"].lower()
            assert "httponly" in set_cookie and "samesite=strict" in set_cookie
            assert "secure" not in set_cookie.replace("samesite", "")
            session = "; ".join(f"{k}={v}" for k, v in signed_in.cookies.items())
            client.cookies.clear()
            wizard = client.get("/admin/ui/setup", headers={"Cookie": session})
            assert wizard.status_code == 200
            assert 'action="/admin/ui/setup/start"' in wizard.text
        # The pre-start switched it in before serving (I-33).
        assert not restore.has_pending(home)
        # The restored file became revision 1, the suspension revision 2,
        # in the switch (I-31, I-33); the file of before is set aside.
        from app.config.revisions import current_config_file

        assert not (home / "config" / "silene.yaml").exists()
        config = yaml.safe_load(current_config_file(home).read_text())
        assert current_config_file(home).parent.name == "2"
        assert config["publication"]["status"] == "suspended"
        assert config["publication"]["suspension_reason"] == (
            f"restored_from_backup: {archive.name}"
        )
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            process.kill()
            process.wait()
    log = _log(home)
    assert "Application shutdown complete" in log
    assert "setup-otp" not in log  # L0-bis: no one-time link in the log


def _log(home: Path) -> str:
    path = home / "logs" / "launcher.log"
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def test_cli_namespace_reused_by_selfcheck(monkeypatch: pytest.MonkeyPatch) -> None:
    """``--selfcheck`` is ``silene selfcheck --json``: one implementation."""
    from app import cli

    seen: list[argparse.Namespace] = []
    monkeypatch.setattr(cli, "cmd_selfcheck", lambda args: seen.append(args) or 0)
    assert desktop.run_selfcheck() == 0
    assert seen and seen[0].json is True
