"""The descriptor of PMB's outgoing OAI repository for the generic suite (lot L5-j0).

Usage (by ``pmb.sh install``, once the instance is populated)::

    python scripts/qualification/pmb/oai_repository.py \
        --dataset silene-synthetic-v1.json --projection DIR/projection.json \
        --setup DIR/pmb-setup.json --notices DIR/notices.tsv \
        --mutate scripts/qualification/pmb/pmb.sh --out DIR/oai-repository.json

and by ``pmb.sh mutate``, once a change is made at the source::

    python scripts/qualification/pmb/oai_repository.py apply \
        --descriptor DIR/oai-repository.json --action ACTION < ids

``notices.tsv`` is what PMB's database holds once the import is done
(``notice_id``, ``statut``, ``n_resume``, tab-separated, read by the
harness): each record is found by its description, unique in the dataset,
and its status is checked against its case. A record PMB's import refused
is listed under ``not_loaded``, with the reason, and is in no other list.

The format is the generic suite's (``descriptor_version`` 1), with what PMB
8.1's outgoing OAI connector (``ws/connector_out.php?source_id=N``)
adds:

* the OAI identifier of a record is ``oai:`` the repository identifier
  ``:`` its ``notice_id``;
* ``sets``: the harness's one set, the records in PMB's default status;
* ``hidden``: the records in the reserved status, never in the set, so
  never listed; a record leaving the set when the repository refreshes it
  is listed as ``deleted`` (``deletedRecord`` persistent).

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import unicodedata
from pathlib import Path
from typing import Any

DESCRIPTOR_VERSION = 1

# What PMB 8.1.1.8 answers that the OAI-PMH schemas refuse, found on the
# instance: the suite accepts these schema errors only, and reports each one
# it met.
XSD_DEVIATIONS: list[dict[str, Any]] = [
    {
        "verbs": ["ListRecords", "GetRecord"],
        "pattern": "Unexpected child with tag 'dcterms:created'",
        "reason": (
            "PMB's Dublin Core (admin/convert/imports/pmbxml2dc/pmbxmlunimarc2dc.xsl) writes "
            "dcterms:created, from 100$a, inside oai_dc:dc, whose schema admits the 15 "
            "Dublin Core elements only; Silene reads the dc namespace only"
        ),
    },
    {
        "verbs": ["ListRecords", "GetRecord"],
        "pattern": (
            r"Unexpected child with tag '\{http://www\.openarchives\.org/OAI/2\.0/\}notice'"
            r".*'##other' namespace"
        ),
        "reason": (
            "PMB's pmb_xml_unimarc format writes its <notice> without a namespace of its "
            "own, so in OAI-PMH's default one, where the schema wants another namespace; "
            "Silene never asks for that format (the generic suite does, to prove so)"
        ),
    },
    {
        "verbs": ["ListRecords", "ListIdentifiers", "GetRecord"],
        "pattern": (
            r"Unexpected child with tag '\{http://www\.openarchives\.org/OAI/2\.0/\}setSpec' "
            r"at position 2\. Tag 'oai:datestamp' expected"
        ),
        "reason": (
            "A deleted record's header (oai_out_get_records_notice::getDeletedRecords) "
            "puts its setSpec before its datestamp, where the schema wants identifier, "
            "datestamp, then setSpec; Silene reads a header's children by name"
        ),
    },
    {
        "verbs": ["ListIdentifiers"],
        "pattern": r"Unexpected child with tag '\{http://www\.openarchives\.org/OAI/2\.0/\}record'",
        "reason": (
            "ListIdentifiers lists a deleted record as a whole <record> around its header "
            "(the same getDeletedRecords as ListRecords), where the schema wants the header "
            "alone; Silene harvests with ListRecords"
        ),
    },
]

# What PMB 8.1.1.8 does that the protocol forbids, found on the instance
# (not a schema error): the generic suite proves each one is still there
# before it takes another route, and reports it.
PROTOCOL_DEVIATIONS: list[dict[str, Any]] = [
    {
        "code": "window_to_the_minute",
        "reason": (
            "iso8601::iso8601_to_unixtime (admin/connecteurs/out/oai/oai_out_protocol.class.php) "
            "reads the seconds from the wrong variable ($time[2], a ':'): 'from' and 'until' "
            "are read to the minute, while the granularity Identify declares is the second. "
            "A 'from' then starts up to 59 s early: Silene's incremental harvest (from its "
            "last responseDate, 'from' only) reads a few records twice and misses none. "
            "getRecordIdsBySet also keeps a window's ids for the record cache's duration "
            "(one second here) under a key holding that minute but not which bound it is: "
            "the suite waits it out between a 'from' and an 'until' on the same minute"
        ),
    },
]


def _key(text: str) -> str:
    return unicodedata.normalize("NFC", text).strip()


def read_notices(path: Path) -> list[tuple[int, int, str]]:
    """``(notice_id, statut, n_resume)`` rows of the harness's TSV."""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        notice_id, status, description = line.split("\t", 2)
        rows.append((int(notice_id), int(status), description.replace("\\n", "\n")))
    return rows


def match(
    projection: dict[str, Any], setup: dict[str, Any], notices: list[tuple[int, int, str]]
) -> tuple[dict[str, int], list[dict[str, str]]]:
    """``dataset id -> notice_id``, and the records PMB did not load."""
    by_description = {_key(d): rid for rid, d in projection["descriptions"].items()}
    status_of = {
        **{rid: int(setup["status_public"]) for rid in projection["records"]["public"]},
        **{rid: int(setup["status_reserved"]) for rid in projection["records"]["reserved"]},
    }
    found: dict[str, int] = {}
    for notice_id, status, description in notices:
        rid = by_description.get(_key(description))
        if rid is None:
            continue
        if rid in found:
            raise ValueError(f"{rid} loaded twice ({found[rid]}, {notice_id})")
        if status != status_of[rid]:
            raise ValueError(
                f"{rid} (notice {notice_id}) has status {status}, not {status_of[rid]}"
            )
        found[rid] = notice_id
    missing = [
        {"id": rid, "reason": "refused by PMB's import (a record needs a title, 200$a)"}
        for rid in projection["descriptions"]
        if rid not in found
    ]
    return found, missing


def build(
    dataset: dict[str, Any],
    projection: dict[str, Any],
    setup: dict[str, Any],
    notices: list[tuple[int, int, str]],
    mutate: list[str],
) -> dict[str, Any]:
    by_id = {str(r["id"]): r for r in dataset["records"]}
    ids, not_loaded = match(projection, setup, notices)
    refused = {m["id"] for m in not_loaded}
    public = [i for i in projection["records"]["public"] if i not in refused]
    reserved = [i for i in projection["records"]["reserved"] if i not in refused]
    namespace = str(setup["repository_identifier"])
    mutable = [i for i in public if not by_id[i]["roles"] and not by_id[i].get("edge_cases")]
    tokens = {
        c["token"]: {"token": c["token"], "label": c["label"], "case": "dataset"}
        for c in dataset["canaries"]
    }
    return {
        "descriptor_version": DESCRIPTOR_VERSION,
        "name": f"PMB {projection['pmb_version']}",
        "software": "PMB",
        "version": projection["pmb_version"],
        "variant": None,
        "base_url": setup["oai_url"],
        "dataset": projection["dataset"],
        "fingerprint_sha256": projection["fingerprint_sha256"],
        "identifiers": {i: f"oai:{namespace}:{ids[i]}" for i in sorted(ids)},
        "notice_ids": {i: ids[i] for i in sorted(ids)},
        "public": public,
        "hidden": reserved,
        "deleted": [],
        "identifiers_only": [],
        "deleted_record": "persistent",
        "sets": {str(setup["set_spec"]): list(public)},
        "titles": {i: by_id[i].get("title") for i in public},
        "canaries": sorted(tokens.values(), key=lambda c: c["token"]),
        "not_loaded": not_loaded,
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

    A changed record is no longer ``mutable``: no later suite changes it
    again. A modified title gains the suffix ``pmb.sh mutate`` writes. A
    record leaving the set (hidden, deleted) leaves its members; shown
    again, it is back in it.
    """
    if action not in {*_MOVES, "modify"}:
        raise ValueError(f"unknown action {action!r}")
    unknown = [i for i in ids if i not in descriptor["identifiers"]]
    if unknown:
        raise ValueError(f"not in the descriptor: {unknown[:3]}")
    out: dict[str, Any] = json.loads(json.dumps(descriptor))
    [spec] = list(out["sets"])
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
            members = out["sets"][spec]
            if action == "show" and i not in members:
                members.append(i)
            elif action != "show" and i in members:
                members.remove(i)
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


def _ids_main(argv: list[str]) -> int:
    """Print the notice ids of dataset ids read on stdin (for ``pmb.sh mutate``)."""
    parser = argparse.ArgumentParser(description="notice ids of dataset ids")
    parser.add_argument("--descriptor", type=Path, required=True)
    args = parser.parse_args(argv)
    descriptor = json.loads(args.descriptor.read_text(encoding="utf-8"))
    for line in sys.stdin:
        if line.strip():
            print(int(descriptor["notice_ids"][line.strip()]))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["apply"]:
        return _apply_main(argv[1:])
    if argv[:1] == ["ids"]:
        return _ids_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--projection", type=Path, required=True)
    parser.add_argument("--setup", type=Path, required=True)
    parser.add_argument("--notices", type=Path, required=True)
    parser.add_argument("--mutate", type=Path, required=True, help="pmb.sh")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    descriptor = build(
        json.loads(args.dataset.read_text(encoding="utf-8")),
        json.loads(args.projection.read_text(encoding="utf-8")),
        json.loads(args.setup.read_text(encoding="utf-8")),
        read_notices(args.notices),
        [str(args.mutate.resolve()), "mutate"],
    )
    args.out.write_text(json.dumps(descriptor, indent=2, ensure_ascii=False) + "\n", "utf-8")
    loaded = len(descriptor["identifiers"])
    print(
        f"PMB OAI descriptor: {loaded} records loaded, {len(descriptor['not_loaded'])} refused",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
