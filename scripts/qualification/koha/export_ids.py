"""Map the dataset's records to Koha's biblionumbers (lot L5-b).

Usage (by install.sh, after the instance is populated)::

    python scripts/qualification/koha/export_ids.py \
        --projection DIR/share/projection.json --tsv DIR/ids.tsv --out DIR/koha-ids.json

``ids.tsv`` is the answer to ``container/ids.sql``: every record of the
instance, live or deleted, with its 035$a. Only the dataset's records are
kept: the sample data of koha-testing-docker never enters the map. The
script fails unless every projected record is there exactly once, live or
deleted as the projection says.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def read_tsv(text: str) -> list[tuple[str, int, str]]:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        state, biblionumber, identifier = [*line.split("\t"), "", ""][:3]
        rows.append((state, int(biblionumber), identifier.strip()))
    return rows


def build(projection: dict[str, Any], rows: list[tuple[str, int, str]]) -> dict[str, Any]:
    cases = projection["records"]
    expected = dict.fromkeys(cases["public"] + cases["suppressed"], "live")
    expected |= dict.fromkeys(cases["deleted"], "deleted")
    found: dict[str, list[tuple[str, int]]] = {}
    for state, biblionumber, identifier in rows:
        if identifier in expected:
            found.setdefault(identifier, []).append((state, biblionumber))
    problems = []
    for identifier, state in expected.items():
        seen = found.get(identifier, [])
        if [s for s, _ in seen] != [state]:
            problems.append(f"{identifier}: expected {state}, found {seen or 'nothing'}")
    if problems:
        raise SystemExit("records missing or duplicated in Koha:\n  " + "\n  ".join(problems))
    live = {i: found[i][0][1] for i, s in expected.items() if s == "live"}
    deleted = {i: found[i][0][1] for i, s in expected.items() if s == "deleted"}
    return {
        "dataset": projection["dataset"],
        "fingerprint_sha256": projection["fingerprint_sha256"],
        "flavour": projection["flavour"],
        "live": live,
        "deleted": deleted,
        "by_biblionumber": {str(n): i for i, n in (live | deleted).items()},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--projection", type=Path, required=True)
    parser.add_argument("--tsv", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    projection = json.loads(args.projection.read_text(encoding="utf-8"))
    ids = build(projection, read_tsv(args.tsv.read_text(encoding="utf-8")))
    args.out.write_text(json.dumps(ids, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"{len(ids['live'])} live and {len(ids['deleted'])} deleted records of "
        f"{ids['dataset']} in Koha ({ids['flavour']})",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
