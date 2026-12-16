"""Fail a qualification step whose report proves nothing (review of lot L5).

Usage::

    python scripts/qualification/check_report.py [--harness] REPORT

``pytest`` exits 0 when every test is skipped, which is what a
qualification module does when its instance's URL is missing: the step
would be green and qualify nothing. Each ``pytest -m qualification`` step
of ``.github/workflows/qualification.yml`` is followed by this check on
the report it wrote (``tests/qualification/conftest.py``):

* a profile's report must say ``"qualified": true``, and every one of its
  tests must have passed: in CI nothing is skipped (a destructive test
  skipped is a TST-16 not proven);
* ``--harness``: a report of harness checks only (``QUALIFIES = False``:
  the preflights and Koha's SRU sentinel) never qualifies, by design;
  every test must have passed, and every one must be a harness check.

Exit 0 when the report holds, 1 otherwise, with the reason on stderr.
Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def problems(report: dict[str, Any], *, harness: bool) -> list[str]:
    """What keeps ``report`` from proving its step; empty when it holds."""
    results = report.get("results")
    if not isinstance(results, dict) or not results:
        return ["the report holds no test"]
    found: list[str] = []
    others = sorted(n for n, o in results.items() if o != "passed")
    if others:
        found.append(
            f"{len(others)} test(s) did not pass: "
            + ", ".join(f"{n} ({results[n]})" for n in others[:5])
        )
    checks = set(report.get("harness_checks") or [])
    if harness:
        outside = sorted(n for n in results if n not in checks)
        if outside:
            found.append(f"not harness checks: {', '.join(outside[:5])}")
    elif report.get("qualified") is not True:
        found.append('the report does not say "qualified": true')
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("report", type=Path)
    parser.add_argument("--harness", action="store_true", help="harness checks only")
    args = parser.parse_args(argv)
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"{args.report}: unreadable report ({exc})", file=sys.stderr)
        return 1
    if not isinstance(report, dict):
        print(f"{args.report}: not a report", file=sys.stderr)
        return 1
    found = problems(report, harness=args.harness)
    summary = {k: report.get(k) for k in ("profile", "version", "counts", "qualified")}
    print(f"{args.report}: {json.dumps(summary, ensure_ascii=False)}")
    for problem in found:
        print(f"{args.report}: {problem}", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
