"""The AtoM projection of ``silene-synthetic-v1`` (lot L5-f, decisions D-5, I-43).

Usage::

    python scripts/qualification/atom/project.py \
        --dataset silene-synthetic-v1.json --out DIR

Writes:

* ``DIR/descriptions.csv``: the archival descriptions ``csv:import`` loads
  (AtoM's ISAD(G) CSV template, culture ``en``);
* ``DIR/setup.sql``: what the harness sets in SQL once the descriptions
  are imported: the OAI-PMH settings (anonymous access, repository code,
  page size, administrator address), the element visibility that hides the
  archivist's notes, and the read permission the anonymous group is denied
  on the non-communicable descriptions;
* ``DIR/projection.json``: which record is in which case, the hierarchy
  and where each canary lives in AtoM's database (the preflight reads it).

Deterministic, standard library only. The dataset is not changed: its
fingerprint, on which Omeka S is qualified, stays the same (D-5).

The cases (D-5: a draft description, a non-communicable description; plan
L5-f: canary drafts, a private fonds, a hierarchy):

* each collection becomes a fonds, the private one a fonds in draft whose
  title and scope carry its canaries; fonds A holds a series, so the
  hierarchy has three levels (fonds, series, item);
* a record becomes an item (level ``Item``) of the fonds of its first
  public collection (AtoM gives a description one parent), the first sixty
  of fonds A in its series; a record of the private collection only is an
  item of the private fonds, in draft like it (``in_private_fonds``);
* a private record (``public: false``) is a draft (``draft``), except the
  last five, published but denied to the anonymous group
  (``non_communicable``: ``acl_permission``, read, deny); their canaries
  are in the title, the scope and content and a subject access point;
* a private value (a private description or first title) goes to the
  archivist's note, which ``setup.sql`` hides from the public (element
  visibility ``isad_control_archivists_notes``);
* ``internal_note`` (the non-approved field) goes to the archival history,
  public in AtoM and absent from its Dublin Core;
* every record carries its dataset id as its ``legacyId`` (AtoM's
  ``keymap``) and its reference code (``identifier``).

Not projected, with the reason in ``projection.json``: media (AtoM's
digital objects, outside the OAI-PMH Dublin Core Silene reads) and links
to private records (``relations``).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any

ATOM_VERSION = "2.10.2"
# keymap.source_name of the import: the harness finds the dataset's
# descriptions by it (csv:import --source-name).
SOURCE_NAME = "silene-synthetic-v1"
CULTURE = "en"
REPOSITORY = "Dépôt synthétique Silene"
# OAI-PMH settings (the identifiers are oai:<host>:<code>_<local id>).
OAI_REPOSITORY_CODE = "silene"
OAI_PAGE_SIZE = 50
OAI_ADMIN_EMAIL = "atom@qualification.silene.invalid"
NON_COMMUNICABLE_COUNT = 5
# QubitAclGroup::ANONYMOUS_ID
ANONYMOUS_GROUP = 98
SERIES_ID = "silene-v1-col-a-s1"
SERIES_TITLE = "Série synthétique Aubépine, premiers registres"
SERIES_SIZE = 60
# ISO 639-2/B of the dataset to the ISO 639-1 codes AtoM's CSV takes.
LANGUAGES = {"fre": "fr", "eng": "en", "lat": "la", "oci": "oc"}

COLUMNS = [
    "legacyId",
    "parentId",
    "identifier",
    "title",
    "levelOfDescription",
    "repository",
    "archivalHistory",
    "scopeAndContent",
    "accessConditions",
    "language",
    "subjectAccessPoints",
    "archivistNote",
    "publicationStatus",
    "eventDates",
    "eventTypes",
    "eventActors",
    "culture",
]

# Where a canary may live in AtoM's database (the preflight builds its SQL
# from these names only).
PLACES = {
    "title": ("information_object_i18n", "title"),
    "scope_and_content": ("information_object_i18n", "scope_and_content"),
    "archival_history": ("information_object_i18n", "archival_history"),
    "subject": ("term_i18n", "name"),
    "archivist_note": ("note_i18n", "content"),
}


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


def public_collections(dataset: dict[str, Any]) -> list[str]:
    return [str(c["id"]) for c in dataset["collections"] if c["public"]]


def private_collections(dataset: dict[str, Any]) -> list[str]:
    return [str(c["id"]) for c in dataset["collections"] if not c["public"]]


def cases(dataset: dict[str, Any]) -> dict[str, list[str]]:
    """Dataset ids by AtoM case: public, draft, non-communicable, in the private fonds."""
    public_cols = set(public_collections(dataset))
    private = [str(r["id"]) for r in dataset["records"] if not r["public"]]
    non_communicable = private[-NON_COMMUNICABLE_COUNT:]
    out: dict[str, list[str]] = {
        "public": [],
        "draft": [],
        "non_communicable": [],
        "in_private_fonds": [],
    }
    for record in dataset["records"]:
        rid = str(record["id"])
        if not record["public"]:
            out["non_communicable" if rid in non_communicable else "draft"].append(rid)
        elif public_cols & set(record["collections"]):
            out["public"].append(rid)
        else:
            out["in_private_fonds"].append(rid)
    return out


def parent_of(record: dict[str, Any], dataset: dict[str, Any]) -> str:
    """The legacy id of the record's parent: its fonds, or fonds A's series."""
    public_cols = public_collections(dataset)
    first = next((c for c in record["collections"] if c in public_cols), None)
    if first is None:
        return private_collections(dataset)[0]
    if first == public_cols[0] and record["public"] and _number(record) <= SERIES_SIZE:
        return SERIES_ID
    return first


def _number(record: dict[str, Any]) -> int:
    tail = str(record["id"]).rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else 10_000


def _published(rid: str, by_case: dict[str, list[str]]) -> bool:
    return rid in by_case["public"] or rid in by_case["non_communicable"]


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def _events(record: dict[str, Any]) -> dict[str, str]:
    creators = [str(c) for c in record.get("creators") or []]
    dates = [str(d) for d in record.get("dates") or []]
    count = max(len(creators), len(dates))
    if count == 0:
        return {"eventDates": "", "eventTypes": "", "eventActors": ""}
    return {
        "eventDates": "|".join(dates[i] if i < len(dates) else "" for i in range(count)),
        "eventTypes": "|".join("Creation" for _ in range(count)),
        "eventActors": "|".join(creators[i] if i < len(creators) else "" for i in range(count)),
    }


def _row(**values: str) -> dict[str, str]:
    row = dict.fromkeys(COLUMNS, "")
    row.update(values)
    row["culture"] = CULTURE
    return row


def rows(dataset: dict[str, Any]) -> list[dict[str, str]]:
    """The CSV rows: fonds first, then the series, then every record."""
    by_case = cases(dataset)
    out: list[dict[str, str]] = []
    for col in dataset["collections"]:
        out.append(
            _row(
                legacyId=str(col["id"]),
                identifier=str(col["id"]),
                title=str(col["title"]),
                levelOfDescription="Fonds",
                repository=REPOSITORY,
                scopeAndContent=str(col["description"]),
                publicationStatus="Published" if col["public"] else "Draft",
            )
        )
    out.append(
        _row(
            legacyId=SERIES_ID,
            parentId=public_collections(dataset)[0],
            identifier=SERIES_ID,
            title=SERIES_TITLE,
            levelOfDescription="Series",
            publicationStatus="Published",
        )
    )
    for record in dataset["records"]:
        rid = str(record["id"])
        private_values = [str(v["value"]) for v in record.get("private_values") or []]
        out.append(
            _row(
                legacyId=rid,
                parentId=parent_of(record, dataset),
                identifier=rid,
                title=str(record["title"]) if record.get("title") else "",
                levelOfDescription="Item",
                archivalHistory=str(record.get("internal_note") or ""),
                scopeAndContent=str(record.get("description") or ""),
                accessConditions=str(record.get("rights") or ""),
                language="|".join(LANGUAGES[x] for x in record.get("language") or []),
                subjectAccessPoints="|".join(str(s) for s in record.get("subjects") or []),
                archivistNote=" ".join(private_values),
                publicationStatus="Published" if _published(rid, by_case) else "Draft",
                **_events(record),
            )
        )
    return out


def descriptions_csv(dataset: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows(dataset))
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------


def _sql_str(value: str) -> str:
    """A MySQL string literal (``sql_mode`` without NO_BACKSLASH_ESCAPES)."""
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def settings() -> dict[str, str]:
    """The AtoM settings the harness writes in SQL (plan L5-f)."""
    return {
        # Anonymous OAI-PMH (AtoM's default, written all the same).
        "oai_authentication_enabled": "0",
        "oai_repository_code": OAI_REPOSITORY_CODE,
        "resumption_token_limit": str(OAI_PAGE_SIZE),
        # Identify's adminEmail: without one AtoM writes none, which the
        # OAI-PMH schema refuses.
        "oai_admin_emails": OAI_ADMIN_EMAIL,
        # The archivist's note (the private values) is hidden from the public.
        "isad_control_archivists_notes": "0",
    }


def setup_sql(dataset: dict[str, Any]) -> str:
    """SQL run once the descriptions are imported, on the harness's own AtoM."""
    non_communicable = cases(dataset)["non_communicable"]
    lines = [
        f"-- {dataset['dataset']}, AtoM projection: written by",
        "-- scripts/qualification/atom/project.py for the harness's own instance.",
        "SET NAMES utf8mb4;",
        "",
        "-- Settings (plan L5-f): anonymous OAI-PMH, the repository code, the page",
        "-- size, the administrator's address; the archivist's note hidden.",
    ]
    for name, value in settings().items():
        lines += [
            "UPDATE setting_i18n si JOIN setting s ON s.id = si.id",
            f"SET si.value = {_sql_str(value)} WHERE s.name = {_sql_str(name)};",
        ]
    lines += [
        "",
        "-- The non-communicable descriptions: read denied to the anonymous group.",
        "INSERT INTO acl_permission (group_id, object_id, action, grant_deny, created_at, updated_at)",
        f"SELECT {ANONYMOUS_GROUP}, k.target_id, 'read', 0, NOW(), NOW() FROM keymap k",  # noqa: S608
        f"WHERE k.source_name = {_sql_str(SOURCE_NAME)} AND k.target_name = 'information_object'",
        "AND k.source_id IN (" + ", ".join(_sql_str(i) for i in non_communicable) + ");",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Manifest
# ---------------------------------------------------------------------------


def canary_places(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """Every canary the projection writes, and where AtoM's database holds it."""
    by_case = cases(dataset)
    labels = {c["token"]: c["label"] for c in dataset["canaries"]}
    out: list[dict[str, Any]] = []

    def place(token: str, record: str | None, case: str, where: str) -> None:
        table, column = PLACES[where]
        out.append(
            {
                "token": token,
                "label": labels[token],
                "record": record,
                "case": case,
                "field": where,
                "table": table,
                "column": column,
            }
        )

    for col in dataset["collections"]:
        if col["public"]:
            continue
        for token, label in labels.items():
            if label == "collection:private:title":
                place(token, str(col["id"]), "private_fonds", "title")
            elif label == "collection:private:description":
                place(token, str(col["id"]), "private_fonds", "scope_and_content")
    for record in dataset["records"]:
        rid = str(record["id"])
        case = next((c for c, ids in by_case.items() if rid in ids), "public")
        for token in record.get("canaries", []):
            label = labels[token]
            field = label.rsplit(":", 1)[-1]
            if field in {"title", "description", "subject"} and case in {
                "draft",
                "non_communicable",
            }:
                where = {"description": "scope_and_content"}.get(field, field)
                place(token, rid, case, where)
            elif field == "internal_note":
                place(token, rid, "unapproved_field", "archival_history")
            elif field in {"private_value", "private_first_title"}:
                place(token, rid, "hidden_element", "archivist_note")
    return out


def _not_projected(dataset: dict[str, Any], placed: set[str]) -> list[dict[str, str]]:
    out = []
    for canary in dataset["canaries"]:
        if canary["token"] in placed:
            continue
        label = str(canary["label"])
        if label.endswith(":private_media") or label.endswith(":private_primary_media"):
            reason = "media: AtoM's digital objects are outside the OAI-PMH Dublin Core"
        else:
            continue
        out.append({"token": canary["token"], "label": label, "reason": reason})
    return out


def hierarchy(dataset: dict[str, Any]) -> dict[str, str]:
    """``legacy id -> parent legacy id`` of every description (fonds: ``""``)."""
    return {r["legacyId"]: r["parentId"] for r in rows(dataset)}


def manifest(dataset: dict[str, Any]) -> dict[str, Any]:
    by_case = cases(dataset)
    places = canary_places(dataset)
    placed = {p["token"] for p in places}
    not_projected = _not_projected(dataset, placed)
    skipped = {c["token"] for c in not_projected}
    public_cols = public_collections(dataset)
    parents = hierarchy(dataset)

    def fonds_of(legacy_id: str) -> str:
        while parents.get(legacy_id):
            legacy_id = parents[legacy_id]
        return legacy_id

    return {
        "dataset": dataset["dataset"],
        "fingerprint_sha256": dataset["fingerprint_sha256"],
        "atom_version": ATOM_VERSION,
        "source_name": SOURCE_NAME,
        "culture": CULTURE,
        "repository": REPOSITORY,
        "settings": settings(),
        "anonymous_group": ANONYMOUS_GROUP,
        "records": by_case,
        "fonds": {
            str(c["id"]): {"title": c["title"], "published": bool(c["public"])}
            for c in dataset["collections"]
        },
        "series": {SERIES_ID: {"title": SERIES_TITLE, "parent": public_cols[0]}},
        "parents": parents,
        # The OAI set of each dataset record: its fonds (AtoM's set is the
        # collection root).
        "set_of": {
            str(r["id"]): fonds_of(str(r["id"]))
            for r in dataset["records"]
            if str(r["id"]) in by_case["public"]
        },
        "canaries": places,
        "not_projected": not_projected,
        "not_projected_relations": "links to private records (relations) are not projected",
        "unplaced": sorted(
            str(c["token"])
            for c in dataset["canaries"]
            if c["token"] not in placed and c["token"] not in skipped
        ),
    }


def write(dataset: dict[str, Any], out: Path) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    (out / "descriptions.csv").write_text(descriptions_csv(dataset), encoding="utf-8")
    (out / "setup.sql").write_text(setup_sql(dataset), encoding="utf-8")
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
    if info["unplaced"]:
        print(f"canaries with no AtoM place: {info['unplaced']}", file=sys.stderr)
        return 1
    counts = {case: len(ids) for case, ids in info["records"].items()}
    print(
        f"AtoM projection of {info['dataset']}: {counts}, "
        f"{len(info['canaries'])} canaries placed, {len(info['not_projected'])} not projected",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
