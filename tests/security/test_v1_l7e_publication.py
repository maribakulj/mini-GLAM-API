"""Lot L7-e, part 1: a conformant publication chain (decisions I-20 to I-23, I-25, I-30).

``release.yml`` only runs in GitHub Actions, and its signed and publishing
paths only on a pushed tag once the maintainer has set up the ``release``
environment and the signing services. These tests pin what must hold
statically, and run the scripts the publishing jobs call against fakes of
``gh``, ``cosign``, ``skopeo`` and ``docker`` (``tests/_release_fakes.py``)
and GitHub's documented answers (``tests/fixtures/github``):

- the tag push is the only publishing path, a dispatch has no input and is
  always a dry run (I-20);
- one ``publish`` job and the two signing jobs alone name the protected
  ``release`` environment, whose protection ``plan`` checks first (I-22);
- the GitHub release is a draft, verified, then published (I-21), and a
  re-run of the failed jobs is idempotent (I-20);
- TST-19 reads the reference repository, verifies the previous release
  with cosign, and fails when it is missing (I-23);
- the installers are signed after approval, outside ``desktop``, by
  SignPath and Developer ID, then install-tested signed (I-25, I-30).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._release_fakes import Fakes

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE_DIR = ROOT / "scripts" / "release"
FIXTURES = ROOT / "tests" / "fixtures" / "github"
REPOSITORY = "maribakulj/mini-GLAM-API"
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY = f"https://github.com/{REPOSITORY}/.github/workflows/release.yml@refs/tags/"
SIGNING_JOBS = {"sign-windows", "sign-macos"}
ENVIRONMENT_JOBS = SIGNING_JOBS | {"publish"}
SIGNED_INSTALL_TESTS = {"install-test-windows-signed", "install-test-macos-signed"}
PUSH = "github.event_name == 'push'"
TAG = "startsWith(github.ref, 'refs/tags/v')"
PUBLISH = "needs.plan.outputs.publish == 'true'"
OWNER = "github.repository_owner == 'maribakulj'"


def _workflow(name: str) -> dict[str, Any]:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    if True in data:  # PyYAML reads ``on`` as True
        data["on"] = data.pop(True)
    return data


RELEASE = _workflow("release.yml")
JOBS: dict[str, dict[str, Any]] = RELEASE["jobs"]
TEXT = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")


def _steps(job: str) -> list[dict[str, Any]]:
    return list(JOBS[job].get("steps", []))


def _index(job: str, needle: str) -> int:
    for i, step in enumerate(_steps(job)):
        if needle in json.dumps(step):
            return i
    raise AssertionError(f"no step of {job} mentions {needle!r}")


def _needs(job: str) -> set[str]:
    needs = JOBS[job].get("needs", [])
    return {needs} if isinstance(needs, str) else set(needs)


@pytest.fixture
def fakes(tmp_path: Path) -> Fakes:
    if shutil.which("bash") is None:
        pytest.skip("bash not installed")
    return Fakes(tmp_path / "fakes")


def _run(script: str, *args: str, env: dict[str, str], cwd: Path | None = None) -> Any:
    return subprocess.run(
        ["bash", str(RELEASE_DIR / script), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        cwd=cwd,
    )


# ---------------------------------------------------------------------------
# I-20: the tag push is the only publishing path
# ---------------------------------------------------------------------------


def test_dispatch_has_no_input() -> None:
    assert RELEASE["on"]["workflow_dispatch"] in (None, {})
    assert "dry_run" not in TEXT and "DRY_RUN" not in TEXT and "inputs." not in TEXT


def test_publishing_and_signing_jobs_require_a_pushed_tag() -> None:
    for name in ENVIRONMENT_JOBS:
        condition = " ".join(str(JOBS[name]["if"]).split())
        for part in (PUBLISH, PUSH, TAG, OWNER):
            assert part in condition, (name, part)
    # The signed install tests run only after their signing job succeeded.
    for name in SIGNED_INSTALL_TESTS:
        assert "if" not in JOBS[name]
        assert _needs(name) & SIGNING_JOBS


def test_plan_reads_no_dry_run_any_more() -> None:
    plan = (RELEASE_DIR / "plan.sh").read_text(encoding="utf-8")
    assert "DRY_RUN" not in plan and "dry_run" not in plan
    step = next(s for s in _steps("plan") if s.get("id") == "plan")
    assert "DRY_RUN" not in json.dumps(step)


# ---------------------------------------------------------------------------
# I-22: one publish job, the release environment and its check
# ---------------------------------------------------------------------------


def test_publish_merges_image_and_release() -> None:
    assert "publish-image" not in JOBS and "github-release" not in JOBS
    publish = json.dumps(JOBS["publish"])
    for fragment in ("push-image.sh", "cosign sign --yes --recursive", "github-release.sh"):
        assert fragment in publish, fragment
    assert JOBS["publish"]["permissions"] == {
        "contents": "write",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }


def test_release_environment_only_on_publish_and_signing_jobs() -> None:
    named = {name for name, job in JOBS.items() if "environment" in job}
    assert named == ENVIRONMENT_JOBS
    for name in named:
        assert JOBS[name]["environment"] == "release", name
    # Nothing names it before plan checked it: every such job needs plan.
    for name in named:
        assert "plan" in _needs(name), name


def test_no_secret_outside_environment_jobs_but_github_token() -> None:
    for name, job in JOBS.items():
        secrets = set(re.findall(r"secrets\.([A-Z0-9_]+)", json.dumps(job)))
        if name in SIGNING_JOBS:
            assert secrets, name
        elif name == "publish":
            assert secrets == {"GITHUB_TOKEN"}, secrets
        else:
            assert not secrets - {"GITHUB_TOKEN"}, (name, secrets)
            assert not secrets, (name, secrets)  # not even the token
    for name in SIGNING_JOBS:
        for step in _steps(name):
            assert "secrets." not in str(step.get("run", "")), (name, step.get("name"))
            assert "secrets." not in str(step.get("if", "")), (name, step.get("name"))


def test_plan_checks_the_environment_before_anything_names_it() -> None:
    steps = _steps("plan")
    check = _index("plan", "check-environment.sh")
    assert _index("plan", "plan.sh") < check
    condition = steps[check]["if"]
    assert "steps.plan.outputs.publish == 'true'" in condition and OWNER in condition
    assert JOBS["plan"]["permissions"] == {"contents": "read", "actions": "read"}
    summary = json.dumps(steps[_index("plan", "GITHUB_STEP_SUMMARY")])
    assert "approval" in summary and "release" in summary


def _environment(fakes: Fakes, fixture: str | None, *, status: int = 200) -> Any:
    endpoint = f"repos/{REPOSITORY}/environments/release"
    if fixture is not None:
        body = json.loads((FIXTURES / fixture).read_text(encoding="utf-8"))
        fakes.route("GET", endpoint, body, status)
    elif status != 404:
        fakes.route("GET", endpoint, None, status)
    return _run("check-environment.sh", env=fakes.env(GITHUB_REPOSITORY=REPOSITORY))


def test_check_environment_accepts_a_protected_environment(fakes: Fakes) -> None:
    result = _environment(fakes, "environment-release-protected.json")
    assert result.returncode == 0, result.stderr
    assert "maribakulj" in result.stdout and "restricted" in result.stdout
    assert fakes.calls("gh") == [["gh", "api", f"repos/{REPOSITORY}/environments/release"]]


@pytest.mark.parametrize(
    ("fixture", "status", "message"),
    [
        (None, 404, "does not exist"),
        (None, 403, "actions: read"),
        ("environment-release-no-reviewer.json", 200, "no required reviewer"),
        ("environment-release-empty-reviewers.json", 200, "no required reviewer"),
        ("environment-release-unrestricted.json", 200, "not restricted"),
        ("environment-release-protected-branches.json", 200, "not restricted"),
        ("environment-release-bare.json", 200, "protection rules are not readable"),
    ],
)
def test_check_environment_refuses_an_unprotected_one(
    fakes: Fakes, fixture: str | None, status: int, message: str
) -> None:
    result = _environment(fakes, fixture, status=status)
    assert result.returncode == 1
    assert message in result.stderr
    assert "Environments" in result.stderr or status == 403


# ---------------------------------------------------------------------------
# plan.sh: publication, signing variables, TST-19 from the reference repository
# ---------------------------------------------------------------------------


def _plan(fakes: Fakes, tmp_path: Path, releases: Any = None, **env: str) -> Any:
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    (root / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "2.0.0"\n')
    if releases is None:
        releases = json.loads((FIXTURES / "releases-reference.json").read_text())
    fakes.route("GET", f"repos/{REPOSITORY}/releases?per_page=100", releases)
    return _run("plan.sh", env=fakes.env(RELEASE_ROOT=str(root), **env))


def _parse(result: Any) -> dict[str, str]:
    assert result.returncode == 0, result.stderr
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


ON_TAG = {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "v2.0.0"}


@pytest.mark.parametrize("dry_run", [None, "true", "false"])
def test_plan_never_publishes_a_dispatch(fakes: Fakes, tmp_path: Path, dry_run: str | None) -> None:
    extra = {"DRY_RUN": dry_run} if dry_run else {}
    plan = _parse(_plan(fakes, tmp_path, GITHUB_EVENT_NAME="workflow_dispatch", **ON_TAG, **extra))
    assert plan["publish"] == "false"
    assert plan["sign_windows"] == plan["sign_macos"] == "false"


def test_plan_publishes_a_pushed_tag(fakes: Fakes, tmp_path: Path) -> None:
    plan = _parse(_plan(fakes, tmp_path, GITHUB_EVENT_NAME="push", **ON_TAG))
    assert (plan["publish"], plan["tag"], plan["image"]) == (
        "true",
        "v2.0.0",
        "ghcr.io/maribakulj/silene",
    )


def test_plan_tst19_reads_the_reference_repository(fakes: Fakes, tmp_path: Path) -> None:
    plan = _parse(
        _plan(fakes, tmp_path, GITHUB_EVENT_NAME="push", GITHUB_REPOSITORY_OWNER="Fork", **ON_TAG)
    )
    # Published final releases only: not the draft v3.0.0, not the rc, not v2.0.0 itself.
    assert (plan["tst19"], plan["previous_tag"], plan["previous_version"]) == (
        "run",
        "v1.10.0",
        "1.10.0",
    )
    assert plan["tst19_repository"] == REPOSITORY
    assert plan["tst19_image"] == "ghcr.io/maribakulj/silene"
    assert plan["image"] == "ghcr.io/fork/silene"  # where this run would publish
    assert plan["previous_identity"] == IDENTITY + "v1.10.0"
    assert fakes.calls("gh") == [
        ["gh", "api", "--paginate", f"repos/{REPOSITORY}/releases?per_page=100"]
    ]
    branch = _parse(_plan(fakes, tmp_path, GITHUB_EVENT_NAME="pull_request"))
    assert branch["previous_tag"] == "v2.0.0"


def test_plan_skips_tst19_only_before_the_first_release(fakes: Fakes, tmp_path: Path) -> None:
    plan = _parse(_plan(fakes, tmp_path, releases=[], GITHUB_EVENT_NAME="push", **ON_TAG))
    assert (plan["tst19"], plan["previous_tag"], plan["previous_identity"]) == ("skip", "", "")
    assert plan["tst19_reason"].startswith("first release")


def test_plan_fails_when_the_releases_cannot_be_listed(fakes: Fakes, tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "pyproject.toml").write_text('version = "2.0.0"\n')
    fakes.route("GET", f"repos/{REPOSITORY}/releases?per_page=100", None, 502)
    result = _run("plan.sh", env=fakes.env(RELEASE_ROOT=str(root)))
    assert result.returncode == 1 and "cannot list the releases" in result.stderr


@pytest.mark.parametrize(
    ("variables", "windows", "macos"),
    [
        ({}, "false", "false"),
        (
            {
                "SIGNPATH_ORGANIZATION_ID": "org",
                "SIGNPATH_PROJECT_SLUG": "silene",
                "SIGNPATH_SIGNING_POLICY_SLUG": "release-signing",
            },
            "true",
            "false",
        ),
        ({"MACOS_SIGNING": "developer-id"}, "false", "true"),
    ],
)
def test_plan_signing_follows_the_variables_on_a_publishing_run(
    fakes: Fakes, tmp_path: Path, variables: dict[str, str], windows: str, macos: str
) -> None:
    plan = _parse(_plan(fakes, tmp_path, GITHUB_EVENT_NAME="push", **ON_TAG, **variables))
    assert (plan["sign_windows"], plan["sign_macos"]) == (windows, macos)
    dry = _parse(_plan(fakes, tmp_path, GITHUB_EVENT_NAME="pull_request", **variables))
    assert (dry["sign_windows"], dry["sign_macos"]) == ("false", "false")


@pytest.mark.parametrize(
    ("variables", "message"),
    [
        ({"SIGNPATH_PROJECT_SLUG": "silene"}, "must be set together"),
        ({"MACOS_SIGNING": "yes"}, "developer-id only"),
    ],
)
def test_plan_refuses_inconsistent_signing_variables(
    fakes: Fakes, tmp_path: Path, variables: dict[str, str], message: str
) -> None:
    result = _plan(fakes, tmp_path, GITHUB_EVENT_NAME="push", **ON_TAG, **variables)
    assert result.returncode == 1 and message in result.stderr


# ---------------------------------------------------------------------------
# I-21 and I-20: draft, verify, publish; idempotent re-run
# ---------------------------------------------------------------------------


def test_publish_steps_draft_then_verify_then_publish_last() -> None:
    steps = _steps("publish")
    order = [
        _index("publish", "bundle.py sums release"),
        _index("publish", "github-release.sh preflight"),
        _index("publish", "docker login ghcr.io"),
        _index("publish", "registry-state.sh"),
        _index("publish", "cosign sign --yes --recursive"),
        _index("publish", "cosign sign-blob"),
        _index("publish", "github-release.sh draft"),
        _index("publish", "github-release.sh verify"),
        _index("publish", "github-release.sh publish"),
    ]
    assert order == sorted(order), order
    assert order[-1] == len(steps) - 1
    assert "softprops/action-gh-release" not in TEXT and "draft: false" not in TEXT


def test_publish_pushes_the_image_once() -> None:
    push = json.dumps(_steps("publish")[_index("publish", "registry-state.sh")])
    assert '\\"$state\\" = absent' in push and "not pushed again" in push
    assert "VERIFIED_DIGEST" in push


def _bundle(directory: Path) -> Path:
    directory.mkdir()
    (directory / "silene-server-2.0.0-linux-x86_64.tar.gz").write_bytes(b"archive")
    (directory / "silene-2.0.0-preview-windows-x64.msi").write_bytes(b"msi")
    lines = [
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
        for p in sorted(directory.iterdir())
    ]
    (directory / "SHA256SUMS").write_text("".join(lines))
    (directory / "SHA256SUMS.sigstore.json").write_text("{}")
    (directory / "silene-server-2.0.0-linux-x86_64.tar.gz.sigstore.json").write_text("{}")
    return directory


def _release(fakes: Fakes, *args: str, **env: str) -> Any:
    return _run("github-release.sh", *args, env=fakes.env(GITHUB_REPOSITORY=REPOSITORY, **env))


def test_release_draft_verify_publish(fakes: Fakes, tmp_path: Path) -> None:
    bundle = _bundle(tmp_path / "release")
    notes = tmp_path / "notes.md"
    notes.write_text("Notes\n")
    fakes.set_releases(
        [
            {"id": 7, "tag_name": "v2.0.0", "draft": True, "prerelease": False, "assets": []},
            {"id": 8, "tag_name": "v1.0.0", "draft": False, "prerelease": False, "assets": []},
        ]
    )
    assert _release(fakes, "preflight", "v2.0.0").returncode == 0
    draft = _release(fakes, "draft", "v2.0.0", str(bundle), str(notes), "false")
    assert draft.returncode == 0, draft.stderr
    release_id = int(draft.stdout.strip())
    releases = {r["id"]: r for r in fakes.releases()}
    assert 7 not in releases  # the leftover draft of a failed attempt is gone
    created = releases[release_id]
    assert created["draft"] is True and created["body"] == "Notes\n"
    assert created["make_latest"] == "false"
    assert len(created["assets"]) == 5

    verify = _release(fakes, "verify", str(release_id), "v2.0.0", str(bundle))
    assert verify.returncode == 0, verify.stderr
    verified = [c for c in fakes.calls("cosign") if c[1] == "verify-blob"]
    assert len(verified) == 2
    for call in verified:
        assert call[call.index("--certificate-identity") + 1] == IDENTITY + "v2.0.0"
        assert call[call.index("--certificate-oidc-issuer") + 1] == ISSUER
    # Downloaded by the release's id, never by tag.
    downloads = [c for c in fakes.calls("gh") if "Accept: application/octet-stream" in c]
    assert len(downloads) == 5
    listed = [c for c in fakes.calls("gh") if f"releases/{release_id}/assets" in " ".join(c)]
    assert listed

    published = _release(fakes, "publish", str(release_id), "false")
    assert published.returncode == 0, published.stderr
    final = {r["id"]: r for r in fakes.releases()}[release_id]
    assert final["draft"] is False and final["make_latest"] == "true"
    # A second attempt finds it published and refuses to touch it.
    again = _release(fakes, "preflight", "v2.0.0")
    assert again.returncode == 1 and "already published" in again.stderr
    redraft = _release(fakes, "draft", "v2.0.0", str(bundle), str(notes), "false")
    assert redraft.returncode == 1 and len(fakes.releases()) == 2


def test_a_prerelease_is_never_latest(fakes: Fakes, tmp_path: Path) -> None:
    fakes.set_releases(
        [{"id": 5, "tag_name": "v2.0.0-rc.1", "draft": True, "prerelease": True, "assets": []}]
    )
    result = _release(fakes, "publish", "5", "true")
    assert result.returncode == 0, result.stderr
    final = fakes.releases()[0]
    assert (final["draft"], final["prerelease"], final["make_latest"]) == (False, True, "false")


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({"FAKE_GH_CORRUPT": "silene-2.0.0-preview-windows-x64.msi"}, "differs from the bundle"),
        ({"FAKE_GH_DROP": "SHA256SUMS.sigstore.json"}, "differ from the release bundle"),
        ({"FAKE_COSIGN_EXIT": "1"}, "does not verify"),
    ],
)
def test_verify_refuses_a_draft_that_is_not_the_bundle(
    fakes: Fakes, tmp_path: Path, env: dict[str, str], message: str
) -> None:
    bundle = _bundle(tmp_path / "release")
    notes = tmp_path / "notes.md"
    notes.write_text("Notes\n")
    draft = _release(fakes, "draft", "v2.0.0", str(bundle), str(notes), "false", **env)
    assert draft.returncode == 0, draft.stderr
    release_id = draft.stdout.strip()
    result = _release(fakes, "verify", release_id, "v2.0.0", str(bundle), **env)
    assert result.returncode == 1 and message in result.stderr
    assert fakes.releases()[0]["draft"] is True  # nothing published


def test_verify_refuses_a_bundle_whose_sums_do_not_match(fakes: Fakes, tmp_path: Path) -> None:
    bundle = _bundle(tmp_path / "release")
    (bundle / "silene-2.0.0-preview-windows-x64.msi").write_bytes(b"swapped after the sums")
    notes = tmp_path / "notes.md"
    notes.write_text("Notes\n")
    release_id = _release(fakes, "draft", "v2.0.0", str(bundle), str(notes), "false").stdout
    result = _release(fakes, "verify", release_id.strip(), "v2.0.0", str(bundle))
    assert result.returncode == 1 and "SHA256SUMS does not match" in result.stderr


def _registry(fakes: Fakes, tmp_path: Path, manifest: bytes | None, error: str = "") -> Any:
    env: dict[str, str] = {}
    if manifest is not None:
        path = tmp_path / "manifest.json"
        path.write_bytes(manifest)
        env["FAKE_SKOPEO_MANIFEST"] = str(path)
    if error:
        env["FAKE_SKOPEO_ERROR"] = error
    digest = "sha256:" + hashlib.sha256(b'{"index": 1}').hexdigest()
    return _run(
        "registry-state.sh", "ghcr.io/maribakulj/silene", "2.0.0", digest, env=fakes.env(**env)
    )


def test_registry_state_absent_present_or_refused(fakes: Fakes, tmp_path: Path) -> None:
    absent = _registry(fakes, tmp_path, None, "reading manifest 2.0.0: manifest unknown")
    assert (absent.returncode, absent.stdout.strip()) == (0, "absent")
    present = _registry(fakes, tmp_path, b'{"index": 1}')
    assert (present.returncode, present.stdout.strip()) == (0, "present")
    other = _registry(fakes, tmp_path, b'{"index": 2}')
    assert other.returncode == 1
    assert "already published with another content" in other.stderr
    # Any other error is an error, never an absence.
    denied = _registry(fakes, tmp_path, None, "unauthorized: authentication required")
    assert denied.returncode == 1 and "cannot tell" in denied.stderr


def test_signed_installers_replace_the_tested_ones_and_sums_are_recomputed() -> None:
    swap = _index("publish", "bundle.py sums release")
    step = _steps("publish")[swap]
    run = step["run"]
    assert run.index('cp "$file" "release/$name"') < run.index("bundle.py sums release")
    assert run.index("bundle.py sums release") < run.index("bundle.py verify release")
    assert "sha256sum --strict -c SHA256SUMS" in run
    assert "replaces no file of the bundle" in run
    # The provenance and the blob signatures come after the swap.
    assert swap < _index("publish", "subject-checksums") < _index("publish", "cosign sign-blob")
    downloads = [s for s in _steps("publish") if "signed-" in json.dumps(s.get("with", {}))]
    assert {s["if"] for s in downloads} == {
        "needs.plan.outputs.sign_windows == 'true'",
        "needs.plan.outputs.sign_macos == 'true'",
    }


def test_release_notes_say_whether_each_installer_is_signed() -> None:
    notes = json.dumps(_steps("publish")[_index("publish", "release-body.md")])
    assert "preview-windows-x64.msi" in notes and "preview-macos-arm64.pkg" in notes
    assert notes.count("**not signed**") == 2


# ---------------------------------------------------------------------------
# I-23: TST-19 strict
# ---------------------------------------------------------------------------


def test_tst19_has_no_fallback_in_the_workflow() -> None:
    assert "PREVIOUS_REF" not in TEXT and "TST-19 from source" not in TEXT
    assert "fetch-depth: 0" not in TEXT
    e2e = json.dumps(JOBS["docker-e2e"])
    assert "needs.plan.outputs.tst19_image" in e2e and "PREVIOUS_IDENTITY" in e2e
    assert "install-tools.sh" in e2e and "cosign" in e2e
    upgrade = json.dumps(JOBS["archive-upgrade"])
    assert "previous-archive.sh" in upgrade and "needs.plan.outputs.tst19_repository" in upgrade
    assert "GITHUB_REPOSITORY" not in upgrade  # the reference repository, not the run's
    # The only skip is plan's: no earlier release at all.
    for name in ("docker-e2e", "archive-upgrade"):
        runs = "\n".join(str(s.get("run", "")) for s in _steps(name))
        assert runs.count("exit 0") == 1 and 'if [ "$TST19" != run ]' in runs


def _previous_release(fakes: Fakes, tmp_path: Path, *, archive: bool = True) -> Path:
    data = b"previous archive"
    name = "silene-server-1.10.0-linux-x86_64.tar.gz"
    sums = f"{hashlib.sha256(data).hexdigest()}  {name}\n".encode()
    fakes.set_releases(
        [{"id": 41, "tag_name": "v1.10.0", "draft": False, "prerelease": False, "assets": []}]
    )
    if archive:
        fakes.add_asset(41, name, data)
    fakes.add_asset(41, "SHA256SUMS", sums)
    fakes.add_asset(41, "SHA256SUMS.sigstore.json", b"{}")
    return tmp_path / "previous"


def test_previous_archive_is_verified_with_cosign_then_its_sum(
    fakes: Fakes, tmp_path: Path
) -> None:
    out = _previous_release(fakes, tmp_path)
    result = _run(
        "previous-archive.sh", REPOSITORY, "v1.10.0", str(out), env=fakes.env(GH_TOKEN="t")
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"{out}/silene-server-1.10.0-linux-x86_64.tar.gz"
    [verify] = fakes.calls("cosign")
    assert verify[1] == "verify-blob"
    assert verify[verify.index("--certificate-identity") + 1] == IDENTITY + "v1.10.0"
    assert fakes.calls("gh")[0] == ["gh", "api", f"repos/{REPOSITORY}/releases/tags/v1.10.0"]


@pytest.mark.parametrize("case", ["no-archive", "no-release", "bad-signature", "bad-sum"])
def test_previous_archive_missing_or_unverified_fails(
    fakes: Fakes, tmp_path: Path, case: str
) -> None:
    out = _previous_release(fakes, tmp_path, archive=case != "no-archive")
    env = fakes.env()
    if case == "no-release":
        fakes.set_releases([])
    elif case == "bad-signature":
        env["FAKE_COSIGN_EXIT"] = "1"
    elif case == "bad-sum":
        release = fakes.releases()[0]
        asset = next(a for a in release["assets"] if a["name"].endswith(".tar.gz"))
        (fakes.state / "assets" / str(asset["id"])).write_bytes(b"tampered")
    result = _run("previous-archive.sh", REPOSITORY, "v1.10.0", str(out), env=env)
    assert result.returncode == 1, result.stdout
    expected = {
        "no-archive": "has no silene-server-1.10.0-linux-x86_64.tar.gz",
        "no-release": "no published release v1.10.0",
        "bad-signature": "does not verify",
        "bad-sum": "does not match SHA256SUMS",
    }[case]
    assert expected in result.stderr


def _e2e(fakes: Fakes, **env: str) -> Any:
    return subprocess.run(
        ["bash", str(ROOT / "scripts" / "docker-e2e.sh")],
        capture_output=True,
        text=True,
        check=False,
        env=fakes.env(
            IMAGE="silene:release-candidate",
            PREVIOUS_IMAGE="ghcr.io/maribakulj/silene:1.10.0",
            BACKEND_URL="http://127.0.0.1:9",
            **env,
        ),
        timeout=60,
    )


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_tst19_fails_when_the_previous_image_is_missing(fakes: Fakes) -> None:
    result = _e2e(fakes, PREVIOUS_IDENTITY=IDENTITY + "v1.10.0")
    assert result.returncode == 1
    assert "cannot be pulled after 3 attempts" in result.stderr
    assert "package is private" in result.stderr
    assert len([c for c in fakes.calls("docker") if c[1] == "pull"]) == 3
    assert [c[1] for c in fakes.calls("sleep")] == ["15", "30"]
    assert not fakes.calls("cosign")
    # It failed before starting anything.
    assert not [c for c in fakes.calls("docker") if c[1] == "run"]


@pytest.mark.skipif(shutil.which("curl") is None, reason="curl not installed")
def test_tst19_verifies_the_previous_image_by_digest(fakes: Fakes) -> None:
    digest = "ghcr.io/maribakulj/silene@sha256:" + "a" * 64
    env = {"FAKE_DOCKER_PULL": "ok", "FAKE_DOCKER_REPO_DIGEST": digest}
    refused = _e2e(fakes, PREVIOUS_IDENTITY=IDENTITY + "v1.10.0", FAKE_COSIGN_EXIT="1", **env)
    assert refused.returncode == 1 and "does not verify" in refused.stderr
    [call] = fakes.calls("cosign")
    assert call[:2] == ["cosign", "verify"] and call[2] == digest
    assert call[call.index("--certificate-identity") + 1] == IDENTITY + "v1.10.0"
    assert call[call.index("--certificate-oidc-issuer") + 1] == ISSUER
    assert not [c for c in fakes.calls("docker") if c[1] == "run"]


# ---------------------------------------------------------------------------
# I-25, I-30: signing after approval, outside desktop
# ---------------------------------------------------------------------------


def test_desktop_and_every_gate_read_no_secret_and_sign_nothing() -> None:
    for name in set(JOBS) - ENVIRONMENT_JOBS:
        text = json.dumps(JOBS[name])
        assert "secrets." not in text, name
        for word in ("--identity", "notarytool", "security import", "codesign"):
            assert word not in text, (name, word)
    desktop = json.dumps(JOBS["desktop"])
    for word in ("SIGN_", "SignPath", "keychain", "APPLE_"):
        assert word not in desktop, word
    assert set(JOBS["desktop"]["env"]) == {"PLATFORM", "PACKAGE_FORMAT"}


def test_no_signtool_pfx_or_windows_certificate_anywhere() -> None:
    paths = [
        *WORKFLOWS.glob("*.yml"),
        *(p for p in RELEASE_DIR.iterdir() if p.is_file()),
        ROOT / "docs" / "signing.md",
        ROOT / "INSTALL.md",
        ROOT / "README.md",
    ]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        for word in ("signtool", ".pfx", "WINDOWS_CERTIFICATE"):
            assert word not in text, (path.name, word)


def test_signing_jobs_after_every_gate_on_a_publishing_push() -> None:
    windows, macos = JOBS["sign-windows"], JOBS["sign-macos"]
    assert {"plan", "gates", "desktop"} == _needs("sign-windows")
    assert {"plan", "gates"} == _needs("sign-macos")
    assert "vars.SIGNPATH_PROJECT_SLUG != ''" in windows["if"]
    assert "needs.plan.outputs.sign_windows == 'true'" in windows["if"]
    assert "vars.MACOS_SIGNING == 'developer-id'" in macos["if"]
    assert "needs.plan.outputs.sign_macos == 'true'" in macos["if"]
    gates = _needs("gates")
    for gate in ("ci", "image", "docker-e2e", "image-index", "server-archive"):
        assert gate in gates, gate
    for gate in ("archive-upgrade", "wheel", "desktop", "bundle"):
        assert gate in gates, gate
    assert windows["runs-on"] == "ubuntu-24.04" and macos["runs-on"] == "macos-15"
    assert windows["permissions"] == {"contents": "read", "actions": "read"}


def test_signpath_action_is_pinned_and_signs_the_tested_artifact() -> None:
    [step] = [s for s in _steps("sign-windows") if "SignPath" in str(s.get("uses"))]
    action, _, ref = step["uses"].partition("@")
    assert action == "SignPath/github-action-submit-signing-request"
    assert re.fullmatch(r"[0-9a-f]{40}", ref)
    inputs = step["with"]
    assert inputs["api-token"] == "${{ secrets.SIGNPATH_API_TOKEN }}"
    for key, variable in (
        ("organization-id", "SIGNPATH_ORGANIZATION_ID"),
        ("project-slug", "SIGNPATH_PROJECT_SLUG"),
        ("signing-policy-slug", "SIGNPATH_SIGNING_POLICY_SLUG"),
    ):
        assert inputs[key] == f"${{{{ vars.{variable} }}}}"
    assert inputs["github-artifact-id"] == "${{ needs.desktop.outputs.windows-artifact-id }}"
    assert inputs["wait-for-completion"] is True
    desktop = JOBS["desktop"]
    assert "steps.upload.outputs.artifact-id" in desktop["outputs"]["windows-artifact-id"]
    upload = next(s for s in desktop["steps"] if s.get("id") == "upload")
    assert upload["with"]["name"] == "desktop-${{ matrix.name }}"
    check = json.dumps(_steps("sign-windows"))
    assert "osslsigncode extract-signature" in check


def test_the_signed_installers_are_install_tested_before_publish() -> None:
    windows = json.dumps(JOBS["install-test-windows-signed"])
    assert "install-test-windows.ps1" in windows and "Get-AuthenticodeSignature" in windows
    assert "TimeStamperCertificate" in windows
    assert JOBS["install-test-windows-signed"]["runs-on"] == "windows-2025"
    macos = json.dumps(JOBS["install-test-macos-signed"])
    assert "install-test-macos.sh" in macos and "spctl --assess --type install" in macos
    assert JOBS["install-test-macos-signed"]["runs-on"] == "macos-15"
    for name in SIGNED_INSTALL_TESTS:
        assert "environment" not in JOBS[name] and "secrets." not in json.dumps(JOBS[name])
    condition = " ".join(str(JOBS["publish"]["if"]).split())
    assert condition.startswith("${{ !cancelled() && needs.gates.result == 'success'")
    for name in (*SIGNING_JOBS, *SIGNED_INSTALL_TESTS):
        assert name in _needs("publish")
        assert f"needs.{name}.result == 'success'" in condition


def test_macos_signing_left_desktop_for_sign_macos() -> None:
    steps = _steps("sign-macos")
    build = _index("sign-macos", "briefcase build macOS app")
    secrets = [i for i, s in enumerate(steps) if "secrets." in json.dumps(s)]
    assert secrets and build < min(secrets)  # built before any secret is read
    package = steps[_index("sign-macos", "briefcase package macOS app")]["run"]
    for flag in ("-p pkg", '--identity "$APPLE_SIGNING_IDENTITY"', "--installer-identity"):
        assert flag in package, flag
    cleanup = steps[_index("sign-macos", "security delete-keychain")]
    assert cleanup["if"] == "always()"
    for word in ("pkgutil --check-signature", "xcrun stapler validate", "spctl --assess"):
        assert word in json.dumps(steps), word


def test_signpath_artifact_configuration_reference_copy() -> None:
    path = RELEASE_DIR / "signpath-artifact-configuration.xml"
    tree = ET.parse(path)
    ns = "{http://signpath.io/artifact-configuration/v1}"
    root = tree.getroot()
    assert root.tag == f"{ns}artifact-configuration"
    [archive] = list(root)
    assert archive.tag == f"{ns}zip-file"  # a GitHub artifact is a ZIP
    [msi] = list(archive)
    assert msi.tag == f"{ns}msi-file"
    assert msi.get("path") == "silene-*-preview-windows-x64.msi"
    assert msi[-1].tag == f"{ns}authenticode-sign"  # the MSI itself, last
    executables = msi.find(f"{ns}pe-file-set")
    assert executables is not None
    include = executables.find(f"{ns}include")
    assert include is not None and include.get("path") == "**/*.exe"
    assert "signpath-artifact-configuration.xml" in (ROOT / "docs" / "signing.md").read_text()


def test_signing_documentation_follows_the_environment() -> None:
    signing = (ROOT / "docs" / "signing.md").read_text(encoding="utf-8")
    for word in (
        "SIGNPATH_API_TOKEN",
        "SIGNPATH_ORGANIZATION_ID",
        "SIGNPATH_PROJECT_SLUG",
        "SIGNPATH_SIGNING_POLICY_SLUG",
        "MACOS_SIGNING",
        "APPLE_CERTIFICATE_P12",
        "APPLE_INSTALLER_IDENTITY",
        "environment",
        "Required reviewers",
    ):
        assert word in signing, word
    assert "No signing secret at repository level" in signing
    install = (ROOT / "INSTALL.md").read_text(encoding="utf-8")
    for word in ("Re-run failed jobs", "workflow_dispatch", "draft"):
        assert word in install, word
