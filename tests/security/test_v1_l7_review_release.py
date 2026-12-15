"""Review of L7: the publication chain and the deployment examples.

- ``latest`` (image tag and GitHub release) follows the highest published
  final version, never the last one published: a fix for an older line
  does not take it from the newer one;
- every Sigstore verification pins the workflow trigger (``push``) besides
  the identity and the issuer, in the workflow, the scripts and the
  documented commands: a ``workflow_dispatch`` run on a tag ref, which
  carries the same identity, does not verify;
- the jobs that hold the signing secrets install Briefcase and the sdist
  they build by hash, and run actions pinned by commit;
- the Kubernetes example runs the published image, by version.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._release_fakes import Fakes

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE_DIR = ROOT / "scripts" / "release"
REPOSITORY = "maribakulj/mini-GLAM-API"
RELEASE_TEXT = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
RELEASE = yaml.safe_load(RELEASE_TEXT)
JOBS: dict[str, dict[str, Any]] = RELEASE["jobs"]


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    if shutil.which("bash") is None:
        pytest.skip("bash not installed")
    return Fakes(tmp_path / "fakes")


def _release(fakes: Fakes, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(RELEASE_DIR / "github-release.sh"), *args],
        capture_output=True,
        text=True,
        check=False,
        env=fakes.env(GITHUB_REPOSITORY=REPOSITORY),
    )


def _r(id_: int, tag: str, *, draft: bool = False, prerelease: bool = False) -> dict[str, Any]:
    return {"id": id_, "tag_name": tag, "draft": draft, "prerelease": prerelease, "assets": []}


# ---------------------------------------------------------------------------
# latest
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("published", "tag", "expected"),
    [
        ([], "v1.0.0", "true"),
        ([_r(1, "v1.4.2")], "v1.4.3", "true"),
        ([_r(1, "v2.0.0"), _r(2, "v1.4.2")], "v1.4.3", "false"),  # the review's case
        ([_r(1, "v1.10.0")], "v1.9.9", "false"),  # versions, not strings
        ([_r(1, "v1.9.0")], "v1.10.0", "true"),
        ([_r(1, "v3.0.0", draft=True)], "v2.0.0", "true"),  # a draft is not published
        ([_r(1, "v3.0.0-rc.1", prerelease=True)], "v2.0.0", "true"),
        ([_r(1, "v3.0.0", prerelease=True)], "v2.0.0", "true"),
        ([_r(1, "v2.0.0")], "v2.0.0", "true"),  # a re-run of the same version
        ([], "v2.0.0-rc.1", "false"),
    ],
)
def test_latest_is_the_highest_published_final_version(
    fakes: Fakes, published: list[dict[str, Any]], tag: str, expected: str
) -> None:
    fakes.set_releases(published)
    result = _release(fakes, "latest", tag)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == expected


def test_a_fix_for_an_older_line_is_published_without_latest(fakes: Fakes) -> None:
    fakes.set_releases([_r(1, "v2.0.0"), _r(9, "v1.4.3", draft=True)])
    result = _release(fakes, "publish", "9", "false")
    assert result.returncode == 0, result.stderr
    final = {r["id"]: r for r in fakes.releases()}[9]
    assert (final["draft"], final["make_latest"]) == (False, "false")


def test_the_image_takes_latest_from_the_same_rule() -> None:
    push = next(s for s in JOBS["publish"]["steps"] if s.get("id") == "push")["run"]
    assert 'latest=$(scripts/release/github-release.sh latest "$TAG")' in push
    assert 'if [ "$latest" = true ]; then tags+=(latest); fi' in push
    assert 'if [ "$PRERELEASE" = false ]; then tags+=(latest); fi' not in push


# ---------------------------------------------------------------------------
# The workflow trigger is pinned on every verification
# ---------------------------------------------------------------------------

TRIGGER = "--certificate-github-workflow-trigger push"


def _commands(text: str, verb: str) -> list[str]:
    """Each ``cosign <verb>`` command, its continuation lines joined."""
    joined = re.sub(r"\\\n\s*", " ", text)
    return [line for line in joined.splitlines() if re.search(rf"cosign {verb}( |$)", line)]


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/release.yml",
        "scripts/release/github-release.sh",
        "scripts/release/previous-archive.sh",
        "scripts/docker-e2e.sh",
        "INSTALL.md",
    ],
)
def test_every_verification_pins_the_push_trigger(path: str) -> None:
    text = (ROOT / path).read_text(encoding="utf-8")
    commands = [
        c
        for verb in ("verify", "verify-blob", "verify-attestation")
        for c in _commands(text, verb)
        if "--certificate-identity" in c
    ]
    assert commands, path
    for command in commands:
        assert TRIGGER in command, command


def test_the_draft_verification_passes_the_trigger_to_cosign(fakes: Fakes, tmp_path: Path) -> None:
    import hashlib

    bundle = tmp_path / "release"
    bundle.mkdir()
    (bundle / "a.tar.gz").write_bytes(b"a")
    (bundle / "SHA256SUMS").write_text(f"{hashlib.sha256(b'a').hexdigest()}  a.tar.gz\n")
    (bundle / "SHA256SUMS.sigstore.json").write_text("{}")
    notes = tmp_path / "notes.md"
    notes.write_text("n\n")
    draft = _release(fakes, "draft", "v2.0.0", str(bundle), str(notes), "false")
    assert draft.returncode == 0, draft.stderr
    verify = _release(fakes, "verify", draft.stdout.strip(), "v2.0.0", str(bundle))
    assert verify.returncode == 0, verify.stderr
    [call] = [c for c in fakes.calls("cosign") if c[1] == "verify-blob"]
    assert call[call.index("--certificate-github-workflow-trigger") + 1] == "push"


# ---------------------------------------------------------------------------
# Supply chain of the jobs that sign
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("job", ["desktop", "sign-macos"])
def test_briefcase_is_installed_by_hash(job: str) -> None:
    runs = [str(s.get("run", "")) for s in JOBS[job]["steps"]]
    installs = [r for r in runs if "pip install" in r]
    assert installs, job
    for run in installs:
        assert "--require-hashes" in run and "-r scripts/desktop/briefcase-requirements.txt" in run
        assert "--upgrade pip" not in run
    pinned = (ROOT / "scripts" / "desktop" / "briefcase-requirements.txt").read_text()
    requirements = [line for line in pinned.splitlines() if re.match(r"^[a-z0-9]", line)]
    assert requirements
    for line in requirements:
        assert re.match(r"^[a-z0-9._-]+==[^ ;]+", line), line  # every package pinned
    blocks = re.split(r"\n(?=[a-z0-9])", pinned.split("\n\n", 1)[-1])
    for block in blocks:
        if re.match(r"^[a-z0-9]", block):
            assert "--hash=sha256:" in block, block.splitlines()[0]


def test_build_is_installed_by_hash_in_the_wheel_job() -> None:
    """The published wheel and sdist are built by hash-pinned tools only."""
    runs = [str(s.get("run", "")) for s in JOBS["wheel"]["steps"]]
    installs = [r for r in runs if "pip install" in r]
    assert installs
    for run in installs:
        assert "--require-hashes" in run and "-r scripts/release/build-requirements.txt" in run
        assert "--upgrade pip" not in run
    pinned = (ROOT / "scripts" / "release" / "build-requirements.txt").read_text()
    assert re.search(r"^build==1\.6\.1 ", pinned, re.MULTILINE)
    blocks = re.split(r"\n(?=[a-z0-9])", pinned.split("\n\n", 1)[-1])
    packages = [b for b in blocks if re.match(r"^[a-z0-9]", b)]
    assert {b.split("==")[0] for b in packages} >= {"build", "packaging", "pyproject-hooks"}
    for block in packages:
        assert re.match(r"^[a-z0-9._-]+==[^ ;]+", block), block.splitlines()[0]
        assert "--hash=sha256:" in block, block.splitlines()[0]


@pytest.mark.parametrize(
    "job",
    [
        "publish",
        "sign-windows",
        "sign-macos",
        "install-test-windows-signed",
        "install-test-macos-signed",
    ],
)
def test_secret_and_publishing_jobs_run_actions_pinned_by_commit(job: str) -> None:
    uses = [s["uses"] for s in JOBS[job]["steps"] if "uses" in s]
    assert uses, job
    for use in uses:
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", use), use


# ---------------------------------------------------------------------------
# Kubernetes example
# ---------------------------------------------------------------------------


def test_the_kubernetes_example_runs_the_published_image_by_version() -> None:
    documents = list(yaml.safe_load_all((ROOT / "deploy" / "k8s" / "silene.yaml").read_text()))
    images = [
        container["image"]
        for doc in documents
        if doc and doc.get("kind") == "Deployment"
        for container in doc["spec"]["template"]["spec"]["containers"]
    ]
    assert images
    try:
        import tomllib as toml  # Python 3.11+
    except ImportError:  # pragma: no cover - Python 3.10 (tomli, as elsewhere)
        import tomli as toml  # type: ignore[import-not-found]

    project = toml.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    for image in images:
        name, _, version = image.rpartition(":")
        assert name == "ghcr.io/maribakulj/silene", image
        assert version == project, image  # this release, never `latest`
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    assert "ghcr.io/maribakulj/silene:<version>" in install
    assert "mini-GLAM-API:latest" not in json.dumps(documents)
