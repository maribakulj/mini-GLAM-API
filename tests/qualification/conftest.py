"""The qualification report (decision D-5).

A profile is qualified only with a JSON report of a run against the real
software: versions, the dataset fingerprint, each test's outcome, a few
counts and the CI run. When ``SILENE_QUAL_REPORT`` names a file, the
session writes it there at its end, whatever the outcome.

Tests add counts through the :func:`qual_facts` fixture.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from app.env import env_str

_RESULTS: dict[str, str] = {}
_FACTS: dict[str, Any] = {}


@pytest.fixture
def qual_facts() -> dict[str, Any]:
    """Counts and observations the report carries (``name -> JSON value``)."""
    return _FACTS


def _qualification_item(item: Any) -> bool:
    return item.get_closest_marker("qualification") is not None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if _qualification_item(item):
            _RESULTS.setdefault(item.nodeid, "not run")


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.nodeid not in _RESULTS:
        return
    if report.when == "call" or report.outcome != "passed":
        outcome = report.outcome
        if report.when != "call" and report.outcome == "failed":
            outcome = "error"
        # A failure in teardown does not hide a failed call.
        if _RESULTS[report.nodeid] not in {"failed", "error"}:
            _RESULTS[report.nodeid] = outcome


def _oai_repository() -> str | None:
    path = env_str("QUAL_OAI_REPOSITORY")
    try:
        name = json.loads(Path(path).read_text(encoding="utf-8")).get("name") if path else None
    except (OSError, ValueError):
        return None
    return name if isinstance(name, str) else None


def _profile() -> tuple[str | None, str | None]:
    if _RESULTS and all("/oai_generic/" in nodeid for nodeid in _RESULTS):
        # The generic OAI-PMH suite qualifies the protocol (I-48); the
        # repository it ran against is a fact, as Zebra is for SRU.
        _FACTS.setdefault("server", _oai_repository())
        return "oai-pmh", "2.0"
    if env_str("QUAL_OMEKA_URL"):
        return "omeka-s", env_str("QUAL_OMEKA_VERSION") or None
    if env_str("QUAL_KOHA_OAI_URL"):
        # One instance per MARC flavour (I-46): the variant is part of the line.
        _FACTS.setdefault("variant", env_str("QUAL_KOHA_FLAVOUR") or None)
        return "koha", env_str("QUAL_KOHA_VERSION") or None
    if env_str("QUAL_SRU_URL"):
        # The protocol is qualified; the server it ran against is a fact.
        _FACTS.setdefault("server", f"Zebra {env_str('QUAL_SRU_VERSION') or '?'}")
        return "sru", "1.1, 1.2"
    return None, None


def _dataset() -> dict[str, Any]:
    path = env_str("QUAL_DATASET")
    if not path or not Path(path).is_file():
        return {"path": path or None}
    raw = Path(path).read_bytes()
    try:
        data = json.loads(raw)
    except ValueError:
        data = {}
    return {
        "name": data.get("dataset"),
        "file_sha256": hashlib.sha256(raw).hexdigest(),
        "fingerprint_sha256": data.get("fingerprint_sha256"),
    }


def _run_url() -> str | None:
    # GitHub's own variables, not Silene settings.
    server = os.environ.get("GITHUB_SERVER_URL", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run = os.environ.get("GITHUB_RUN_ID", "")
    return f"{server}/{repo}/actions/runs/{run}" if server and repo and run else None


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    target = env_str("QUAL_REPORT")
    if not target or not _RESULTS:
        return
    profile, version = _profile()
    counts: dict[str, int] = {}
    for outcome in _RESULTS.values():
        counts[outcome] = counts.get(outcome, 0) + 1
    report = {
        "profile": profile,
        "version": version,
        "dataset": _dataset(),
        "results": dict(sorted(_RESULTS.items())),
        "counts": counts,
        "facts": _FACTS,
        # A suite that only checks a harness (``qualifies`` false in its
        # facts, e.g. the Koha preflight of lot L5-b) qualifies nothing.
        "qualified": bool(_RESULTS)
        and all(outcome in {"passed", "skipped"} for outcome in _RESULTS.values())
        and counts.get("passed", 0) > 0
        and _FACTS.get("qualifies") is not False,
        "exit_status": int(exitstatus),
        "run_url": _run_url(),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    out = Path(target)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
