"""Lot L7-e, part 2: Linux workstation and licence (decisions I-26, I-27).

I-26: no Linux desktop package; the Linux workstation is the server
archive in user mode, tested in the release gate ``server-archive.yml``
on the declared containers. I-27: ``LICENSE`` (Apache-2.0) is what grants
the rights; every declaration names Apache-2.0 and every artifact ships
the file.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

try:
    import tomllib as _toml  # Python 3.11+
except ImportError:  # pragma: no cover - Python 3.10 fallback
    import tomli as _toml  # type: ignore[import-not-found]

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
ARCHIVE = ROOT / "scripts" / "server-archive"
USER_MODE = ARCHIVE / "test-user-mode.sh"
PYPROJECT = _toml.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
DECLARED = ["ubuntu:22.04", "ubuntu:24.04", "debian:12", "rockylinux:9"]


def _workflow(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    if True in data:  # PyYAML reads ``on`` as True
        data["on"] = data.pop(True)
    return data


# ---------------------------------------------------------------------------
# I-26: the server archive in user mode
# ---------------------------------------------------------------------------


def test_the_release_gate_runs_user_mode_on_every_declared_container() -> None:
    workflow = _workflow("server-archive.yml")
    job = workflow["jobs"]["containers"]
    assert job["strategy"]["matrix"]["image"] == DECLARED
    assert job["strategy"]["matrix"]["arch"] == ["x86_64", "aarch64"]
    steps = [s for s in job["steps"] if "test-user-mode.sh" in str(s.get("run", ""))]
    assert len(steps) == 1
    run = steps[0]["run"]
    assert '"$IMAGE" bash /t/test-user-mode.sh' in run
    assert '-v "$PWD/scripts/desktop:/d:ro"' in run  # probe.sh
    assert "--privileged" not in run and "--user" not in run
    assert steps[0]["env"]["IMAGE"] == "${{ matrix.image }}"
    assert "scripts/desktop/probe.sh" in workflow["on"]["pull_request"]["paths"]
    # server-archive.yml is a gate of the release.
    release = _workflow("release.yml")
    assert release["jobs"]["server-archive"]["uses"] == "./.github/workflows/server-archive.yml"


def test_user_mode_test_covers_what_i26_asks() -> None:
    text = USER_MODE.read_text(encoding="utf-8")
    # An ordinary account extracts and runs; root only prepares the host.
    assert 'useradd --create-home --shell /bin/bash "$user"' in text
    assert 'runuser -u "$user"' in text
    assert 'as_user PATH=/usr/bin:/bin tar -xzf "$archive" -C "$home"' in text
    assert "install.sh" not in text.split("set -euo pipefail", 1)[1]
    # No Python on the app's PATH.
    assert "for tool in readlink dirname id stat;" in text
    assert "a Python resolves on the app's PATH" in text
    # selfcheck --json with FTS5, the user's data directory as SILENE_HOME.
    assert '"$src/bin/silene" selfcheck --json' in text
    assert "'\"fts5\": true'" in text
    assert "data=$home/.local/share/silene" in text
    # start --no-browser --port, probe.sh with the key file start names.
    assert 'exec "$2" start --no-browser --port "$3"' in text
    assert "read it from" in text and '"$probe" "http://127.0.0.1:$port" "$key_file"' in text
    assert "--desktop" not in text  # silene start keeps Secure (SEC-14)
    # Stop by Ctrl+C, then nothing under /etc, /opt, /var/lib.
    assert 'kill -INT "$server_pid"' in text
    assert "find /etc /opt /var/lib" in text
    assert 'same "$work/before" "$work/after"' in text
    assert "MANIFEST.sha256" in text


def test_user_mode_script_is_executable_and_parses() -> None:
    assert os.access(USER_MODE, os.X_OK)
    subprocess.run(["bash", "-n", str(USER_MODE)], check=True)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_user_mode_script_passes_shellcheck() -> None:
    result = subprocess.run(
        ["shellcheck", str(USER_MODE)], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout


def _launcher_home(tmp_path: Path, env: dict[str, str]) -> str:
    """What ``bin/silene`` hands to the bundled Python as SILENE_HOME."""
    version = tmp_path / "version"
    (version / "bin").mkdir(parents=True)
    (version / "python" / "bin").mkdir(parents=True)
    shutil.copy(ARCHIVE / "payload" / "bin" / "silene", version / "bin" / "silene")
    fake = version / "python" / "bin" / "python3"
    fake.write_text('#!/bin/sh\nprintf "%s" "${SILENE_HOME-<unset>}"\n')
    fake.chmod(0o755)
    (version / "bin" / "silene").chmod(0o755)
    result = subprocess.run(
        [str(version / "bin" / "silene"), "selfcheck"],
        env={"PATH": "/usr/bin:/bin", **env},
        capture_output=True,
        text=True,
        check=True,
        cwd=tmp_path,
    )
    return result.stdout


@pytest.mark.skipif(platform.system() != "Linux", reason="the archive targets Linux")
@pytest.mark.skipif(os.path.exists("/etc/silene/silene.env"), reason="a service install is present")
def test_user_mode_puts_the_data_in_the_users_data_directory(tmp_path: Path) -> None:
    """Never the current directory nor the extracted archive (I-26)."""
    home = str(tmp_path / "alice")
    assert _launcher_home(tmp_path / "a", {"HOME": home}) == f"{home}/.local/share/silene"
    assert (
        _launcher_home(tmp_path / "b", {"HOME": home, "XDG_DATA_HOME": "/srv/xdg"})
        == "/srv/xdg/silene"
    )
    # A relative XDG_DATA_HOME is invalid (XDG spec): ignored.
    assert (
        _launcher_home(tmp_path / "c", {"HOME": home, "XDG_DATA_HOME": "rel"})
        == f"{home}/.local/share/silene"
    )
    # An explicit SILENE_HOME wins; without HOME nothing is assumed.
    assert _launcher_home(tmp_path / "d", {"HOME": home, "SILENE_HOME": "/x"}) == "/x"
    assert _launcher_home(tmp_path / "e", {}) == "<unset>"


def test_the_launcher_reads_the_service_settings_first() -> None:
    launcher = (ARCHIVE / "payload" / "bin" / "silene").read_text(encoding="utf-8")
    service = launcher.index(". /etc/silene/silene.env")
    user = launcher.index("SILENE_HOME=$HOME/.local/share/silene")
    assert service < user  # an installed service keeps its /var/lib/silene


def test_no_linux_desktop_artifact_is_promised() -> None:
    for path in (
        ROOT / "README.md",
        ROOT / "INSTALL.md",
        ROOT / "docs" / "first-launch.md",
        ROOT / "docs" / "site" / "index.html",
        ROOT / "app" / "admin_api" / "releases.py",
    ):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if "AppImage" in line:
                assert re.search(r"\bno\b|not|retired|removed|n'", line, re.I), (path, line)


def test_docs_describe_the_linux_workstation() -> None:
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert "## Linux workstation" in install
    section = install.split("## Linux workstation", 1)[1].split("\n## ", 1)[0]
    for needle in (
        "tar -xzf",
        "bin/silene start",
        "~/.local/share/silene",
        "Ctrl+C",
        "rm -rf",
        "I-26",
    ):
        assert needle in section, needle
    first_launch = (ROOT / "docs" / "first-launch.md").read_text(encoding="utf-8")
    assert "bin/silene start" in first_launch and "I-26" in first_launch
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "Linux workstation" in readme


# ---------------------------------------------------------------------------
# I-27: Apache-2.0 everywhere
# ---------------------------------------------------------------------------


def test_license_file_is_apache_2() -> None:
    text = (ROOT / "LICENSE").read_text(encoding="utf-8")
    assert text.lstrip().startswith("Apache License")
    assert "Version 2.0, January 2004" in text


def test_every_declaration_says_apache_2() -> None:
    project = PYPROJECT["project"]
    assert project["license"] == "Apache-2.0"
    assert project["license-files"] == ["LICENSE"]
    assert not any("License ::" in c for c in project.get("classifiers", []))
    assert PYPROJECT["tool"]["briefcase"]["license"] == "Apache-2.0"
    assert PYPROJECT["tool"]["briefcase"]["license-files"] == ["LICENSE"]

    image = (ROOT / "scripts" / "release" / "build-image.sh").read_text(encoding="utf-8")
    labels = re.findall(r"org\.opencontainers\.image\.licenses=([^\" ]+)", image)
    assert labels == ["Apache-2.0"]

    contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    license_section = contributing.split("## License", 1)[1]
    assert "Apache License 2.0" in license_section and "MIT" not in license_section

    site = (ROOT / "docs" / "site" / "index.html").read_text(encoding="utf-8")
    assert "Apache License 2.0" in site and "MIT" not in site

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    section = readme.split("\n## License", 1)[1]
    assert "Apache License 2.0" in section and "Apache-2.0" in section and "MIT" not in section


def test_no_mit_declaration_is_left() -> None:
    """Dated documents (audit, decisions, plan, changelog) keep their history."""
    dated = {"docs/audit", "docs/decisions-v1.md", "docs/plan-v1.md", "CHANGELOG.md"}
    pattern = re.compile(r"\bMIT\b(?!\w)")
    for path in [
        ROOT / "pyproject.toml",
        ROOT / "Dockerfile",
        ROOT / "README.md",
        ROOT / "INSTALL.md",
        ROOT / "CONTRIBUTING.md",
        *(ROOT / "scripts").rglob("*.sh"),
        *(ROOT / "docs").rglob("*.md"),
        *(ROOT / "docs").rglob("*.html"),
        *(WORKFLOWS.glob("*.yml")),
    ]:
        rel = path.relative_to(ROOT).as_posix()
        if any(rel == d or rel.startswith(d + "/") for d in dated):
            continue
        assert not pattern.search(path.read_text(encoding="utf-8")), rel


def test_build_system_supports_pep_639() -> None:
    requires = PYPROJECT["build-system"]["requires"]
    setuptools = next(r for r in requires if r.startswith("setuptools"))
    match = re.fullmatch(r"setuptools>=(\d+)", setuptools)
    assert match and int(match.group(1)) >= 77


def test_the_wheel_job_checks_the_license_metadata() -> None:
    job = _workflow("release.yml")["jobs"]["wheel"]
    names = [s.get("name") for s in job["steps"]]
    build = names.index("Build distributions")
    check = names.index("License metadata (Apache-2.0)")
    assert build < check
    run = job["steps"][check]["run"]
    assert "grep -qx 'License-Expression: Apache-2.0'" in run
    assert "grep -qx 'License-File: LICENSE'" in run
    assert "*.dist-info/licenses/LICENSE" in run


def test_the_image_carries_the_license() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "COPY pyproject.toml README.md LICENSE ./" in dockerfile  # the wheel needs it
    runtime = dockerfile.split("AS runtime", 1)[1]
    assert "COPY LICENSE /usr/share/doc/silene/LICENSE" in runtime
    e2e = (ROOT / "scripts" / "docker-e2e.sh").read_text(encoding="utf-8")
    assert '"$CURRENT" cat /usr/share/doc/silene/LICENSE' in e2e
    assert "License-Expression" in e2e
    # docker-e2e runs on the release candidate (release.yml) and in CI.
    assert "docker-e2e.sh" in (WORKFLOWS / "release.yml").read_text(encoding="utf-8")


def test_the_server_archive_carries_the_license() -> None:
    build = (ARCHIVE / "build.sh").read_text(encoding="utf-8")
    assert 'cp "$ROOT/LICENSE" "$stage/LICENSE"' in build
    assert build.index('cp "$ROOT/LICENSE"') < build.index('"$stage/MANIFEST.sha256"')
    assert "Apache License" in USER_MODE.read_text(encoding="utf-8")
