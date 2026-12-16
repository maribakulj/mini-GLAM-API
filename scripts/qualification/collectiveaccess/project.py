"""The CollectiveAccess projection of ``silene-synthetic-v1`` (lot L5-h; D-5, I-45).

Usage::

    python scripts/qualification/collectiveaccess/project.py \
        --dataset silene-synthetic-v1.json --out DIR/projection.json

Writes the projection ``php/populate.php`` loads into Providence 2.0.12
through its own model (``ca_objects``, ``ca_collections``,
``ca_object_representations``) and the preflight reads: which record is in
which case and where each canary lives in CollectiveAccess.

Deterministic, standard library only. The dataset is not changed: its
fingerprint, on which Omeka S is qualified, stays the same (D-5).

The cases (plan L5-h: an object with ``access=0``, a restricted
representation, a relation to a private object, a private collection):

* a record becomes an object (type ``document``) whose ``idno`` is its
  dataset id, with the access code 1 (``public_access``) when it is
  public; a private record has the code 0 (``internal_only``), the last
  five the code 2 (``restricted_public_access``): another code than 1 is
  never public for Silene unless widened (I-32, I-45);
* the title is the preferred label; a record with no title gets
  ``[BLANK]``, CollectiveAccess's own placeholder (a label cannot be
  empty), which Silene reads as no title;
* ``description`` goes to the ``description`` element, the first date to
  ``date.dates_value``;
* a private value (a private description, a private first title) goes to
  ``internal_notes``, which Silene never asks for; ``internal_note`` (the
  non-approved field) to ``provenance``, public in CollectiveAccess and
  never asked for either;
* the subjects go to ``notes`` (one value, joined by ``; ``: the element
  takes one value), never asked for: the subject canaries of private
  records are in CollectiveAccess too;
* each medium becomes a representation without media file
  (``allow_representations_without_media``), its title the
  representation's label, access 1 when public and 0 when not; the
  primary one is ``primary_media`` or the first;
* each relation becomes an object-to-object relation (``related``);
* each collection becomes a collection (type ``internal``), access 1 when
  public and 0 for the private one, whose label and description carry
  its canaries; an object is ``part_of`` each of its collections.

Not projected, with the reason in the projection: creators, type,
languages and rights (the profile's Dublin Core reads none of them in V1).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

CA_VERSION = "2.0.12"
OBJECT_TYPE = "document"
COLLECTION_TYPE = "internal"
REPRESENTATION_TYPE = "front"
OBJECT_RELATION = "related"
COLLECTION_RELATION = "part_of"
BLANK = "[BLANK]"
PUBLIC = 1
PRIVATE = 0
RESTRICTED = 2
RESTRICTED_COUNT = 5

# Where a canary may live in CollectiveAccess (the preflight builds its SQL
# from these names only): object and collection labels, attribute values,
# representation labels.
PLACES = (
    "object_label",
    "object_description",
    "object_internal_notes",
    "object_provenance",
    "object_notes",
    "representation_label",
    "collection_label",
    "collection_description",
)

NOT_PROJECTED = {
    "creators": "no entity is created: the profile reads no creator in V1",
    "type": "every object is a document; the dataset's type is not kept",
    "language": "not read by the profile in V1",
    "rights": "not read by the profile in V1",
    "media.html": "representations have no media file; only their label and access",
}


def _code(record: dict[str, Any], restricted: set[str]) -> int:
    if record["public"]:
        return PUBLIC
    return RESTRICTED if str(record["id"]) in restricted else PRIVATE


def project(dataset: dict[str, Any]) -> dict[str, Any]:
    records = dataset["records"]
    private = [str(r["id"]) for r in records if not r["public"]]
    restricted = set(private[-RESTRICTED_COUNT:])
    canary_places: list[dict[str, Any]] = []
    labels = {c["token"]: c["label"] for c in dataset["canaries"]}

    def place(text: str | None, where: str, record: str | None, case: str) -> None:
        for token in labels:
            if text and token in text:
                canary_places.append(
                    {
                        "token": token,
                        "label": labels[token],
                        "place": where,
                        "record": record,
                        "case": case,
                    }
                )

    collections = []
    for col in dataset["collections"]:
        cid = str(col["id"])
        case = "collection" if col["public"] else "private_collection"
        collections.append(
            {
                "idno": cid,
                "label": col["title"],
                "description": col.get("description"),
                "access": PUBLIC if col["public"] else PRIVATE,
            }
        )
        place(col["title"], "collection_label", cid, case)
        place(col.get("description"), "collection_description", cid, case)

    objects = []
    cases: dict[str, list[str]] = {"public": [], "private": [], "restricted": []}
    for record in records:
        rid = str(record["id"])
        code = _code(record, restricted)
        bucket = "public" if code == PUBLIC else "restricted" if code == RESTRICTED else "private"
        cases[bucket].append(rid)
        case = "public" if code == PUBLIC else "private_object"
        notes = [str(v["value"]) for v in record.get("private_values") or [] if v.get("value")]
        media = record.get("media") or []
        primary = record.get("primary_media") or (media[0]["id"] if media else None)
        representations = [
            {
                "key": str(m["id"]),
                "label": str(m["title"]),
                "access": PUBLIC if m["public"] else PRIVATE,
                "primary": str(m["id"]) == primary,
            }
            for m in media
        ]
        dates = [str(d) for d in record.get("dates") or []]
        obj = {
            "idno": rid,
            "label": record.get("title") or BLANK,
            "access": code,
            "description": record.get("description"),
            "date": dates[0] if dates else None,
            "internal_notes": notes,
            "provenance": record.get("internal_note"),
            "notes": "; ".join(str(s) for s in record.get("subjects") or []) or None,
            "collections": [str(c) for c in record.get("collections") or []],
            "related": [str(r) for r in record.get("relations") or []],
            "representations": representations,
        }
        objects.append(obj)
        place(obj["label"], "object_label", rid, case)
        place(obj["description"], "object_description", rid, case)
        for note in notes:
            place(note, "object_internal_notes", rid, "private_value")
        place(obj["provenance"], "object_provenance", rid, "unapproved_field")
        place(obj["notes"], "object_notes", rid, case)
        for rep in representations:
            place(
                rep["label"],
                "representation_label",
                rid,
                "private_representation" if rep["access"] != PUBLIC else case,
            )
    found = {p["token"] for p in canary_places}
    missing = sorted(set(labels) - found)
    if missing:
        raise SystemExit(f"canaries with no place in CollectiveAccess: {missing[:5]}")
    return {
        "ca_version": CA_VERSION,
        "dataset": dataset["dataset"],
        "fingerprint_sha256": dataset["fingerprint_sha256"],
        "types": {
            "object": OBJECT_TYPE,
            "collection": COLLECTION_TYPE,
            "representation": REPRESENTATION_TYPE,
            "object_relation": OBJECT_RELATION,
            "collection_relation": COLLECTION_RELATION,
        },
        "public_codes": [PUBLIC],
        "blank_label": BLANK,
        "cases": cases,
        "collections": collections,
        "objects": objects,
        "canaries": sorted(canary_places, key=lambda p: (p["token"], p["place"])),
        "places": list(PLACES),
        "not_projected": NOT_PROJECTED,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    projection = project(dataset)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(projection, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
