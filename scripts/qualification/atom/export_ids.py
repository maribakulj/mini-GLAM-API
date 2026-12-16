"""Map the dataset's descriptions to AtoM's information objects (lot L5-f).

Usage (by ``atom.sh install``, once the instance is populated)::

    python scripts/qualification/atom/export_ids.py \
        --projection DIR/share/projection.json --tsv DIR/ids.tsv --out DIR/atom-ids.json

``ids.tsv`` is AtoM's answer to the query of ``atom.sh``: every description
the import created (``keymap``, source ``silene-synthetic-v1``) with its
object id, OAI local identifier, slug, publication status and parent. The
script fails unless every projected description (fonds, series, records)
is there exactly once, published or in draft as the projection says, under
the parent the projection gave it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# QubitTerm::PUBLICATION_STATUS_DRAFT_ID, PUBLICATION_STATUS_PUBLISHED_ID
DRAFT = 159
PUBLISHED = 160


def read_tsv(text: str) -> list[dict[str, Any]]:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        legacy, object_id, local, slug, status, parent = [*line.split("\t"), "", "", ""][:6]
        rows.append(
            {
                "legacy_id": legacy.strip(),
                "object_id": int(object_id),
                "oai_local_identifier": int(local),
                "slug": slug.strip(),
                "status": int(status),
                "parent": parent.strip(),
            }
        )
    return rows


def expected_status(projection: dict[str, Any]) -> dict[str, int]:
    """``legacy id -> publication status`` the projection asked for."""
    cases = projection["records"]
    out = dict.fromkeys(cases["public"] + cases["non_communicable"], PUBLISHED)
    out |= dict.fromkeys(cases["draft"] + cases["in_private_fonds"], DRAFT)
    for fonds, info in projection["fonds"].items():
        out[fonds] = PUBLISHED if info["published"] else DRAFT
    out |= dict.fromkeys(projection["series"], PUBLISHED)
    return out


def build(projection: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any]:
    expected = expected_status(projection)
    found: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        found.setdefault(row["legacy_id"], []).append(row)
    problems = []
    for legacy, status in expected.items():
        seen = found.get(legacy, [])
        if len(seen) != 1:
            problems.append(f"{legacy}: expected one description, found {len(seen)}")
            continue
        row = seen[0]
        if row["status"] != status:
            problems.append(f"{legacy}: publication status {row['status']}, expected {status}")
        parent = projection["parents"].get(legacy, "")
        if row["parent"] != parent:
            problems.append(
                f"{legacy}: parent {row['parent'] or 'root'}, expected {parent or 'root'}"
            )
    extra = sorted(set(found) - set(expected))
    if extra:
        problems.append(f"descriptions the projection does not name: {extra[:5]}")
    if problems:
        raise SystemExit("descriptions missing or wrong in AtoM:\n  " + "\n  ".join(problems))
    return {
        "dataset": projection["dataset"],
        "fingerprint_sha256": projection["fingerprint_sha256"],
        "descriptions": {
            legacy: {
                "object_id": found[legacy][0]["object_id"],
                "oai_local_identifier": found[legacy][0]["oai_local_identifier"],
                "slug": found[legacy][0]["slug"],
                "published": found[legacy][0]["status"] == PUBLISHED,
            }
            for legacy in sorted(expected)
        },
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
    published = sum(1 for d in ids["descriptions"].values() if d["published"])
    print(
        f"{len(ids['descriptions'])} descriptions of {ids['dataset']} in AtoM, "
        f"{published} published",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
