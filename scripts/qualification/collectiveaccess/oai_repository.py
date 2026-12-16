"""The descriptor of CollectiveAccess's OAI-PMH provider for the generic suite (lot L5-h).

Usage (by ``ca.sh install``, once the instance is populated)::

    python scripts/qualification/collectiveaccess/oai_repository.py \
        --dataset silene-synthetic-v1.json --projection DIR/projection.json \
        --ids DIR/ca-ids.json --oai-url URL \
        --mutate scripts/qualification/collectiveaccess/ca.sh --out DIR/oai-repository.json

and by ``ca.sh mutate``, once a change is made at the source::

    python scripts/qualification/collectiveaccess/oai_repository.py apply \
        --descriptor DIR/oai-repository.json --action ACTION < ids

The format is the generic suite's (``descriptor_version`` 1), with what
CollectiveAccess 2.0.12's provider (``/service.php/OAI/dc``, configured by
``conf/oai_provider.conf``) adds:

* the OAI identifier of an object is ``oai:qualification.silene.example:``
  and its primary key (``object_id``);
* ``hidden``: objects whose access code is not public (0 and 2), listed
  as ``deleted`` headers (``show_deleted``, ``deletedRecord`` transient);
* ``sets``: none (the provider is configured without sets: see
  ``conf/oai_provider.conf``);
* the title of an object with no title is ``[BLANK]``, CollectiveAccess's
  placeholder: the descriptor names no title for it.

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

DESCRIPTOR_VERSION = 1
NAMESPACE = "qualification.silene.example"

# What CollectiveAccess 2.0.12 answers that the OAI-PMH schemas refuse,
# found on the instance: the suite accepts these schema errors only, and
# reports each one it met.
XSD_DEVIATIONS: list[dict[str, Any]] = []

# What CollectiveAccess 2.0.12 does that the protocol forbids, found on the
# instance (not a schema error): the generic suite proves each one is still
# there before it takes another route, and reports it.
PROTOCOL_DEVIATIONS: list[dict[str, Any]] = [
    {
        "code": "until_alone_ignored",
        "reason": (
            "OAIPMHService::listResponse builds a date range only from 'from' (with or "
            "without 'until'): an 'until' alone is dropped and the whole repository is "
            "listed. Silene never sends 'until'; the suite reads the earlier window with "
            "'from' set to Identify's earliestDatestamp"
        ),
    },
    {
        "code": "window_on_any_change",
        "reason": (
            'A from/until window is a search on modified:"<range>" over the change log: it '
            "selects a record with any change inside it, and the header's datestamp is one "
            "of the record's changes (getLastChangeTimestampsForIDs groups by log entry), "
            "not always the last. Silene's incremental harvest starts from its last "
            "responseDate with 'from' only and reads no datestamp"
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
    cases = projection["cases"]
    objects = ids["objects"]
    by_id = {str(r["id"]): r for r in dataset["records"]}

    def identifier(idno: str) -> str:
        return f"oai:{NAMESPACE}:{int(objects[idno])}"

    held = cases["public"] + cases["private"] + cases["restricted"]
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
        "name": f"CollectiveAccess {projection['ca_version']}",
        "software": "CollectiveAccess",
        "version": projection["ca_version"],
        "variant": None,
        "base_url": oai_url,
        "dataset": projection["dataset"],
        "fingerprint_sha256": projection["fingerprint_sha256"],
        "identifiers": {i: identifier(i) for i in sorted(held)},
        "public": list(cases["public"]),
        "hidden": sorted(cases["private"] + cases["restricted"]),
        "deleted": [],
        "identifiers_only": [],
        "deleted_record": "transient",
        "sets": {},
        "titles": {i: by_id[i].get("title") for i in cases["public"]},
        "canaries": sorted(tokens.values(), key=lambda c: c["token"]),
        "mutable": mutable,
        "mutate": mutate,
        "xsd_deviations": XSD_DEVIATIONS,
        "protocol_deviations": PROTOCOL_DEVIATIONS,
    }


_MOVES = {
    "hide": ("public", "hidden"),
    "show": ("hidden", "public"),
    "delete": (None, "deleted"),
}


def apply(descriptor: dict[str, Any], action: str, ids: list[str]) -> dict[str, Any]:
    """``descriptor`` once ``action`` changed ``ids`` at the source.

    A changed object is no longer ``mutable``: no later suite changes it
    again. A modified title gains the suffix ``mutate.php`` writes.
    """
    if action not in {*_MOVES, "modify"}:
        raise ValueError(f"unknown action {action!r}")
    unknown = [i for i in ids if i not in descriptor["identifiers"]]
    if unknown:
        raise ValueError(f"not in the descriptor: {unknown[:3]}")
    out: dict[str, Any] = json.loads(json.dumps(descriptor))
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
        if i in out["mutable"]:
            out["mutable"].remove(i)
    return out


def _apply_main(argv: list[str]) -> int:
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
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["apply"]:
        return _apply_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--projection", type=Path, required=True)
    parser.add_argument("--ids", type=Path, required=True)
    parser.add_argument("--oai-url", required=True)
    parser.add_argument("--mutate", type=Path, required=True, help="ca.sh")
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
