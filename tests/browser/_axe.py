"""axe-core, vendored and checked, run in a real page (lot L6-a, decision I-9).

``vendor/axe.min.js`` is axe-core ``AXE_VERSION`` as npm publishes it
(``axe-core-<version>.tgz``, its ``axe.min.js``, ``LICENSE`` and
``LICENSE-3RD-PARTY.txt``). It is under MPL-2.0, serves the tests only
and is never distributed: not in the wheel, the sdist, the image or the
archives (``tests/security/test_v1_l6a_browser.py``).

Upgrading: download the tarball from the npm registry, check its
``dist.integrity``, copy the three files, then update ``AXE_VERSION``
and ``AXE_SHA256`` (the SRI of ``axe.min.js`` in the package's own
``sri-history.json`` is the same digest, base64-encoded).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from functools import cache
from pathlib import Path
from typing import Any

VENDOR = Path(__file__).resolve().parent / "vendor"
AXE_PATH = VENDOR / "axe.min.js"
AXE_VERSION = "4.14.1"
AXE_SHA256 = "29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c"

# I-9: the WCAG 2.0 A and AA, 2.1 AA and 2.2 AA rules. ``serious`` and
# ``critical`` violations block; the others are reported.
TAGS = ("wcag2a", "wcag2aa", "wcag21aa", "wcag22aa")
BLOCKING = frozenset({"serious", "critical"})

# Where each page's report is written when set (the CI artifact).
REPORT_DIR_ENV = "SILENE_AXE_REPORT_DIR"


def digest(path: Path | None = None) -> str:
    return hashlib.sha256((path or AXE_PATH).read_bytes()).hexdigest()


@cache
def axe_source() -> str:
    """The vendored script, refused when it is not the pinned one."""
    found = digest()
    if found != AXE_SHA256:
        raise AssertionError(f"{AXE_PATH} is not axe-core {AXE_VERSION}: sha256 {found}")
    return AXE_PATH.read_text(encoding="utf-8")


_RUN = """async (tags) => {
  const results = await axe.run(document, {
    runOnly: {type: 'tag', values: tags},
    resultTypes: ['violations'],
  });
  return {
    version: axe.version,
    url: results.url,
    violations: results.violations.map((v) => ({
      id: v.id,
      impact: v.impact,
      help: v.help,
      helpUrl: v.helpUrl,
      tags: v.tags,
      nodes: v.nodes.map((n) => ({target: n.target, html: n.html, summary: n.failureSummary})),
    })),
  };
}"""


def run_axe(page: Any) -> dict[str, Any]:
    """axe on ``page`` as it is now: ``{version, url, violations}``.

    The script is evaluated through the DevTools protocol, so the page's
    own Content-Security-Policy (no inline script) stays in force.

    The page is audited once loaded, its stylesheet applied: an element
    can be found while the stylesheet is still on its way, and axe then
    measures unstyled controls (a Koha UNIMARC run, 49806456000, saw the
    sign-out buttons at a browser's default 21 px).
    """
    page.wait_for_load_state("load")
    if not page.evaluate("() => typeof window.axe !== 'undefined'"):
        page.evaluate(axe_source())
    result: dict[str, Any] = page.evaluate(_RUN, list(TAGS))
    return result


def blocking(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [v for v in result["violations"] if v["impact"] in BLOCKING]


def describe(violations: list[dict[str, Any]]) -> str:
    lines = []
    for v in violations:
        targets = ", ".join(" ".join(n["target"]) for n in v["nodes"][:5])
        lines.append(f"{v['impact']} {v['id']}: {v['help']} [{targets}]")
    return "\n".join(lines)


def write_report(name: str, result: dict[str, Any]) -> None:
    """One JSON file per page and language under ``SILENE_AXE_REPORT_DIR``."""
    target = os.environ.get(REPORT_DIR_ENV)
    if not target:
        return
    folder = Path(target)
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")
    (folder / f"{slug}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
