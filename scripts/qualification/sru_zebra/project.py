"""The SRU projection of ``silene-synthetic-v1`` (lot L5-a, decision I-40).

Usage::

    python scripts/qualification/sru_zebra/project.py \
        --dataset silene-synthetic-v1.json --out DIR

Writes one MARCXML collection per Zebra database, ``DIR/public/records.xml``
and ``DIR/autre/records.xml``, and ``DIR/projection.json`` (which record
went where, and the canaries each database holds). Deterministic, standard
library only. The dataset itself is not changed: its fingerprint, on which
Omeka S is qualified, stays the same (D-5).

SRU knows neither public nor private: a server serves what its database
holds. So:

* ``public`` holds the dataset's public records (``public: true``): the
  database the source reads;
* ``autre`` holds its private records (``public: false``), each with its
  canaries: another database of the same server, which a source of
  ``public`` must never read;
* a public record's private values and media are not projected (no SRU
  answer carries them);
* ``internal_note``, the non-approved field, goes to MARC 590 (Dublin
  Core ``dc:source`` once Zebra converts it): served by the server, never
  read by Silene's MARC or Dublin Core mapping.

MARC21 projection: 001 the dataset id, 041 the languages, 100/700 the
creators, 245 the title, 260 $c the first date, 520 the description, 540
the rights, 590 the internal note, 650 the subjects, 655 the type.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

MARC_NS = "http://www.loc.gov/MARC21/slim"
DATABASES = ("public", "autre")
LEADER = "00000nam a2200000 a 4500"


def _datafield(tag: str, code: str, value: str) -> str:
    return (
        f'<datafield tag="{tag}" ind1=" " ind2=" ">'
        f"<subfield code={quoteattr(code)}>{escape(value)}</subfield></datafield>"
    )


def marc_record(record: dict[str, Any]) -> str:
    """One dataset record as a MARCXML ``<record>`` (MARC21)."""
    parts = [
        f'<record xmlns="{MARC_NS}">',
        f"<leader>{LEADER}</leader>",
        f'<controlfield tag="001">{escape(str(record["id"]))}</controlfield>',
    ]
    for language in record.get("language") or []:
        parts.append(_datafield("041", "a", language))
    creators = list(record.get("creators") or [])
    if creators:
        parts.append(_datafield("100", "a", creators[0]))
    if record.get("title"):
        parts.append(_datafield("245", "a", str(record["title"])))
    dates = list(record.get("dates") or [])
    if dates:
        parts.append(_datafield("260", "c", dates[0]))
    if record.get("description"):
        parts.append(_datafield("520", "a", str(record["description"])))
    if record.get("rights"):
        parts.append(_datafield("540", "a", str(record["rights"])))
    if record.get("internal_note"):
        parts.append(_datafield("590", "a", str(record["internal_note"])))
    for subject in record.get("subjects") or []:
        parts.append(_datafield("650", "a", subject))
    if record.get("type"):
        parts.append(_datafield("655", "a", str(record["type"])))
    for creator in creators[1:]:
        parts.append(_datafield("700", "a", creator))
    parts.append("</record>")
    return "".join(parts)


def collection(records: list[dict[str, Any]]) -> str:
    """A MARCXML ``<collection>`` of ``records``, one record per line."""
    body = "\n".join(marc_record(r) for r in records)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<collection xmlns="{MARC_NS}">\n{body}\n</collection>\n'


def split(dataset: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The dataset's records by database: ``public`` and ``autre``."""
    out: dict[str, list[dict[str, Any]]] = {name: [] for name in DATABASES}
    for record in dataset["records"]:
        out["public" if record["public"] else "autre"].append(record)
    return out


def _projected_canaries(record: dict[str, Any]) -> list[str]:
    """The canaries of ``record`` that its MARC projection carries."""
    text = marc_record(record)
    return [token for token in record.get("canaries", []) if token in text]


def manifest(dataset: dict[str, Any]) -> dict[str, Any]:
    by_db = split(dataset)
    return {
        "dataset": dataset["dataset"],
        "fingerprint_sha256": dataset["fingerprint_sha256"],
        "databases": {
            name: {
                "ids": [str(r["id"]) for r in records],
                "canaries": sorted({c for r in records for c in _projected_canaries(r)}),
            }
            for name, records in by_db.items()
        },
        "unapproved_field_canaries": sorted(
            {c for r in by_db["public"] if r.get("internal_note") for c in _projected_canaries(r)}
        ),
    }


def write(dataset: dict[str, Any], out: Path) -> dict[str, Any]:
    for name, records in split(dataset).items():
        folder = out / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "records.xml").write_text(collection(records), encoding="utf-8")
    info = manifest(dataset)
    (out / "projection.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    info = write(dataset, args.out)
    counts = {name: len(db["ids"]) for name, db in info["databases"].items()}
    print(f"SRU projection of {info['dataset']}: {counts}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
