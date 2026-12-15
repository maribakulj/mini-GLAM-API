"""Lot L7-c: the release chain (decisions D-6, I-12, I-20 to I-25; spec V1 INS-02, SEC-19, TST-19).

The chain itself runs in GitHub Actions (``release.yml``): a pull request
or a dispatch gets a dry run, a pushed ``v*`` tag publishes. These tests pin
what must hold whatever the run: nothing pushed, signed or published
without a pushed tag, minimal permissions, pinned tools, the real suites
and docker-e2e as gates of publication, secrets only in the jobs of the
``release`` environment, an explicit TST-19 skip; and they exercise the
scripts the workflow calls (plan, OCI merge by digest, SHA256SUMS and SBOM
checks). The publication itself (lot L7-e) is in
``test_v1_l7e_publication.py``.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._release_fakes import Fakes

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE_DIR = ROOT / "scripts" / "release"
SHELL_SCRIPTS = sorted(RELEASE_DIR.glob("*.sh"))
TAG_CONDITION = "startsWith(github.ref, 'refs/tags/v')"
PUBLISH_CONDITION = "needs.plan.outputs.publish == 'true'"
PUBLISHING_JOBS = {"publish"}
SIGNING_JOBS = {"sign-windows", "sign-macos"}
ENVIRONMENT_JOBS = PUBLISHING_JOBS | SIGNING_JOBS
PUSH_CONDITION = "github.event_name == 'push'"
ISSUER = "https://token.actions.githubusercontent.com"


def _workflow(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    # PyYAML reads the ``on`` key as the boolean True.
    if True in data:
        data["on"] = data.pop(True)
    return data


RELEASE = _workflow("release.yml")
JOBS: dict[str, dict[str, Any]] = RELEASE["jobs"]


def _steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return list(job.get("steps", []))


def _text(step: dict[str, Any]) -> str:
    return json.dumps(step)


def _is_sensitive(step: dict[str, Any]) -> bool:
    """A step that publishes, signs, logs in to a registry or reads a secret."""
    uses = str(step.get("uses", ""))
    run = str(step.get("run", ""))
    env = json.dumps(step.get("env", {}))
    if uses.split("@")[0] in {
        "SignPath/github-action-submit-signing-request",
        "actions/attest-build-provenance",
        "actions/attest",
        "actions/attest-sbom",
        "docker/login-action",
        "docker/build-push-action",
        "sigstore/cosign-installer",
    }:
        return True
    words = (
        "cosign sign",
        "cosign attest",
        "docker login",
        "docker push",
        "skopeo login",
        "github-release.sh",
        "registry-state.sh",
        "notarytool",
        "--identity",
        "security import",
    )
    if any(word in run for word in words):
        return True
    if "push-image.sh" in run and "localhost:5000" not in run:
        return True
    return "secrets." in env


def _transitive_needs(job: str) -> set[str]:
    needs = JOBS[job].get("needs", [])
    direct = {needs} if isinstance(needs, str) else set(needs)
    found = set(direct)
    for name in direct:
        found |= _transitive_needs(name)
    return found


# ---------------------------------------------------------------------------
# Triggers and dry run
# ---------------------------------------------------------------------------


def test_triggers_tag_dispatch_and_pull_requests() -> None:
    on = RELEASE["on"]
    assert on["push"] == {"tags": ["v*.*.*"]}
    # I-20: no input, a dispatch is always a dry run.
    assert on["workflow_dispatch"] in (None, {})
    paths = on["pull_request"]["paths"]
    for path in (
        ".github/workflows/release.yml",
        "scripts/release/**",
        "scripts/docker-e2e.sh",
        "Dockerfile",
    ):
        assert path in paths


def test_every_gate_runs_on_pull_requests() -> None:
    """The dry run of a pull request exercises the whole chain but publication."""
    for name, job in JOBS.items():
        condition = str(job.get("if", ""))
        if name in ENVIRONMENT_JOBS:
            continue
        assert "github.event_name" not in condition, name
        assert "refs/tags" not in condition, name


# ---------------------------------------------------------------------------
# Nothing published, pushed or signed without a publishing tag run
# ---------------------------------------------------------------------------


def test_publishing_jobs_need_a_pushed_tag() -> None:
    for name in ENVIRONMENT_JOBS:
        condition = str(JOBS[name]["if"])
        assert PUBLISH_CONDITION in condition and TAG_CONDITION in condition, name
        assert PUSH_CONDITION in condition, name  # I-20: never a dispatch
        assert "github.repository_owner == 'maribakulj'" in condition, name


def test_every_sensitive_step_is_in_a_release_environment_job() -> None:
    """Pushing, signing, publishing, reading a secret: only after approval."""
    sensitive = 0
    for name, job in JOBS.items():
        for step in _steps(job):
            if not _is_sensitive(step):
                continue
            sensitive += 1
            assert name in ENVIRONMENT_JOBS, (name, step.get("name"))
            assert job["environment"] == "release", name
            condition = str(job["if"])
            assert TAG_CONDITION in condition and PUSH_CONDITION in condition, name
    assert sensitive >= 14  # the classifier still sees the publishing and signing steps


def test_only_publishing_jobs_hold_write_permissions() -> None:
    assert RELEASE["permissions"] == {"contents": "read"}
    for name, job in JOBS.items():
        permissions = job.get("permissions")
        if name == "publish":
            # I-22: the union of the former publish-image and github-release.
            assert permissions == {
                "contents": "write",
                "packages": "write",
                "id-token": "write",
                "attestations": "write",
            }
        elif name in {"plan", "sign-windows"}:
            # The release environment's protection; SignPath reads the run.
            assert permissions == {"contents": "read", "actions": "read"}, name
        else:
            assert permissions in (None, {"contents": "read"}), name
    for called in ("ci.yml", "server-archive.yml"):
        assert _workflow(called)["permissions"] == {"contents": "read"}, called


def test_the_registry_of_a_dry_run_is_local() -> None:
    job = JOBS["image-index"]
    assert job["services"]["registry"]["ports"] == ["5000:5000"]
    text = json.dumps(job)
    assert "localhost:5000/silene" in text and "ghcr.io" not in text
    assert "secrets." not in text


def test_no_secret_outside_publication_and_signing() -> None:
    """I-22, I-25, I-30: secrets only in the jobs of the release environment.

    No gate reads one, ``desktop`` included; publish reads only the run's
    GITHUB_TOKEN; the signing jobs read their platform's secrets.
    """
    for name, job in JOBS.items():
        found = set(re.findall(r"secrets\.([A-Z0-9_]+)", json.dumps(job)))
        if name == "publish":
            assert found == {"GITHUB_TOKEN"}, found
        elif name == "sign-windows":
            assert found == {"SIGNPATH_API_TOKEN"}, found
        elif name == "sign-macos":
            assert found and all(secret.startswith("APPLE_") for secret in found), found
        else:
            assert not found, (name, found)


# ---------------------------------------------------------------------------
# Gates: real suites, docker-e2e, archives, bundle
# ---------------------------------------------------------------------------


def test_publication_is_gated_by_the_real_suites_and_docker_e2e() -> None:
    gates = _transitive_needs("publish")
    for gate in (
        "plan",
        "ci",
        "image",
        "docker-e2e",
        "image-index",
        "server-archive",
        "archive-upgrade",
        "wheel",
        "desktop",
        "bundle",
        "gates",
    ):
        assert gate in gates, gate
    for name in SIGNING_JOBS:
        assert {"gates", "bundle", "docker-e2e", "archive-upgrade"} <= _transitive_needs(name)


def test_ci_is_reused_with_its_real_backend_matrix() -> None:
    assert JOBS["ci"]["uses"] == "./.github/workflows/ci.yml"
    assert JOBS["ci"]["with"] == {"skip-docker-e2e": True}
    ci = _workflow("ci.yml")
    assert ci["on"]["workflow_call"]["inputs"]["skip-docker-e2e"]["default"] is False
    assert ci["jobs"]["docker-e2e"]["if"] == "${{ !inputs.skip-docker-e2e }}"
    integration = ci["jobs"]["integration"]
    assert "skip" not in json.dumps(integration.get("if", ""))
    engines = {entry["type"] for entry in integration["strategy"]["matrix"]["include"]}
    assert engines == {"elasticsearch", "opensearch", "solr"}
    assert "tests/real_backend" in json.dumps(integration)
    # A called workflow must not share its caller's concurrency group.
    assert "github.workflow" in ci["concurrency"]["group"]


def test_server_archive_workflow_is_reused() -> None:
    assert JOBS["server-archive"]["uses"] == "./.github/workflows/server-archive.yml"
    archive = _workflow("server-archive.yml")
    assert "workflow_call" in archive["on"]
    assert "github.workflow" in archive["concurrency"]["group"]


def test_docker_e2e_runs_on_the_release_candidate() -> None:
    job = JOBS["docker-e2e"]
    assert set(job["needs"]) == {"plan", "image"}
    journey = [s for s in _steps(job) if "docker-e2e.sh" in str(s.get("run", ""))]
    assert len(journey) == 1
    assert journey[0]["env"]["IMAGE"] == "silene:release-candidate"
    assert "docker-daemon:silene:release-candidate" in json.dumps(job)


def test_images_are_built_natively_and_merged_by_digest() -> None:
    matrix = JOBS["image"]["strategy"]["matrix"]["include"]
    assert {(m["arch"], m["runner"]) for m in matrix} == {
        ("amd64", "ubuntu-24.04"),
        ("arm64", "ubuntu-24.04-arm"),
    }
    text = json.dumps(RELEASE)
    assert "setup-qemu-action" not in text and "binfmt" not in text
    assert "oci_merge.py" in json.dumps(JOBS["image-index"])
    push = json.dumps(JOBS["publish"])
    assert "VERIFIED_DIGEST" in push and "needs.image-index.outputs.digest" in push


# ---------------------------------------------------------------------------
# TST-19: from the previous release, skipped only with a logged reason
# ---------------------------------------------------------------------------


def test_tst19_skip_is_logged_never_silent() -> None:
    for name in ("plan", "docker-e2e", "archive-upgrade"):
        runs = "\n".join(str(s.get("run", "")) for s in _steps(JOBS[name]))
        assert "::warning title=TST-19 skipped" in runs, name
        assert "TST19_REASON" in runs, name
    upgrade = json.dumps(JOBS["archive-upgrade"])
    assert "test-systemd.sh" in upgrade and "previous-archive.sh" in upgrade
    script = (RELEASE_DIR / "previous-archive.sh").read_text(encoding="utf-8")
    assert "cosign verify-blob" in script and "sha256sum --strict -c" in script


def test_docker_e2e_starts_silene_run_and_checks_the_backup() -> None:
    script = (ROOT / "scripts" / "docker-e2e.sh").read_text(encoding="utf-8")
    assert 'silene run --host 127.0.0.1 --port "$API_PORT"' in script
    assert script.count("uvicorn app.main:app") == 1  # the previous version only
    assert "Data migrated" in script and "verify(backups[-1])" in script
    assert "PREVIOUS_IMAGE" in script and 'IMAGE="${IMAGE:-}"' in script
    assert "no backup written" in script


# ---------------------------------------------------------------------------
# Signing: keyless cosign on tags; Windows and macOS behind their secrets
# ---------------------------------------------------------------------------


def test_cosign_is_keyless_and_verified() -> None:
    publish = json.dumps(JOBS["publish"])
    assert "cosign sign --yes --recursive" in publish
    assert "cosign sign-blob --yes --bundle" in publish
    assert "cosign attest --yes --type cyclonedx" in publish
    assert "--key" not in publish
    assert publish.count(ISSUER) >= 2
    # Verified against this very tag, not any tag.
    assert publish.count("release.yml@refs/tags/$TAG") == 2
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert "cosign verify-blob" in install and "cosign verify " in install
    assert ISSUER in install and "--certificate-identity-regexp" in install


def test_platform_signing_is_secret_gated() -> None:
    """I-25: signing jobs after approval, enabled by a variable, never desktop.

    The secrets live in the release environment; a variable (readable in a
    job's ``if:``, unlike a secret) enables each platform, and plan freezes
    the choice for the whole run.
    """
    desktop = JOBS["desktop"]
    assert "secrets." not in json.dumps(desktop)
    by_name = {s.get("name"): s for s in _steps(desktop)}
    assert "if" not in by_name["Package (unsigned)"]  # always unsigned here
    for name, variable, frozen in (
        ("sign-windows", "vars.SIGNPATH_PROJECT_SLUG != ''", "sign_windows"),
        ("sign-macos", "vars.MACOS_SIGNING == 'developer-id'", "sign_macos"),
    ):
        job = JOBS[name]
        assert job["environment"] == "release"
        condition = job["if"]
        assert variable in condition and f"needs.plan.outputs.{frozen} == 'true'" in condition
        assert PUBLISH_CONDITION in condition and PUSH_CONDITION in condition
        assert TAG_CONDITION in condition
        # Secrets reach scripts through env or action inputs, never a command.
        for step in _steps(job):
            assert "secrets." not in str(step.get("run", "")), step.get("name")
    signing = (ROOT / "docs" / "signing.md").read_text(encoding="utf-8")
    macos = json.dumps(JOBS["sign-macos"])
    for secret in (
        "APPLE_CERTIFICATE_P12",
        "APPLE_SIGNING_IDENTITY",
        "APPLE_INSTALLER_IDENTITY",
        "APPLE_NOTARY_PASSWORD",
    ):
        assert secret in signing and secret in macos, secret
    assert "SIGNPATH_API_TOKEN" in signing and "SIGNPATH_API_TOKEN" in json.dumps(
        JOBS["sign-windows"]
    )


# ---------------------------------------------------------------------------
# Pinned tools and actions
# ---------------------------------------------------------------------------


def _lock() -> dict[str, str]:
    values = {}
    for line in (RELEASE_DIR / "tools.lock").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values[key] = value
    return values


def test_release_tools_are_pinned_with_checksums() -> None:
    lock = _lock()
    for tool in ("SYFT", "COSIGN"):
        assert re.fullmatch(r"\d+\.\d+\.\d+", lock[f"{tool}_VERSION"]), tool
        for arch in ("amd64", "arm64"):
            assert re.fullmatch(r"[0-9a-f]{64}", lock[f"{tool}_SHA256_{arch}"]), (tool, arch)
    assert re.fullmatch(r"moby/buildkit:v[\d.]+@sha256:[0-9a-f]{64}", lock["BUILDKIT_IMAGE"])
    install = (RELEASE_DIR / "install-tools.sh").read_text(encoding="utf-8")
    assert "sha256sum --quiet -c" in install
    registry = JOBS["image-index"]["services"]["registry"]["image"]
    assert re.fullmatch(r"registry:[\d.]+@sha256:[0-9a-f]{64}", registry)


def test_actions_and_pip_tools_are_pinned() -> None:
    text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    # Every action, first party included, by commit (review of L7): a
    # moved tag of actions/checkout or *-artifact must not reach the jobs
    # that hold the signing secrets or publish.
    uses = re.findall(r"uses: ([\w.-]+/[\w./-]+)@([\w.-]+)( # v[\d.]+)?", text)
    assert uses
    for owner_repo, ref, comment in uses:
        assert re.fullmatch(r"[0-9a-f]{40}", ref), owner_repo
        assert comment, owner_repo  # the version the commit is, for the reader
    for package in re.findall(r"pip install ([^\n]+)", text):
        for requirement in package.split():
            if requirement.startswith("-") or requirement in {"pip", "\\"}:
                continue
            assert "==" in requirement, requirement
    assert "@main" not in text and "@master" not in text and ":latest" not in text
    assert "curl" not in text or "| sh" not in text
    pinned = (ROOT / "scripts" / "desktop" / "briefcase-requirements.txt").read_text()
    assert "briefcase==0.4.8 \\\n    --hash=sha256:" in pinned


# ---------------------------------------------------------------------------
# plan.sh: publication rule and previous release
# ---------------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "2.0.0"\n')
    return repo


def _plan(repo: Path, **env: str) -> dict[str, str]:
    """plan.sh with a fake ``gh``: the reference repository has no release."""
    fakes = Fakes(repo.parent / f"fakes-{len(list(repo.parent.glob('fakes-*')))}")
    fakes.route("GET", "repos/maribakulj/mini-GLAM-API/releases?per_page=100", [])
    result = subprocess.run(
        ["bash", str(RELEASE_DIR / "plan.sh")],
        capture_output=True,
        text=True,
        check=False,
        env=fakes.env(RELEASE_ROOT=str(repo), **env),
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


TAG = {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "v2.0.0"}


@pytest.mark.parametrize(
    ("env", "publish"),
    [
        ({"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REF_TYPE": "branch"}, "false"),
        ({"GITHUB_EVENT_NAME": "push", **TAG}, "true"),
        ({"GITHUB_EVENT_NAME": "workflow_dispatch", **TAG}, "false"),
        # I-20: the former dry_run input is not read any more.
        ({"GITHUB_EVENT_NAME": "workflow_dispatch", "DRY_RUN": "false", **TAG}, "false"),
        (
            {
                "GITHUB_EVENT_NAME": "workflow_dispatch",
                "DRY_RUN": "false",
                "GITHUB_REF_TYPE": "branch",
            },
            "false",
        ),
        ({"GITHUB_EVENT_NAME": "pull_request", **TAG}, "false"),
    ],
)
def test_plan_publishes_only_a_pushed_tag(repo: Path, env: dict[str, str], publish: str) -> None:
    plan = _plan(repo, **env)
    assert plan["publish"] == publish
    assert plan["version"] == "2.0.0" and plan["image"] == "ghcr.io/maribakulj/silene"


def test_plan_refuses_a_tag_that_does_not_match(repo: Path) -> None:
    with pytest.raises(AssertionError, match="does not match"):
        _plan(repo, GITHUB_EVENT_NAME="push", GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v2.0.1")


def test_plan_without_previous_release_skips_tst19_with_a_reason(repo: Path) -> None:
    plan = _plan(repo, GITHUB_EVENT_NAME="push", **TAG)
    assert plan["tst19"] == "skip" and plan["previous_tag"] == ""
    assert "first release" in plan["tst19_reason"]


def test_plan_owner_is_lowercased(repo: Path) -> None:
    plan = _plan(repo, GITHUB_REPOSITORY_OWNER="SomeOrg")
    assert plan["image"] == "ghcr.io/someorg/silene" and plan["prerelease"] == "false"
    assert plan["tst19_image"] == "ghcr.io/maribakulj/silene"


# ---------------------------------------------------------------------------
# bundle.py: SHA256SUMS and SBOMs
# ---------------------------------------------------------------------------


def _bundle(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(RELEASE_DIR / "bundle.py"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _sbom(name: str = "silene-api") -> str:
    return json.dumps(
        {
            "bomFormat": "CycloneDX",
            "specVersion": "1.6",
            "metadata": {"component": {"name": "silene", "type": "container"}},
            "components": [{"name": name, "version": "2.0.0"}, {"name": "fastapi"}],
        }
    )


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    directory = tmp_path / "release"
    directory.mkdir()
    (directory / "silene-server-2.0.0-linux-x86_64.tar.gz").write_bytes(b"archive")
    (directory / "silene-server-2.0.0-linux-x86_64.cdx.json").write_text(_sbom())
    (directory / "silene-image-2.0.0-linux-amd64.cdx.json").write_text(_sbom())
    (directory / "silene_api-2.0.0-py3-none-any.whl").write_bytes(b"wheel")
    assert _bundle("sums", str(directory)).returncode == 0
    return directory


def test_bundle_sums_and_verifies(bundle: Path) -> None:
    sums = (bundle / "SHA256SUMS").read_text()
    assert sums.count("\n") == 4
    digest = hashlib.sha256(b"archive").hexdigest()
    assert f"{digest}  silene-server-2.0.0-linux-x86_64.tar.gz\n" in sums
    result = _bundle("verify", str(bundle))
    assert result.returncode == 0, result.stderr
    # A signature bundle made afterwards is not part of the sums.
    (bundle / "SHA256SUMS.sigstore.json").write_text("{}")
    assert _bundle("verify", str(bundle)).returncode == 0


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda d: (d / "silene_api-2.0.0-py3-none-any.whl").write_bytes(b"x"), "does not match"),
        (lambda d: (d / "extra.txt").write_text("x"), "not listed"),
        (
            lambda d: (d / "silene-server-2.0.0-linux-x86_64.tar.gz").unlink(),
            "listed in SHA256SUMS but missing",
        ),
        (
            lambda d: (d / "SHA256SUMS").write_text(
                (d / "SHA256SUMS").read_text() + f"{'0' * 64}  ../escape\n"
            ),
            "not a plain file name",
        ),
    ],
)
def test_bundle_refuses_tampering(bundle: Path, change: Any, message: str) -> None:
    change(bundle)
    result = _bundle("verify", str(bundle))
    assert result.returncode == 1 and message in result.stderr


def test_bundle_requires_valid_sboms(bundle: Path) -> None:
    (bundle / "silene-server-2.0.0-linux-x86_64.cdx.json").unlink()
    (bundle / "silene-image-2.0.0-linux-amd64.cdx.json").write_text(_sbom("other"))
    assert _bundle("sums", str(bundle)).returncode == 0
    result = _bundle("verify", str(bundle))
    assert result.returncode == 1
    assert "no SBOM silene-server-2.0.0-linux-x86_64.cdx.json" in result.stderr
    assert "silene-api package is not among its components" in result.stderr


# ---------------------------------------------------------------------------
# oci_merge.py: platforms joined by digest, blobs untouched
# ---------------------------------------------------------------------------


def _blob(data: bytes) -> tuple[str, bytes]:
    return "sha256:" + hashlib.sha256(data).hexdigest(), data


def _oci_archive(path: Path, arch: str, *, layer: bytes | None = None) -> str:
    """A minimal single-platform OCI archive as buildx writes it; returns the manifest digest."""
    config_digest, config = _blob(json.dumps({"architecture": arch, "os": "linux"}).encode())
    layer_digest, layer_data = _blob(layer or f"layer-{arch}".encode())
    manifest_digest, manifest = _blob(
        json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": "application/vnd.oci.image.manifest.v1+json",
                "config": {"digest": config_digest, "size": len(config)},
                "layers": [{"digest": layer_digest, "size": len(layer_data)}],
            }
        ).encode()
    )
    index = json.dumps(
        {
            "schemaVersion": 2,
            "manifests": [
                {
                    "mediaType": "application/vnd.oci.image.manifest.v1+json",
                    "digest": manifest_digest,
                    "size": len(manifest),
                }
            ],
        }
    ).encode()
    entries = {
        "oci-layout": b'{"imageLayoutVersion":"1.0.0"}',
        "index.json": index,
        **{
            f"blobs/sha256/{d.split(':')[1]}": data
            for d, data in (
                (config_digest, config),
                (layer_digest, layer_data),
                (manifest_digest, manifest),
            )
        },
    }
    with tarfile.open(path, "w") as tar:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return manifest_digest


def _merge(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", str(RELEASE_DIR / "oci_merge.py"), *args],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def archives(tmp_path: Path) -> Iterator[tuple[Path, Path, str, str]]:
    amd64, arm64 = tmp_path / "amd64.tar", tmp_path / "arm64.tar"
    yield amd64, arm64, _oci_archive(amd64, "amd64"), _oci_archive(arm64, "arm64")


def test_oci_merge_joins_platforms_by_digest(tmp_path: Path, archives: Any) -> None:
    amd64, arm64, amd64_digest, arm64_digest = archives
    out = tmp_path / "layout"
    result = _merge(
        "--out", str(out), "--ref", "2.0.0", "--annotation", "a=b", str(arm64), str(amd64)
    )
    assert result.returncode == 0, result.stderr
    summary = json.loads(result.stdout)
    assert summary["manifests"] == {"linux/amd64": amd64_digest, "linux/arm64": arm64_digest}
    layout = json.loads((out / "index.json").read_text())
    entry = layout["manifests"][0]
    assert entry["digest"] == summary["index_digest"]
    assert entry["annotations"] == {"org.opencontainers.image.ref.name": "2.0.0"}
    blob = (out / "blobs" / "sha256" / entry["digest"].split(":")[1]).read_bytes()
    assert "sha256:" + hashlib.sha256(blob).hexdigest() == entry["digest"]
    index = json.loads(blob)
    assert [m["platform"]["architecture"] for m in index["manifests"]] == ["amd64", "arm64"]
    assert index["annotations"] == {"a": "b"}
    for digest in (amd64_digest, arm64_digest):
        assert (out / "blobs" / "sha256" / digest.split(":")[1]).is_file()
    # Deterministic: the same inputs give the same index digest.
    again = _merge("--out", str(tmp_path / "again"), "--ref", "2.0.0", "--annotation", "a=b",
                   str(amd64), str(arm64))  # fmt: skip
    assert json.loads(again.stdout)["index_digest"] == summary["index_digest"]


def test_oci_merge_refuses_a_platform_twice(tmp_path: Path, archives: Any) -> None:
    amd64, _, _, _ = archives
    other = tmp_path / "other.tar"
    _oci_archive(other, "amd64", layer=b"different")
    result = _merge("--out", str(tmp_path / "layout"), "--ref", "x", str(amd64), str(other))
    assert result.returncode == 1 and "given twice" in result.stderr
    assert not (tmp_path / "layout").exists()


def test_oci_merge_refuses_a_corrupt_blob(tmp_path: Path, archives: Any) -> None:
    amd64, _, _, _ = archives
    with tarfile.open(amd64) as tar:
        members = [(m, tar.extractfile(m).read()) for m in tar.getmembers()]
    corrupt = tmp_path / "corrupt.tar"
    with tarfile.open(corrupt, "w") as tar:
        for member, data in members:
            if member.name.startswith("blobs/") and data.startswith(b"layer"):
                data = b"tampered"
                member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    result = _merge("--out", str(tmp_path / "layout"), "--ref", "x", str(corrupt))
    assert result.returncode == 1 and "does not match its digest" in result.stderr


def test_oci_merge_never_touches_an_existing_directory(tmp_path: Path, archives: Any) -> None:
    amd64, _, _, _ = archives
    out = tmp_path / "layout"
    out.mkdir()
    (out / "keep").write_text("mine")
    result = _merge("--out", str(out), "--ref", "x", str(amd64))
    assert result.returncode == 1 and "not empty" in result.stderr
    assert (out / "keep").read_text() == "mine"


def test_oci_merge_refuses_unsafe_entries(tmp_path: Path) -> None:
    evil = tmp_path / "evil.tar"
    with tarfile.open(evil, "w") as tar:
        info = tarfile.TarInfo("../escape")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    result = _merge("--out", str(tmp_path / "layout"), "--ref", "x", str(evil))
    assert result.returncode == 1 and "unexpected entry" in result.stderr
    assert not (tmp_path / "escape").exists()


# ---------------------------------------------------------------------------
# Backup manifest: the state schema it holds (TST-19 checks it)
# ---------------------------------------------------------------------------


def test_backup_manifest_records_the_state_schema(tmp_path: Path) -> None:
    from app.update import backup

    home = tmp_path / "home"
    (home / "data").mkdir(parents=True)
    layout = backup.Layout(
        home=home,
        config=home / "config" / "silene.yaml",
        state_db=home / "data" / "state.sqlite3",
        mirror_db=home / "data" / "mirror.sqlite3",
    )
    conn = sqlite3.connect(layout.state_db)
    conn.execute("CREATE TABLE schema_version (version INTEGER, name TEXT, applied_at TEXT)")
    conn.executemany("INSERT INTO schema_version VALUES (?, 'm', 'now')", [(1,), (2,), (13,)])
    conn.commit()
    conn.close()
    conn = sqlite3.connect(layout.mirror_db)
    conn.execute("PRAGMA user_version = 4")
    conn.close()
    manifest = backup.verify(backup.create(layout, label="t"))
    assert manifest["schema_versions"] == {"state.sqlite3": 13, "mirror.sqlite3": 4}


# ---------------------------------------------------------------------------
# Scripts and documentation
# ---------------------------------------------------------------------------


def test_release_scripts_are_executable() -> None:
    assert {p.name for p in SHELL_SCRIPTS} == {
        "build-image.sh",
        "check-environment.sh",
        "dry-run.sh",
        "github-release.sh",
        "install-tools.sh",
        "plan.sh",
        "previous-archive.sh",
        "push-image.sh",
        "registry-state.sh",
        "sbom.sh",
    }
    for script in [*SHELL_SCRIPTS, ROOT / "scripts" / "docker-e2e.sh"]:
        assert os.access(script, os.X_OK), script


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_release_scripts_pass_shellcheck() -> None:
    scripts = [*map(str, SHELL_SCRIPTS), str(ROOT / "scripts" / "docker-e2e.sh")]
    result = subprocess.run(["shellcheck", *scripts], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout


def test_make_target_and_docs() -> None:
    assert "release-dry-run:" in (ROOT / "Makefile").read_text(encoding="utf-8")
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert "## Verifying a release" in install
    for word in (
        "SHA256SUMS.sigstore.json",
        "sha256sum -c SHA256SUMS",
        ".cdx.json",
        "gh attestation verify",
    ):
        assert word in install, word
