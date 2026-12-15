"""The descriptor of Koha's OAI-PMH repository for the generic suite (lot L5-c).

Usage (by ``koha.sh install``, once the instance is populated)::

    python scripts/qualification/koha/oai_repository.py \
        --dataset silene-synthetic-v1.json --projection DIR/share/projection.json \
        --ids DIR/koha-ids.json --oai-url URL --mutate scripts/qualification/koha/koha.sh \
        --out DIR/oai-repository.json

``tests/qualification/oai_generic`` qualifies the generic OAI-PMH
harvester against any real repository its harness describes in this
format (``descriptor_version`` 1, decision I-48): Koha here, AtoM and
CollectiveAccess's provider later. The descriptor says

* where the repository answers and what it is (``name``, ``software``,
  ``version``, ``variant``), the line a passing run certifies;
* the OAI identifier of every dataset record the repository holds or held
  (Koha: ``OAI-PMH:archiveID``, a colon, the biblionumber), and which of
  them it must serve (``public``), hides (``hidden``: suppressed from the
  OPAC, served as deleted at most) or deleted (``deleted``);
* its sets, and which records each holds; the public records' titles;
* every canary token: none may reach a public surface of Silene or its
  store, whatever the repository serves;
* the records the suite may change (``mutable``: plain public records) and
  the command that changes them (``mutate``, ACTION appended, dataset ids
  on stdin; ``koha.sh mutate``);
* the repository's known departures from the OAI-PMH schemas
  (``xsd_deviations``), each with its reason: an answer whose schema
  errors are not all explained by one of them fails the suite.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

DESCRIPTOR_VERSION = 1
MARC_LABELS = {"marc21": "MARC 21", "unimarc": "UNIMARC"}

# What Koha 25.11.11 answers that the OAI-PMH schema refuses, found on the
# instance: the suite accepts these schema errors only, and reports each
# one it met.
XSD_DEVIATIONS = [
    {
        "verbs": ["ListSets"],
        "pattern": "setDescription",
        "reason": (
            "Koha writes a set's description as text in setDescription, where the "
            "schema wants a container element (e.g. oai_dc:dc); Silene reads setSpec "
            "and setName only"
        ),
    },
    {
        "verbs": ["ListRecords", "GetRecord"],
        "pattern": "'type' attribute not allowed",
        "reason": (
            "Koha's MARC 21 to Dublin Core stylesheet writes dc:relation with a type "
            "attribute (type='original', from 534 and 776), which simple Dublin Core does "
            "not allow; met on koha-testing-docker's sample records, not the dataset's; "
            "Silene reads no attribute of a Dublin Core element"
        ),
    },
    {
        "verbs": ["ListRecords", "GetRecord"],
        "pattern": "about' is not complete",
        "reason": (
            "Koha marks a record whose MARC it finds invalid with the text "
            "INVALID_METADATA in about, where the schema wants an element; met on "
            "koha-testing-docker's sample records, not the dataset's; Silene does not "
            "read about"
        ),
    },
]


def build(
    dataset: dict[str, Any],
    projection: dict[str, Any],
    ids: dict[str, Any],
    oai_url: str,
    mutate: list[str],
) -> dict[str, Any]:
    archive = projection["preferences"]["OAI-PMH:archiveID"]
    numbers = {**ids["live"], **ids["deleted"]}
    cases = projection["records"]
    flavour = projection["flavour"]
    by_id = {str(r["id"]): r for r in dataset["records"]}
    # Plain public records: no role, no edge case, at least one set.
    in_sets = {i for s in projection["sets"] for i in s["ids"]}
    mutable = [
        i
        for i in cases["public"]
        if not by_id[i]["roles"] and not by_id[i].get("edge_cases") and i in in_sets
    ]
    tokens: dict[str, dict[str, Any]] = {
        c["token"]: {"token": c["token"], "label": c["label"], "case": "dataset"}
        for c in dataset["canaries"]
    }
    for place in projection["canaries"]:
        tokens[place["token"]] = {
            "token": place["token"],
            "label": place["label"],
            "case": place["case"],
        }
    return {
        "descriptor_version": DESCRIPTOR_VERSION,
        "name": f"Koha {projection['koha_version']} ({MARC_LABELS[flavour]})",
        "software": "Koha",
        "version": projection["koha_version"],
        "variant": flavour,
        "base_url": oai_url,
        "dataset": projection["dataset"],
        "fingerprint_sha256": projection["fingerprint_sha256"],
        "identifiers": {i: f"{archive}:{n}" for i, n in sorted(numbers.items())},
        "public": list(cases["public"]),
        "hidden": list(cases["suppressed"]),
        "deleted": list(cases["deleted"]),
        "sets": {s["spec"]: list(s["ids"]) for s in projection["sets"]},
        "titles": {i: by_id[i].get("title") for i in cases["public"]},
        "canaries": sorted(tokens.values(), key=lambda c: c["token"]),
        "mutable": mutable,
        "mutate": [*mutate, flavour],
        "xsd_deviations": XSD_DEVIATIONS,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--projection", type=Path, required=True)
    parser.add_argument("--ids", type=Path, required=True)
    parser.add_argument("--oai-url", required=True)
    parser.add_argument("--mutate", type=Path, required=True, help="koha.sh")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    descriptor = build(
        json.loads(args.dataset.read_text(encoding="utf-8")),
        json.loads(args.projection.read_text(encoding="utf-8")),
        json.loads(args.ids.read_text(encoding="utf-8")),
        args.oai_url,
        [str(args.mutate.resolve()), "mutate"],
    )
    args.out.write_text(json.dumps(descriptor, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
