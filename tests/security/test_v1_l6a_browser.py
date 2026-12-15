"""Lot L6-a: the browser and accessibility harness, and the shared layout (I-9).

What the browser suite (``tests/browser``, marker ``browser``) cannot
check for itself, and what must hold even where no browser runs:

* axe-core is the pinned, vendored file, under its MPL-2.0 licence, and
  never travels with Silene (wheel, sdist, image, archives);
* ``playwright`` is a hash-locked development dependency, pinned on the
  sandbox's browser build, and the ``browser`` marker is registered;
* the CI ``browser`` job installs Chromium, cannot skip the suite, keeps
  the axe report as an artifact and is a release gate (``release.yml``
  calls ``ci.yml``);
* the shared layout: a skip link to ``<main>`` first, a visible focus
  style, the page's language on ``<html>`` and on the language links,
  ``aria-current`` in the navigation and the wizards, labelled form
  controls, no button nested in a link, no automatic refresh.
"""

from __future__ import annotations

import ast
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from tests.browser._axe import AXE_PATH, AXE_SHA256, AXE_VERSION, TAGS, VENDOR, digest

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - Python 3.10
    import tomli as tomllib

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "app" / "admin_ui" / "templates"
WORKFLOWS = ROOT / ".github" / "workflows"
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")

SIGNED_IN_PAGES = (
    "/admin/ui",
    "/admin/ui/config",
    "/admin/ui/network",
    "/admin/ui/mapping",
    "/admin/ui/keys",
    "/admin/ui/imports",
    "/admin/ui/usage",
    "/admin/ui/help",
    "/admin/ui/setup",
    "/admin/ui/setup/backend",
    "/admin/ui/setup/connect",
)


def _workflow(name: str) -> dict[Any, Any]:
    data: dict[Any, Any] = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    # YAML 1.1 reads the ``on`` key as the boolean True.
    if True in data:
        data["on"] = data.pop(True)
    return data


# ---------------------------------------------------------------------------
# axe-core, vendored
# ---------------------------------------------------------------------------


def test_axe_is_the_pinned_release() -> None:
    assert digest() == AXE_SHA256
    head = AXE_PATH.read_text(encoding="utf-8")[:200]
    assert f"axe v{AXE_VERSION}" in head
    assert "Mozilla Public" in head
    assert TAGS == ("wcag2a", "wcag2aa", "wcag21aa", "wcag22aa")


def test_axe_keeps_its_licences() -> None:
    licence = (VENDOR / "LICENSE").read_text(encoding="utf-8")
    assert licence.startswith("Mozilla Public License, version 2.0")
    assert "MIT License" in (VENDOR / "LICENSE-3RD-PARTY.txt").read_text(encoding="utf-8")
    assert sorted(p.name for p in VENDOR.iterdir()) == [
        "LICENSE",
        "LICENSE-3RD-PARTY.txt",
        "axe.min.js",
    ]


def test_a_tampered_axe_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.browser import _axe

    altered = tmp_path / "axe.min.js"
    altered.write_bytes(AXE_PATH.read_bytes() + b"\n")
    monkeypatch.setattr(_axe, "AXE_PATH", altered)
    _axe.axe_source.cache_clear()
    try:
        with pytest.raises(AssertionError, match="is not axe-core"):
            _axe.axe_source()
    finally:
        _axe.axe_source.cache_clear()


def test_axe_is_never_distributed() -> None:
    """Not in the wheel or sdist, the image or the archives (I-9)."""
    find = PYPROJECT["tool"]["setuptools"]["packages"]["find"]
    assert find["include"] == ["app*"]
    data = PYPROJECT["tool"]["setuptools"]["package-data"]
    assert all(not glob.startswith("tests") for globs in data.values() for glob in globs)
    assert not (ROOT / "MANIFEST.in").exists()
    # The image's build context leaves tests/ out; the server archive and
    # the installers are built from the wheel.
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "tests" in ignored
    for script in ("scripts/server-archive/build.sh",):
        assert "tests/browser" not in (ROOT / script).read_text(encoding="utf-8")


def test_hooks_never_rewrite_the_vendored_files() -> None:
    """A whitespace or end-of-file fixer would break the pinned digest."""
    config = yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    assert re.search(config["exclude"], "tests/browser/vendor/axe.min.js")
    attributes = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "tests/browser/vendor/** -text" in attributes.splitlines()


# ---------------------------------------------------------------------------
# Playwright and the marker
# ---------------------------------------------------------------------------


def test_playwright_is_a_locked_dev_dependency() -> None:
    dev = PYPROJECT["project"]["optional-dependencies"]["dev"]
    assert "playwright==1.63.0" in dev
    assert all("playwright" not in d for d in PYPROJECT["project"]["dependencies"])
    lock = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    block = lock.split("playwright==1.63.0 \\\n", 1)[1].split("\n    # via", 1)[0]
    assert block.count("--hash=sha256:") >= 3
    assert "playwright" not in (ROOT / "requirements.txt").read_text(encoding="utf-8")


def test_the_browser_marker_is_registered_and_carried() -> None:
    markers = PYPROJECT["tool"]["pytest"]["ini_options"]["markers"]
    assert any(m.startswith("browser:") for m in markers)
    modules = sorted((ROOT / "tests" / "browser").glob("test_*.py"))
    assert modules
    for module in modules:
        tree = ast.parse(module.read_text(encoding="utf-8"))
        marks = [
            ast.unparse(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)
        ]
        # The marker alone, or first of a list (a qualification module
        # also carries ``qualification`` and its skip condition).
        assert len(marks) == 1, module.name
        assert marks[0] == "pytest.mark.browser" or marks[0].startswith("[pytest.mark.browser,"), (
            module.name
        )


def test_the_browser_suite_never_uses_testclient() -> None:
    for module in (ROOT / "tests" / "browser").glob("*.py"):
        text = module.read_text(encoding="utf-8")
        assert "fastapi.testclient" not in text and "TestClient(" not in text, module.name


# ---------------------------------------------------------------------------
# CI: the browser job, a release gate
# ---------------------------------------------------------------------------


def test_the_ci_browser_job_runs_the_suite_with_chromium() -> None:
    ci = _workflow("ci.yml")
    job = ci["jobs"]["browser"]
    assert job["runs-on"] == "ubuntu-24.04"
    assert "if" not in job
    steps = job["steps"]
    for step in steps:
        if "uses" in step:
            assert SHA_PIN.match(step["uses"]), step["uses"]
    runs = "\n".join(str(step.get("run", "")) for step in steps)
    assert "lock-constraints.sh" in runs
    assert "playwright install --with-deps chromium" in runs
    suite = next(s for s in steps if "pytest" in str(s.get("run", "")))
    assert "-m browser" in suite["run"] and "tests/browser" in suite["run"]
    assert suite["env"]["SILENE_TEST_BROWSER"] == "required"
    report = suite["env"]["SILENE_AXE_REPORT_DIR"]
    upload = next(s for s in steps if "upload-artifact" in str(s.get("uses", "")))
    assert upload["if"] == "always()"
    assert upload["with"]["path"].rstrip("/") == report.rstrip("/")


def test_the_browser_job_gates_the_release() -> None:
    release = _workflow("release.yml")
    assert release["jobs"]["ci"]["uses"] == "./.github/workflows/ci.yml"
    assert "ci" in release["jobs"]["gates"]["needs"]
    # The release calls ci.yml with skip-docker-e2e only: nothing skips
    # the browser job.
    assert release["jobs"]["ci"]["with"] == {"skip-docker-e2e": True}
    assert "inputs" not in str(_workflow("ci.yml")["jobs"]["browser"])


# ---------------------------------------------------------------------------
# The shared layout, as served
# ---------------------------------------------------------------------------


class _Page(HTMLParser):
    """The facts of a page the layout tests read."""

    def __init__(self) -> None:
        super().__init__()
        self.html_lang: str | None = None
        self.first_body_child: tuple[str, dict[str, str | None]] | None = None
        self.in_body = False
        self.main: dict[str, str | None] | None = None
        self.links: list[dict[str, str | None]] = []
        self.styles: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "html":
            self.html_lang = a.get("lang")
        elif tag == "body":
            self.in_body = True
        elif self.in_body and self.first_body_child is None:
            self.first_body_child = (tag, a)
        if tag == "main":
            self.main = a
        if tag == "a":
            self.links.append(a)
        if a.get("style") is not None:
            self.styles.append(tag)


def _parse(text: str) -> _Page:
    page = _Page()
    page.feed(text)
    return page


@pytest.mark.parametrize("lang", ["fr", "en"])
@pytest.mark.parametrize("path", SIGNED_IN_PAGES)
def test_every_page_starts_with_a_skip_link_to_main(
    client: TestClient, admin_ui_session: str, path: str, lang: str
) -> None:
    response = client.get(path, params={"lang": lang})
    assert response.status_code == 200, path
    page = _parse(response.text)
    assert page.html_lang == lang
    assert page.first_body_child is not None
    tag, attrs = page.first_body_child
    assert (tag, attrs.get("href"), attrs.get("class")) == ("a", "#main", "skip-link")
    assert page.main is not None and page.main.get("id") == "main"
    assert page.main.get("tabindex") == "-1"
    # The CSP (style-src 'self') drops inline styles: none is relied on.
    assert page.styles == []
    # The other language is named in its own language.
    other = "en" if lang == "fr" else "fr"
    switch = [a for a in page.links if a.get("href") == f"?lang={other}"]
    assert switch and switch[0].get("lang") == other and switch[0].get("hreflang") == other


def test_the_login_page_has_the_skip_link_too(client: TestClient) -> None:
    page = _parse(client.get("/admin/login", params={"lang": "fr"}).text)
    assert page.html_lang == "fr"
    assert page.first_body_child is not None
    assert page.first_body_child[1].get("href") == "#main"


@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/admin/ui", "/admin/ui"),
        ("/admin/ui/keys", "/admin/ui/keys"),
        ("/admin/ui/setup", "/admin/ui/setup"),
        ("/admin/ui/setup/connect", "/admin/ui/setup"),
    ],
)
def test_the_navigation_marks_the_current_page(
    client: TestClient, admin_ui_session: str, path: str, current: str
) -> None:
    page = _parse(client.get(path).text)
    marked = {a.get("href"): a.get("aria-current") for a in page.links if a.get("aria-current")}
    expected = "page" if path == current else "true"
    assert marked == {current: expected}


def test_the_wizards_mark_the_current_step(client: TestClient, admin_ui_session: str) -> None:
    for path in ("/admin/ui/setup/backend", "/admin/ui/setup/connect", "/admin/ui/setup"):
        text = client.get(path).text
        steps = re.search(r'<ol class="wizard-steps"[^>]*>(.*?)</ol>', text, re.S)
        assert steps is not None, path
        assert steps.group(1).count('aria-current="step"') == 1, path


def test_the_focus_is_always_visible() -> None:
    css = (ROOT / "app" / "admin_ui" / "static" / "admin.css").read_text(encoding="utf-8")
    focus = re.search(r":focus-visible\s*\{([^}]*)\}", css)
    assert focus is not None
    assert re.search(r"outline:\s*[1-9]\d*px solid", focus.group(1))
    assert "outline: none" not in css.replace("main:focus { outline: none; }", "")
    assert re.search(r"\.skip-link:focus\s*\{", css)


# ---------------------------------------------------------------------------
# The templates themselves
# ---------------------------------------------------------------------------


class _Controls(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.open: list[str] = []
        self.label_for: set[str] = set()
        self.controls: list[tuple[str, dict[str, str | None], bool]] = []
        self.nested: list[tuple[int, int]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "label" and a.get("for"):
            self.label_for.add(str(a["for"]))
        if tag in {"button", "input", "select", "textarea"} and "a" in self.open:
            self.nested.append(self.getpos())
        if tag in {"input", "select", "textarea"} and a.get("type") not in {
            "hidden",
            "submit",
            "button",
            "reset",
        }:
            self.controls.append((tag, a, "label" in self.open))
        if tag not in {"input", "meta", "link", "br", "img", "hr"}:
            self.open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.open:
            del self.open[len(self.open) - 1 - self.open[::-1].index(tag)]


TEMPLATE_FILES = sorted(TEMPLATES.rglob("*.html"))


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=lambda p: str(p.relative_to(TEMPLATES)))
def test_no_control_in_a_link_and_every_control_labelled(template: Path) -> None:
    parsed = _Controls()
    parsed.feed(template.read_text(encoding="utf-8"))
    assert parsed.nested == [], f"button or field inside <a> at {parsed.nested}"
    for tag, attrs, wrapped in parsed.controls:
        labelled = (
            wrapped
            or attrs.get("aria-label")
            or attrs.get("aria-labelledby")
            or attrs.get("id") in parsed.label_for
        )
        assert labelled, (template.name, tag, attrs)


@pytest.mark.parametrize("template", TEMPLATE_FILES, ids=lambda p: str(p.relative_to(TEMPLATES)))
def test_no_page_refreshes_on_its_own(template: Path) -> None:
    """WCAG 2.2.1: the operator decides when a page reloads (axe ``meta-refresh``)."""
    assert 'http-equiv="refresh"' not in template.read_text(encoding="utf-8")
