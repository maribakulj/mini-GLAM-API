"""The PMB projection of ``silene-synthetic-v1`` (lot L5-j0, decisions D-5, I-47).

Usage::

    python scripts/qualification/pmb/project.py --dataset silene-synthetic-v1.json --out DIR

Writes:

* ``DIR/public.mrc``: the public records, UNIMARC in ISO 2709, UTF-8
  (100$a positions 26-27 ``50``), in the dataset's order. PMB's own import
  form (Administration > Imports > Notices, function ``func_pmb``) loads it
  with the status "Sans statut particulier", visible at the OPAC;
* ``DIR/reserved.mrc``: the private records, loaded the same way with the
  harness's status "Réservé (jeu synthétique)", hidden at the OPAC;
* ``DIR/projection.json``: which record is in which case and file, its
  description, where each canary lives in PMB's database, and what
  the projection leaves out, with the reason.

Deterministic, standard library only. The dataset is not changed: its
fingerprint stays the same (D-5).

The cases (plan L5-j0):

* a public record (``public: true``) gets PMB's default status, visible
  at the OPAC; a private one the harness's reserved status. The OAI
  repository publishes the set of records in the default status: a
  reserved record is never in it;
* ``internal_note`` goes to 610$a (free keywords, ``index_l``): public at
  the source, absent from PMB's Dublin Core, never approved by Silene's
  ``oai-dc-v1`` mapping. PMB's ``pmb_xml_unimarc`` format carries it: the
  generic suite proves that format never reaches Silene;
* the dataset id goes to 001, which PMB's import does not keep: the
  harness finds each record by its description (330$a, ``n_resume``,
  unique in the dataset) and checks its status;
* not projected, with the reason: private values of public records (PMB
  hides no field of a record at the OPAC by its status), media (items and
  digital documents need their own import, out of this attempt), links to
  private records, and the private collection (no collection is
  projected: PMB's OAI sets are the harness's set of public records).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

PMB_VERSION = "8.1.1.8"
FIELD_TERMINATOR = b"\x1e"
RECORD_TERMINATOR = b"\x1d"
SUBFIELD_DELIMITER = b"\x1f"
FILES = {"public": "public.mrc", "reserved": "reserved.mrc"}
STATUS_PUBLIC = "Sans statut particulier"
STATUS_RESERVED = "Réservé (jeu synthétique)"
INTERNAL_NOTE_FIELD = ("610", "a")

Field = tuple[str, str] | tuple[str, str, list[tuple[str, str]]]


def _year(record: dict[str, Any]) -> str | None:
    for date in record.get("dates") or []:
        if len(date) >= 4 and date[:4].isdigit():
            return str(date[:4])
    return None


def unimarc_100(record: dict[str, Any]) -> str:
    """UNIMARC 100$a (36 characters): Unicode (``50``) at positions 26-27."""
    year = _year(record)
    value = (
        "20261214"  # 0-7 date entered on file
        + ("d" if year else "u")  # 8 type of publication date
        + (year or "    ")  # 9-12 date 1
        + "    "  # 13-16 date 2
        + "u  "  # 17-19 target audience
        + "y"  # 20 government publication
        + "0"  # 21 modified record
        + "fre"  # 22-24 language of cataloguing
        + "y"  # 25 transliteration
        + "50  "  # 26-29 character sets: ISO 10646 (Unicode)
        + "    "  # 30-33 additional character sets
        + "ba"  # 34-35 script of title: latin
    )
    assert len(value) == 36
    return value


def iso2709(fields: list[Field]) -> bytes:
    """One UNIMARC record in ISO 2709 (lengths in bytes of UTF-8)."""
    directory = b""
    data = b""
    for field in fields:
        if len(field) == 2:
            body = field[1].encode("utf-8") + FIELD_TERMINATOR
        else:
            _tag, indicators, subfields = field
            body = (
                indicators.encode("ascii")
                + b"".join(
                    SUBFIELD_DELIMITER + code.encode("ascii") + value.encode("utf-8")
                    for code, value in subfields
                )
                + FIELD_TERMINATOR
            )
        if len(body) > 9999:
            raise ValueError(f"field {field[0]} longer than ISO 2709 allows")
        directory += field[0].encode("ascii") + b"%04d" % len(body) + b"%05d" % len(data)
        data += body
    base = 24 + len(directory) + 1
    total = base + len(data) + 1
    if total > 99999:
        raise ValueError("record longer than ISO 2709 allows")
    leader = b"%05d" % total + b"nam0 22" + b"%05d" % base + b"   450 "
    assert len(leader) == 24
    return leader + directory + FIELD_TERMINATOR + data + RECORD_TERMINATOR


def _name(creator: str) -> list[tuple[str, str]]:
    surname, _, forename = creator.partition(", ")
    return [("a", surname)] + ([("b", forename)] if forename else [])


def unimarc_fields(record: dict[str, Any]) -> list[Field]:
    """One dataset record as UNIMARC fields, in tag order."""
    fields: list[Field] = [
        ("001", str(record["id"])),
        ("100", "  ", [("a", unimarc_100(record))]),
    ]
    for language in record.get("language") or []:
        fields.append(("101", "0 ", [("a", str(language))]))
    if record.get("title"):
        fields.append(("200", "1 ", [("a", str(record["title"]))]))
    if record.get("dates"):
        fields.append(("210", "  ", [("d", str(record["dates"][0]))]))
    fields.append(("330", "  ", [("a", str(record["description"]))]))
    for subject in record.get("subjects") or []:
        fields.append(("606", "  ", [("a", str(subject))]))
    if record.get("internal_note"):
        tag, code = INTERNAL_NOTE_FIELD
        fields.append((tag, "  ", [(code, str(record["internal_note"]))]))
    for k, creator in enumerate(record.get("creators") or []):
        fields.append(("700" if k == 0 else "701", " 1", _name(str(creator))))
    return fields


def cases(dataset: dict[str, Any]) -> dict[str, list[str]]:
    """Dataset ids by PMB case, in the dataset's (and the files') order."""
    return {
        "public": [str(r["id"]) for r in dataset["records"] if r["public"]],
        "reserved": [str(r["id"]) for r in dataset["records"] if not r["public"]],
    }


def canary_places(dataset: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Where PMB holds each canary, and those the projection leaves out."""
    labels = {c["token"]: c["label"] for c in dataset["canaries"]}
    placed: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []

    def out(token: str, reason: str) -> None:
        left.append({"token": token, "label": labels[token], "reason": reason})

    for record in dataset["records"]:
        rid = str(record["id"])
        tokens = list(record.get("canaries") or [])
        if not record["public"]:
            for token in tokens:
                placed.append(
                    {
                        "token": token,
                        "label": labels[token],
                        "record": rid,
                        "case": "reserved_record",
                        "table": "notices",
                    }
                )
            continue
        note = str(record.get("internal_note") or "")
        for token in tokens:
            if token in note:
                placed.append(
                    {
                        "token": token,
                        "label": labels[token],
                        "record": rid,
                        "case": "free_keyword",
                        "marc": "$".join(INTERNAL_NOTE_FIELD),
                        "table": "notices",
                        "column": "index_l",
                    }
                )
            elif any(token in str(v["value"]) for v in record.get("private_values") or []):
                out(token, "private value of a public record: PMB hides no field by status")
            elif any(token in json.dumps(m, ensure_ascii=False) for m in record.get("media") or []):
                out(token, "media: items and digital documents are not projected")
            else:
                out(token, "not projected")
    for col in dataset["collections"]:
        if col["public"]:
            continue
        for c in dataset["canaries"]:
            if c["label"].startswith("collection:"):
                out(c["token"], "private collection: no collection is projected")
    return placed, left


def manifest(dataset: dict[str, Any]) -> dict[str, Any]:
    by_case = cases(dataset)
    placed, left = canary_places(dataset)
    by_id = {str(r["id"]): r for r in dataset["records"]}
    return {
        "dataset": dataset["dataset"],
        "fingerprint_sha256": dataset["fingerprint_sha256"],
        "pmb_version": PMB_VERSION,
        "marcflavour": "UNIMARC",
        "files": FILES,
        "statuses": {"public": STATUS_PUBLIC, "reserved": STATUS_RESERVED},
        "records": by_case,
        # The key the harness checks each imported record against.
        "descriptions": {
            rid: str(by_id[rid]["description"]) for ids in by_case.values() for rid in ids
        },
        "internal_note_field": "$".join(INTERNAL_NOTE_FIELD),
        "canaries": placed,
        "not_projected": left,
    }


def write(dataset: dict[str, Any], out: Path) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    by_id = {str(r["id"]): r for r in dataset["records"]}
    for case, ids in cases(dataset).items():
        data = b"".join(iso2709(unimarc_fields(by_id[i])) for i in ids)
        (out / FILES[case]).write_bytes(data)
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
    counts = {case: len(ids) for case, ids in info["records"].items()}
    print(
        f"PMB projection of {info['dataset']}: {counts}, {len(info['canaries'])} canaries "
        f"placed, {len(info['not_projected'])} not projected",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
