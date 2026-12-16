"""The independent review of lot L5: the fixes that span several profiles.

* detection reads untrusted XML through defusedxml, the cut ``ListRecords``
  page included: no DTD entity is expanded, no external entity resolved,
  whatever the body (finding 7);
* the qualification workflow reads each report it writes: a step that
  qualified nothing (every test skipped) is red (finding 4);
* every line lot L5 qualified names the run that proved it, never a run
  cancelled as a whole or one older than the code it certifies
  (finding 5).

The fixes of one profile are tested with it (``test_v1_l5a_sru.py``,
``test_v1_l5d_koha.py``, ``test_v1_l5g_atom.py``,
``test_v1_l5i_collectiveaccess.py``).
"""

from __future__ import annotations

import html
import re
import time
from pathlib import Path

from app.connectors import detection
from app.connectors.detection import (
    Response,
    detect_oai,
    detect_sru,
    locate_atom_description,
)

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / "tests" / "fixtures" / "atom-2.10.2"

# ---------------------------------------------------------------------------
# Detection parses untrusted XML safely (finding 7)
# ---------------------------------------------------------------------------

_IDENTIFY = (
    '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
    "<responseDate>2026-12-16T10:00:00Z</responseDate>"
    '<request verb="Identify">http://example.org/;oai</request>'
    "<Identify><repositoryName>r</repositoryName><protocolVersion>{version}</protocolVersion>"
    "</Identify></OAI-PMH>"
)
# Ten levels of ten: 10^10 characters once expanded.
_LAUGHS = '<!DOCTYPE OAI-PMH [<!ENTITY l0 "ha">' + "".join(
    f'<!ENTITY l{i} "{("&l" + str(i - 1) + ";") * 10}">' for i in range(1, 11)
)
_BOMB = _LAUGHS + "]>"
_EXTERNAL = '<!DOCTYPE OAI-PMH [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
_INTERNAL = '<!DOCTYPE OAI-PMH [<!ENTITY v "2.0">]>'


def _resp(text: str) -> Response:
    return Response(200, {}, text.encode())


def test_an_identify_is_still_recognised() -> None:
    assert detect_oai(_resp(_IDENTIFY.format(version="2.0"))) is not None


def test_an_entity_is_never_expanded_in_an_answer() -> None:
    # The standard library expands a small internal entity: "2.0" would be
    # read from the DTD and the answer recognised. defusedxml refuses it.
    assert detect_oai(_resp(_INTERNAL + _IDENTIFY.format(version="&v;"))) is None
    started = time.monotonic()
    assert detect_oai(_resp(_BOMB + _IDENTIFY.format(version="&l10;"))) is None
    assert detect_oai(_resp(_EXTERNAL + _IDENTIFY.format(version="&x;"))) is None
    assert time.monotonic() - started < 2.0


def _explain(zeerex: str) -> str:
    return (
        '<srw:explainResponse xmlns:srw="http://www.loc.gov/zing/srw/">'
        "<srw:version>1.2</srw:version><srw:record>"
        "<srw:recordSchema>http://explain.z3950.org/dtd/2.0/</srw:recordSchema>"
        "<srw:recordPacking>string</srw:recordPacking>"
        f"<srw:recordData>{html.escape(zeerex)}</srw:recordData>"
        "</srw:record></srw:explainResponse>"
    )


_ZEEREX = (
    '<explain xmlns="http://explain.z3950.org/dtd/2.0/">'
    "<serverInfo><host>{host}</host><port>210</port></serverInfo></explain>"
)


def test_an_explain_packed_as_a_string_is_parsed_safely() -> None:
    found = detect_sru(_resp(_explain(_ZEEREX.format(host="h"))))
    assert found is not None and found.version == "1.2"
    for dtd, ref in (
        ('<!DOCTYPE explain [<!ENTITY h "h">]>', "&h;"),
        (_LAUGHS.replace("OAI-PMH", "explain") + "]>", "&l10;"),
        ('<!DOCTYPE explain [<!ENTITY x SYSTEM "file:///etc/hostname">]>', "&x;"),
    ):
        assert detect_sru(_resp(_explain(dtd + _ZEEREX.format(host=ref)))) is None


def test_a_cut_page_is_read_safely() -> None:
    page = (ATOM / "oai-list-records-oai_dc-col-a-page1.xml").read_text(encoding="utf-8")
    assert locate_atom_description(_resp(page)) is not None
    assert len(detection._complete_records(page.encode())) == 50
    # The declaration goes after the XML declaration, before the root.
    head, rest = page.split("?>", 1)
    for dtd, ref in ((_INTERNAL, "&v;"), (_BOMB, "&l10;"), (_EXTERNAL, "&x;")):
        hostile = head + "?>" + dtd + rest.replace("<dc:title>", "<dc:title>" + ref, 1)
        started = time.monotonic()
        assert detection._complete_records(hostile.encode()) == []
        assert locate_atom_description(_resp(hostile)) is None
        assert time.monotonic() - started < 2.0
    # Cut short, as the probe's body cap leaves it: what is whole is read.
    assert 0 < len(detection._complete_records(page.encode()[: len(page) // 2])) < 50


# ---------------------------------------------------------------------------
# A qualification step that qualified nothing is red (finding 4)
# ---------------------------------------------------------------------------

WORKFLOW = ROOT / ".github" / "workflows" / "qualification.yml"
CHECK = ROOT / "scripts" / "qualification" / "check_report.py"
# Modules that check a harness only (``QUALIFIES = False``).
HARNESS_MODULES = (
    "test_preflight_koha.py",
    "test_sru_sentinel_koha.py",
    "test_preflight_atom.py",
    "test_preflight_collectiveaccess.py",
)


def _report(tmp: Path, results: dict[str, str], **extra: object) -> Path:
    import json

    harness = sorted(n for n in results if any(m in n for m in HARNESS_MODULES))
    qualifying = [o for n, o in results.items() if n not in harness]
    report = {
        "profile": "koha",
        "results": results,
        "harness_checks": harness,
        "qualified": bool(results)
        and all(o in {"passed", "skipped"} for o in results.values())
        and qualifying.count("passed") > 0,
        **extra,
    }
    path = tmp / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _check(*args: str) -> int:
    import subprocess
    import sys

    done = subprocess.run(
        [sys.executable, "-I", str(CHECK), *args], capture_output=True, text=True, check=False
    )
    return done.returncode


PROFILE = "tests/qualification/koha/test_qualification_koha.py::test_a"
PREFLIGHT = "tests/qualification/koha/test_preflight_koha.py::test_b"


def test_the_harness_modules_are_those_that_qualify_nothing() -> None:
    marked = {
        p.name
        for p in (ROOT / "tests" / "qualification").glob("*/test_*.py")
        if "\nQUALIFIES = False\n" in p.read_text(encoding="utf-8")
    }
    assert marked == set(HARNESS_MODULES)


def test_a_report_qualifies_only_when_every_test_ran_and_passed(tmp_path: Path) -> None:
    assert _check(str(_report(tmp_path, {PROFILE: "passed", PREFLIGHT: "passed"}))) == 0
    # Every test skipped (the instance's URL missing): pytest exits 0.
    assert _check(str(_report(tmp_path, {PROFILE: "skipped", PREFLIGHT: "skipped"}))) == 1
    # "qualified" tolerates a skip; CI does not (a destructive test skipped).
    partial = _report(tmp_path, {PROFILE: "passed", PROFILE + "2": "skipped"})
    assert _check(str(partial)) == 1
    assert _check(str(_report(tmp_path, {PROFILE: "failed"}))) == 1
    assert _check(str(_report(tmp_path, {}))) == 1
    assert _check(str(tmp_path / "missing.json")) == 1
    assert _check(str(_report(tmp_path, {PROFILE: "passed"}, qualified=False))) == 1


def test_a_harness_report_passes_without_qualifying(tmp_path: Path) -> None:
    harness = _report(tmp_path, {PREFLIGHT: "passed"})
    assert _check(str(harness)) == 1  # a profile's check would fail it
    assert _check("--harness", str(harness)) == 0
    assert _check("--harness", str(_report(tmp_path, {PREFLIGHT: "skipped"}))) == 1
    assert _check("--harness", str(_report(tmp_path, {}))) == 1
    # A harness step that ran a profile's test is not a harness step.
    mixed = _report(tmp_path, {PREFLIGHT: "passed", PROFILE: "passed"})
    assert _check("--harness", str(mixed)) == 1


def test_a_browser_step_without_its_instance_writes_a_report_that_fails(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    report = tmp_path / "browser.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_QUAL_")}
    env["SILENE_QUAL_REPORT"] = str(report)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "tests.qualification.conftest",
            "-m",
            "browser and qualification",
            "--no-cov",
            "-p",
            "no:cacheprovider",
            "-q",
            "tests/browser/test_l5d_qualification_koha.py",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        check=False,
    )
    assert report.is_file()
    assert _check(str(report)) == 1  # every test skipped: no instance


def _report_path(step: dict[str, object]) -> str:
    """The report a pytest step writes: its own SILENE_QUAL_REPORT, or the job's."""
    import re

    run = str(step.get("run", ""))
    inline = re.search(r'SILENE_QUAL_REPORT="([^"]+)"', run)
    env = step.get("env") or {}
    assert isinstance(env, dict)
    if inline:
        return inline.group(1)
    return str(env.get("SILENE_QUAL_REPORT", "$SILENE_QUAL_REPORT"))


def test_every_qualification_step_is_followed_by_its_report_check() -> None:
    import yaml

    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    checked = 0
    for name, job in jobs.items():
        steps = job["steps"]
        for index, step in enumerate(steps):
            run = " ".join(str(step.get("run", "")).split())
            if not (re.search(r"\bpytest\b.* -m ", run) and "qualification" in run):
                continue
            harness = all(m in HARNESS_MODULES for m in re.findall(r"(test_\w+\.py)", run))
            harness = harness and bool(re.findall(r"(test_\w+\.py)", run))
            if "tests/browser/" in run:
                # The qualification conftest is not the browser tests' own:
                # loaded as a plugin, it writes this step's report (run
                # 49860993158 found none, the check failing on it).
                assert "-p tests.qualification.conftest" in run, (name, step.get("name"))
                assert "SILENE_QUAL_REPORT=" in run, (name, step.get("name"))
            following = steps[index + 1]
            check = " ".join(str(following.get("run", "")).split())
            assert "scripts/qualification/check_report.py" in check, (name, step.get("name"))
            assert ("--harness" in check) == harness, (name, step.get("name"))
            assert f'"{_report_path(step)}"' in check, (name, step.get("name"), check)
            assert "if" not in following  # runs only when pytest passed
            checked += 1
    # Omeka S (browser, suite), SRU, Koha (preflight, browser, profile,
    # generic), AtoM and CollectiveAccess (preflight, profile, generic), PMB.
    assert checked == 2 + 1 + 4 + 3 + 3 + 1


# ---------------------------------------------------------------------------
# Every line the qualification workflow proved names its run (finding 5)
# ---------------------------------------------------------------------------


def test_every_tested_version_names_its_ci_run() -> None:
    from app.connectors.registry import load_registry

    registry = load_registry()
    # The lines lot L5 qualified (Omeka S's, lot L4, predate run citations).
    for entry_id in ("sru", "koha", "atom", "oai-pmh", "collectiveaccess"):
        for tested in registry[entry_id].qualification.tested_versions:
            assert "qualification.yml" in tested.ci, (entry_id, tested.ci)
            assert re.search(r"\brun \d{11}\b", tested.ci), (entry_id, tested.line, tested.ci)
    # Runs the review found unsupported: cancelled as a whole (AtoM), or
    # before the code it certifies changed (Koha, choose_prefix in 7948f6e).
    text = "".join(
        p.read_text(encoding="utf-8")
        for p in (ROOT / "app" / "connectors" / "registry" / "profiles").glob("*.yaml")
    )
    assert "49771057405" not in text and "49674543097" not in text
