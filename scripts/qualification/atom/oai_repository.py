"""The descriptor of AtoM's OAI-PMH repository for the generic suite (lot L5-f).

Usage (by ``atom.sh install``, once the instance is populated)::

    python scripts/qualification/atom/oai_repository.py \
        --dataset silene-synthetic-v1.json --projection DIR/share/projection.json \
        --ids DIR/atom-ids.json --oai-url URL --mutate scripts/qualification/atom/atom.sh \
        --out DIR/oai-repository.json

and by ``atom.sh mutate``, once a change is made at the source::

    python scripts/qualification/atom/oai_repository.py apply \
        --descriptor DIR/oai-repository.json --action ACTION < ids

The format is the generic suite's (``descriptor_version`` 1, written first
for Koha: ``scripts/qualification/koha/oai_repository.py``), with what AtoM
adds:

* the OAI identifier of a description is ``oai:``, the host (and port) of
  the request, ``:``, the repository code, ``_`` and its OAI local
  identifier (arOaiPlugin);
* ``hidden``: the descriptions AtoM must not serve, drafts (the private
  fonds' included) and the non-communicable ones;
* ``identifiers_only``: the non-communicable descriptions, published but
  denied to the anonymous group. AtoM 2.10.2 checks the read permission in
  ``ListRecords`` and ``GetRecord``, never in ``ListIdentifiers``: their
  identifiers, datestamps and sets are listed there, with no metadata
  (found on the instance, recorded as a fact of AtoM, not a test relaxed);
* ``deleted_record``: ``no``. AtoM keeps no trace of a description deleted
  or put back in draft: it is simply absent.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

DESCRIPTOR_VERSION = 1

# What AtoM 2.10.2 answers that the OAI-PMH schemas refuse, found on the
# instance: the suite accepts these schema errors only, and reports each
# one it met.
XSD_DEVIATIONS: list[dict[str, Any]] = [
    {
        "verbs": ["ListRecords", "GetRecord"],
        "pattern": "xsi:type with an undeclared namespace prefix: dcterms",
        "reason": (
            "AtoM's Dublin Core writes dc:language with xsi:type='dcterms:ISO639-3' and "
            "never declares the dcterms prefix (sfDcPlugin); Silene reads no attribute of "
            "a Dublin Core element"
        ),
    },
    {
        "verbs": ["ListRecords", "ListIdentifiers"],
        "pattern": "'cursor' attribute not allowed",
        "reason": (
            "AtoM echoes the resumption cursor as an attribute of the request element of a "
            "resumed list; Silene does not read the request element"
        ),
    },
    {
        "verbs": [
            "Identify",
            "ListMetadataFormats",
            "ListSets",
            "ListIdentifiers",
            "ListRecords",
            "GetRecord",
        ],
        "pattern": "Invalid datetime string ''",
        "reason": (
            "AtoM writes its error answers (noRecordsMatch, idDoesNotExist, badVerb...) "
            "with an empty responseDate and request; Silene reads the error code only"
        ),
    },
    {
        "verbs": ["Identify"],
        "pattern": "doesn't match any pattern of",
        "reason": (
            "AtoM writes the host of its site's base URL as the repositoryIdentifier of "
            "its oai-identifier description, which the schema wants as a domain name: the "
            "harness's site is http://127.0.0.1:63001, an IP address; Silene reads neither "
            "the description nor its sample identifier"
        ),
    },
]


def oai_identifier(oai_url: str, code: str, local: int) -> str:
    """``oai:<host[:port]>:<code>_<local id>``, as arOaiPlugin writes it."""
    host = urlsplit(oai_url).netloc
    return f"oai:{host}:{code}_{local}"


def build(
    dataset: dict[str, Any],
    projection: dict[str, Any],
    ids: dict[str, Any],
    oai_url: str,
    mutate: list[str],
) -> dict[str, Any]:
    code = projection["settings"]["oai_repository_code"]
    cases = projection["records"]
    descriptions = ids["descriptions"]
    by_id = {str(r["id"]): r for r in dataset["records"]}

    def identifier(legacy: str) -> str:
        return oai_identifier(oai_url, code, int(descriptions[legacy]["oai_local_identifier"]))

    held = cases["public"] + cases["draft"] + cases["non_communicable"] + cases["in_private_fonds"]
    sets: dict[str, list[str]] = {}
    for record, fonds in projection["set_of"].items():
        sets.setdefault(identifier(fonds), []).append(record)
    # Plain public records: no role, no edge case.
    mutable = [
        i for i in cases["public"] if not by_id[i]["roles"] and not by_id[i].get("edge_cases")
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
        "name": f"AtoM {projection['atom_version']}",
        "software": "AtoM",
        "version": projection["atom_version"],
        "variant": None,
        "base_url": oai_url,
        "dataset": projection["dataset"],
        "fingerprint_sha256": projection["fingerprint_sha256"],
        "identifiers": {i: identifier(i) for i in sorted(held)},
        "public": list(cases["public"]),
        "hidden": sorted(cases["draft"] + cases["non_communicable"] + cases["in_private_fonds"]),
        "deleted": [],
        "identifiers_only": list(cases["non_communicable"]),
        "deleted_record": "no",
        "sets": sets,
        "titles": {i: by_id[i].get("title") for i in cases["public"]},
        "canaries": sorted(tokens.values(), key=lambda c: c["token"]),
        "mutable": mutable,
        "mutate": mutate,
        "xsd_deviations": XSD_DEVIATIONS,
    }


# Where each change moves a description (``mutate``): back to draft or
# deleted, AtoM no longer lists it at all.
_MOVES = {
    "hide": ("public", "hidden"),
    "show": ("hidden", "public"),
    "delete": (None, "deleted"),
}


def apply(descriptor: dict[str, Any], action: str, ids: list[str]) -> dict[str, Any]:
    """``descriptor`` once ``action`` changed ``ids`` at the source.

    A changed description is no longer ``mutable``: no later suite changes
    it again. A modified title gains the suffix ``mutate.php`` writes.
    """
    if action not in {*_MOVES, "modify"}:
        raise ValueError(f"unknown action {action!r}")
    known = set(descriptor["identifiers"])
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ValueError(f"not in the descriptor: {unknown[:3]}")
    out = json.loads(json.dumps(descriptor))
    for i in ids:
        if action == "modify":
            title = out["titles"].get(i)
            out["titles"][i] = f"{title} (révisé)" if title else title
        else:
            source, target = _MOVES[action]
            for case in ("public", "hidden", "deleted"):
                if (source is None or case == source) and i in out[case]:
                    out[case].remove(i)
            if i not in out[target]:
                out[target].append(i)
            if action == "delete" and i in out["identifiers_only"]:
                out["identifiers_only"].remove(i)
        if i in out["mutable"]:
            out["mutable"].remove(i)
    return out


def _apply_main(argv: list[str]) -> int:
    import sys

    parser = argparse.ArgumentParser(description="keep the descriptor current after a change")
    parser.add_argument("--descriptor", type=Path, required=True)
    parser.add_argument("--action", required=True)
    args = parser.parse_args(argv)
    ids = [line.strip() for line in sys.stdin if line.strip()]
    descriptor = json.loads(args.descriptor.read_text(encoding="utf-8"))
    updated = apply(descriptor, args.action, ids)
    tmp = args.descriptor.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(updated, indent=2, ensure_ascii=False) + "\n", "utf-8")
    tmp.replace(args.descriptor)
    return 0


def main(argv: list[str] | None = None) -> int:
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["apply"]:
        return _apply_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--projection", type=Path, required=True)
    parser.add_argument("--ids", type=Path, required=True)
    parser.add_argument("--oai-url", required=True)
    parser.add_argument("--mutate", type=Path, required=True, help="atom.sh")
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
