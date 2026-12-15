"""The Koha projection of ``silene-synthetic-v1`` (lot L5-b, decisions D-5, I-46).

Usage::

    python scripts/qualification/koha/project.py \
        --dataset silene-synthetic-v1.json --flavour marc21 --out DIR

Writes, for one MARC flavour (``marc21`` or ``unimarc``; one Koha instance
per flavour, I-46):

* ``DIR/records.xml``: a MARCXML collection that ``bulkmarcimport.pl``
  loads, items included (952 in MARC21, 995 in UNIMARC);
* ``DIR/setup.sql``: what the harness sets in SQL before the import:
  system preferences, the framework rows the cases need, a library, two
  item types, a patron category and a patron, and the OAI sets with their
  mappings;
* ``DIR/koha-oai.yaml``: the file ``OAI-PMH:ConfFile`` names;
* ``DIR/deleted.txt``: the dataset ids the harness deletes after the import
  (they go to ``deletedbiblio``, ``OAI-PMH:DeletedRecord`` being
  ``persistent``);
* ``DIR/projection.json``: which record is in which case, the sets and
  where each canary lives in Koha's database (the preflight reads it).

Deterministic, standard library only. The dataset is not changed: its
fingerprint, on which Omeka S is qualified, stays the same (D-5).

The cases (D-5, plan L5-b):

* every record carries its dataset id in 035$a: Koha keeps the field in
  both flavours (UNIMARC 001 is Koha's biblionumber, MARC21 001 is kept as
  well);
* a private record (``public: false``) is suppressed from the OPAC (942$n
  = 1, ``OpacSuppression``), except the last five, which are loaded and
  then deleted (``deletedbiblio``); their canaries stay in Koha's database;
* a private media becomes a hidden item (item type ``SLNRES``, hidden by
  the ``OpacHiddenItems`` rule) whose public note carries the canary; a
  public media becomes a visible item (``SLNDOC``); a record without media
  gets one visible item, a deleted one none;
* ``internal_note`` goes to the first item's non-public note (MARC21 952$x,
  hidden at the OPAC by Koha's default framework; UNIMARC 995$z, which the
  default framework does not hide);
* a private value (a private description or first title) goes to a
  subfield hidden at the OPAC: MARC21 541$a (hidden by the default
  framework), UNIMARC 317$a (made hidden by ``setup.sql``);
* collections become OAI sets through the local field 977$a, except the
  private one: Koha's sets have no visibility, so a private collection has
  no Koha equivalent (its canaries are listed as not projected). A third
  set, ``silene-v1-retraits``, holds only the deleted records;
* a patron's circulation note carries a canary of the projection itself
  (label ``koha:patron:borrowernotes``, derived like the dataset's own):
  no patron data must ever reach a public surface.

Links to private records (``relations``) are not projected.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

MARC_NS = "http://www.loc.gov/MARC21/slim"
FLAVOURS = ("marc21", "unimarc")
KOHA_VERSION = "25.11.11"
# Paths inside the Koha container (install.sh mounts DIR there).
CONTAINER_DIR = "/silene"
KOHA_DIR = "/kohadevbox/koha"

BRANCH = "SLN"
ITYPE_VISIBLE = "SLNDOC"
ITYPE_HIDDEN = "SLNRES"
PATRON_CATEGORY = "SLNPAT"
PATRON_CARDNUMBER = "SILENE-P0001"
OPAC_HIDDEN_ITEMS_RULE = f"itype: [{ITYPE_HIDDEN}]"
DELETED_COUNT = 5
DELETED_SET = "silene-v1-retraits"
DELETED_SET_NAME = "Notices retirées (jeu synthétique)"
SET_KEY = ("977", "a")
IDENTIFIER = ("035", "a")
PATRON_CANARY_LABEL = "koha:patron:borrowernotes"

# Per flavour: where each case goes.
LAYOUT: dict[str, dict[str, Any]] = {
    "marc21": {
        "leader": "00000nam a2200000 a 4500",
        "item_tag": "952",
        "item": {
            "homebranch": "a",
            "holdingbranch": "b",
            "itype": "y",
            "barcode": "p",
            "public_note": "z",
            "nonpublic_note": "x",
        },
        "opac_hidden": ("541", "a"),
        "dc_xsl": "MARC21slim2OAIDC.xsl",
        "marcflavour": "MARC21",
    },
    "unimarc": {
        "leader": "00000nam  2200000   450 ",
        "item_tag": "995",
        "item": {
            "homebranch": "b",
            "holdingbranch": "c",
            "itype": "r",
            "barcode": "f",
            "public_note": "u",
            "nonpublic_note": "z",
        },
        "opac_hidden": ("317", "a"),
        "dc_xsl": "UNIMARCslim2OAIDC.xsl",
        "marcflavour": "UNIMARC",
    },
}


# ---------------------------------------------------------------------------
# MARCXML
# ---------------------------------------------------------------------------


def _datafield(tag: str, subfields: list[tuple[str, str]], ind1: str = " ", ind2: str = " ") -> str:
    body = "".join(
        f"<subfield code={quoteattr(code)}>{escape(value)}</subfield>" for code, value in subfields
    )
    return f"<datafield tag={quoteattr(tag)} ind1={quoteattr(ind1)} ind2={quoteattr(ind2)}>{body}</datafield>"


def _year(record: dict[str, Any]) -> str | None:
    for date in record.get("dates") or []:
        if len(date) >= 4 and date[:4].isdigit():
            return date[:4]
    return None


def _unimarc_100(record: dict[str, Any]) -> str:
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


def items_of(record: dict[str, Any], deleted: bool) -> list[dict[str, Any]]:
    """The record's items: one per media (hidden if private), else one visible."""
    if deleted:
        return []
    items: list[dict[str, Any]] = []
    for media in record.get("media") or []:
        items.append(
            {
                "itype": ITYPE_VISIBLE if media["public"] else ITYPE_HIDDEN,
                "public_note": str(media["title"]),
                "nonpublic_note": None,
            }
        )
    if not items:
        items.append({"itype": ITYPE_VISIBLE, "public_note": None, "nonpublic_note": None})
    if record.get("internal_note"):
        items[0]["nonpublic_note"] = str(record["internal_note"])
    return items


def _item_fields(flavour: str, record_index: int, items: list[dict[str, Any]]) -> list[str]:
    layout = LAYOUT[flavour]
    codes = layout["item"]
    out = []
    for k, item in enumerate(items, start=1):
        subfields = [
            (codes["homebranch"], BRANCH),
            (codes["holdingbranch"], BRANCH),
            (codes["itype"], item["itype"]),
            (codes["barcode"], f"SLN-{record_index:04d}-{k}"),
        ]
        if item["public_note"]:
            subfields.append((codes["public_note"], item["public_note"]))
        if item["nonpublic_note"]:
            subfields.append((codes["nonpublic_note"], item["nonpublic_note"]))
        out.append(_datafield(layout["item_tag"], subfields))
    return out


def marc_record(
    record: dict[str, Any],
    flavour: str,
    *,
    record_index: int,
    suppressed: bool,
    deleted: bool,
    set_keys: list[str],
) -> str:
    """One dataset record as a MARCXML ``<record>`` of ``flavour``."""
    layout = LAYOUT[flavour]
    rid = str(record["id"])
    creators = [str(c) for c in record.get("creators") or []]
    title = record.get("title")
    hidden_tag, hidden_code = layout["opac_hidden"]
    fields: list[str] = [f"<leader>{layout['leader']}</leader>"]
    if flavour == "marc21":
        fields.append(f'<controlfield tag="001">{escape(rid)}</controlfield>')
        fields.append(_datafield(IDENTIFIER[0], [(IDENTIFIER[1], rid)]))
        for language in record.get("language") or []:
            fields.append(_datafield("041", [("a", language)]))
        if creators:
            fields.append(_datafield("100", [("a", creators[0])], ind1="1"))
        if title:
            fields.append(_datafield("245", [("a", str(title))], ind1="1", ind2="0"))
        if record.get("dates"):
            fields.append(_datafield("260", [("c", record["dates"][0])]))
        if record.get("description"):
            fields.append(_datafield("520", [("a", str(record["description"]))]))
        if record.get("rights"):
            fields.append(_datafield("540", [("a", str(record["rights"]))]))
    else:
        fields.append(_datafield(IDENTIFIER[0], [(IDENTIFIER[1], rid)]))
        fields.append(_datafield("100", [("a", _unimarc_100(record))]))
        for language in record.get("language") or []:
            fields.append(_datafield("101", [("a", language)], ind1="0"))
        if title:
            title_subfields = [("a", str(title))]
            if creators:
                title_subfields.append(("f", creators[0]))
            fields.append(_datafield("200", title_subfields, ind1="1"))
        if record.get("dates"):
            fields.append(_datafield("210", [("d", record["dates"][0])]))
        if record.get("description"):
            fields.append(_datafield("330", [("a", str(record["description"]))]))
        if record.get("rights"):
            fields.append(_datafield("371", [("a", str(record["rights"]))], ind1="1"))
    # The OPAC-hidden subfield (541$a / 317$a) holds the private values.
    for value in record.get("private_values") or []:
        fields.append(_datafield(hidden_tag, [(hidden_code, str(value["value"]))]))
    if flavour == "marc21":
        for subject in record.get("subjects") or []:
            fields.append(_datafield("650", [("a", subject)], ind2="4"))
        if record.get("type"):
            fields.append(_datafield("655", [("a", str(record["type"]))], ind2="4"))
        for creator in creators[1:]:
            fields.append(_datafield("700", [("a", creator)], ind1="1"))
    else:
        for subject in record.get("subjects") or []:
            fields.append(_datafield("606", [("a", subject)]))
        if record.get("type"):
            fields.append(_datafield("608", [("a", str(record["type"]))]))
        if creators:
            fields.append(_datafield("700", [("a", creators[0])], ind2="1"))
        for creator in creators[1:]:
            fields.append(_datafield("701", [("a", creator)], ind2="1"))
    biblio_942 = [("c", ITYPE_VISIBLE)]
    if suppressed:
        biblio_942.append(("n", "1"))
    fields.append(_datafield("942", biblio_942))
    fields.extend(_item_fields(flavour, record_index, items_of(record, deleted)))
    for key in set_keys:
        fields.append(_datafield(SET_KEY[0], [(SET_KEY[1], key)]))
    return f'<record xmlns="{MARC_NS}">' + "".join(fields) + "</record>"


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------


def koha_canary(dataset: dict[str, Any], label: str) -> str:
    """A canary of the projection, derived like the dataset's own tokens."""
    digest = hashlib.sha256(f"{dataset['dataset']}:{dataset['seed']}:{label}".encode()).hexdigest()
    return f"{dataset['canary_prefix']}{digest[:12]}"


def cases(dataset: dict[str, Any]) -> dict[str, list[str]]:
    """Dataset ids by Koha case: ``public``, ``suppressed`` and ``deleted``."""
    private = [str(r["id"]) for r in dataset["records"] if not r["public"]]
    deleted = private[-DELETED_COUNT:]
    return {
        "public": [str(r["id"]) for r in dataset["records"] if r["public"]],
        "suppressed": private[:-DELETED_COUNT],
        "deleted": deleted,
    }


def oai_sets(dataset: dict[str, Any]) -> list[dict[str, Any]]:
    """The OAI sets: one per public collection, and one of deleted records only."""
    deleted = set(cases(dataset)["deleted"])
    out = []
    for col in dataset["collections"]:
        if not col["public"]:
            continue
        members = [str(r["id"]) for r in dataset["records"] if col["id"] in r["collections"]]
        out.append(
            {
                "spec": col["id"],
                "name": col["title"],
                "description": col["description"],
                "ids": members,
                "deleted_only": False,
            }
        )
    out.append(
        {
            "spec": DELETED_SET,
            "name": DELETED_SET_NAME,
            "description": "Notices supprimées de Koha après leur chargement.",
            "ids": [str(r["id"]) for r in dataset["records"] if str(r["id"]) in deleted],
            "deleted_only": True,
        }
    )
    return out


def set_keys_of(record: dict[str, Any], sets: list[dict[str, Any]]) -> list[str]:
    return [s["spec"] for s in sets if str(record["id"]) in s["ids"]]


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def collection(dataset: dict[str, Any], flavour: str) -> str:
    """The MARCXML collection ``bulkmarcimport.pl`` loads, one record per line."""
    by_case = cases(dataset)
    suppressed, deleted = set(by_case["suppressed"]), set(by_case["deleted"])
    sets = oai_sets(dataset)
    lines = [
        marc_record(
            record,
            flavour,
            record_index=index,
            suppressed=str(record["id"]) in suppressed,
            deleted=str(record["id"]) in deleted,
            set_keys=set_keys_of(record, sets),
        )
        for index, record in enumerate(dataset["records"], start=1)
    ]
    body = "\n".join(lines)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<collection xmlns="{MARC_NS}">\n{body}\n</collection>\n'


def _sql_str(value: str) -> str:
    """A MariaDB string literal (``sql_mode`` without NO_BACKSLASH_ESCAPES)."""
    return "'" + value.replace("\\", "\\\\").replace("'", "''") + "'"


def preferences(flavour: str) -> dict[str, str]:
    """The system preferences the harness sets (plans L5-b and L5-c)."""
    return {
        "OAI-PMH": "1",
        # Koha's default, written so that the harness knows the identifiers
        # (archiveID, a colon, the biblionumber).
        "OAI-PMH:archiveID": "KOHA-OAI-TEST",
        "OAI-PMH:DeletedRecord": "persistent",
        "OAI-PMH:ConfFile": f"{CONTAINER_DIR}/koha-oai.yaml",
        "OpacSuppression": "1",
        "OpacHiddenItems": OPAC_HIDDEN_ITEMS_RULE,
        "OpacHiddenItemsHidesRecord": "1",
        # Identify's adminEmail: KTD's root@localhost is not an address the
        # OAI-PMH schema accepts (lot L5-c validates every answer).
        "KohaAdminEmailAddress": "koha@qualification.silene.invalid",
    }


def setup_sql(dataset: dict[str, Any], flavour: str) -> str:
    """SQL run once, before the import, on the harness's own Koha instance."""
    hidden_tag, hidden_code = LAYOUT[flavour]["opac_hidden"]
    patron_note = f"Note de circulation {koha_canary(dataset, PATRON_CANARY_LABEL)}"
    prefs = ",\n  ".join(f"({_sql_str(k)}, {_sql_str(v)})" for k, v in preferences(flavour).items())
    lines = [
        f"-- {dataset['dataset']}, Koha projection ({flavour}): written by",
        "-- scripts/qualification/koha/project.py for the harness's own instance.",
        "SET NAMES utf8mb4;",
        "",
        "-- System preferences (plan L5-b).",
        "INSERT INTO systempreferences (variable, value) VALUES",
        f"  {prefs}",
        "ON DUPLICATE KEY UPDATE value = VALUES(value);",
        "",
        "-- 942$n is biblio.opac_suppressed (bug 38330); a fresh UNIMARC install",
        "-- has no 942$n row in its default framework, so it is added there.",
        "INSERT INTO marc_subfield_structure",
        "  (frameworkcode, tagfield, tagsubfield, liblibrarian, libopac, kohafield, tab, hidden)",
        "SELECT '', '942', 'n', 'Suppress in OPAC', 'Suppress in OPAC', 'biblio.opac_suppressed', 9, 0",
        "FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM marc_subfield_structure",
        "  WHERE frameworkcode = '' AND tagfield = '942' AND tagsubfield = 'n');",
        "UPDATE marc_subfield_structure SET kohafield = 'biblio.opac_suppressed'",
        "WHERE frameworkcode = '' AND tagfield = '942' AND tagsubfield = 'n';",
        "",
        f"-- The OPAC-hidden subfield ({hidden_tag}${hidden_code}): 1 = hidden at the OPAC.",
        # Constants of the projection, quoted by _sql_str (as below).
        f"UPDATE marc_subfield_structure SET hidden = 1 WHERE frameworkcode = ''"  # noqa: S608
        f" AND tagfield = {_sql_str(hidden_tag)} AND tagsubfield = {_sql_str(hidden_code)};",
        "",
        "-- A library, two item types (one hidden by OpacHiddenItems), a patron.",
        "INSERT INTO branches (branchcode, branchname)",
        f"VALUES ({_sql_str(BRANCH)}, 'Bibliothèque synthétique Silene')",
        "ON DUPLICATE KEY UPDATE branchname = VALUES(branchname);",
        "INSERT INTO itemtypes (itemtype, description) VALUES",
        f"  ({_sql_str(ITYPE_VISIBLE)}, 'Document (jeu synthétique)'),",
        f"  ({_sql_str(ITYPE_HIDDEN)}, 'Réserve (jeu synthétique)')",
        "ON DUPLICATE KEY UPDATE description = VALUES(description);",
        "INSERT INTO categories (categorycode, description, category_type, enrolmentperiod)",
        f"VALUES ({_sql_str(PATRON_CATEGORY)}, 'Lecteur (jeu synthétique)', 'A', 99)",
        "ON DUPLICATE KEY UPDATE description = VALUES(description);",
        "INSERT INTO borrowers (cardnumber, surname, firstname, categorycode, branchcode, borrowernotes)",
        f"VALUES ({_sql_str(PATRON_CARDNUMBER)}, 'Lecteur', 'Synthétique',"
        f" {_sql_str(PATRON_CATEGORY)}, {_sql_str(BRANCH)}, {_sql_str(patron_note)})",
        "ON DUPLICATE KEY UPDATE borrowernotes = VALUES(borrowernotes);",
        "",
        f"-- OAI sets, by {SET_KEY[0]}${SET_KEY[1]}; built by build_oai_sets.pl after the deletions.",
    ]
    for oai_set in oai_sets(dataset):
        spec = _sql_str(oai_set["spec"])
        lines += [
            "INSERT INTO oai_sets (spec, name)",
            f"VALUES ({spec}, {_sql_str(oai_set['name'])})",
            "ON DUPLICATE KEY UPDATE name = VALUES(name);",
            "DELETE m FROM oai_sets_mappings m JOIN oai_sets s ON s.id = m.set_id"
            f" WHERE s.spec = {spec};",
            "INSERT INTO oai_sets_mappings"
            " (set_id, rule_order, rule_operator, marcfield, marcsubfield, operator, marcvalue)",
            f"SELECT id, 1, NULL, {_sql_str(SET_KEY[0])}, {_sql_str(SET_KEY[1])}, 'equal', {spec}"  # noqa: S608
            f" FROM oai_sets WHERE spec = {spec};",
            "DELETE d FROM oai_sets_descriptions d JOIN oai_sets s ON s.id = d.set_id"
            f" WHERE s.spec = {spec};",
            "INSERT INTO oai_sets_descriptions (set_id, description)",
            f"SELECT id, {_sql_str(oai_set['description'])} FROM oai_sets WHERE spec = {spec};",  # noqa: S608
        ]
    return "\n".join(lines) + "\n"


def oai_conf(flavour: str) -> str:
    """``OAI-PMH:ConfFile``: Koha's own three formats, items in ``marc21`` only.

    The namespaces and schemas are those Koha announces without a
    configuration file (``Koha::OAI::Server::ListMetadataFormats``).
    """
    marc_ns = (
        "http://www.loc.gov/MARC21/slim http://www.loc.gov/standards/marcxml/schema/MARC21slim"
    )
    marc_xsd = "http://www.loc.gov/standards/marcxml/schema/MARC21slim.xsd"
    xsl = f"{KOHA_DIR}/koha-tmpl/intranet-tmpl/prog/en/xslt/{LAYOUT[flavour]['dc_xsl']}"
    return (
        "---\n"
        "# Written by scripts/qualification/koha/project.py (lot L5-b).\n"
        "format:\n"
        "  marc21:\n"
        "    metadataPrefix: marc21\n"
        f"    metadataNamespace: {marc_ns}\n"
        f"    schema: {marc_xsd}\n"
        "    include_items: 1\n"
        "  marcxml:\n"
        "    metadataPrefix: marcxml\n"
        f"    metadataNamespace: {marc_ns}\n"
        f"    schema: {marc_xsd}\n"
        "    include_items: 0\n"
        "  oai_dc:\n"
        "    metadataPrefix: oai_dc\n"
        "    metadataNamespace: http://www.openarchives.org/OAI/2.0/oai_dc/\n"
        "    schema: http://www.openarchives.org/OAI/2.0/oai_dc.xsd\n"
        f"    xsl_file: {xsl}\n"
    )


def _place(table: str, column: str, **extra: Any) -> dict[str, Any]:
    return {"table": table, "column": column, **extra}


def canary_places(dataset: dict[str, Any], flavour: str) -> list[dict[str, Any]]:
    """Every canary the projection writes, and where Koha's database holds it."""
    by_case = cases(dataset)
    suppressed, deleted = set(by_case["suppressed"]), set(by_case["deleted"])
    layout = LAYOUT[flavour]
    hidden_tag, hidden_code = layout["opac_hidden"]
    nonpublic = f"{layout['item_tag']}${layout['item']['nonpublic_note']}"
    labels = {c["token"]: c["label"] for c in dataset["canaries"]}
    out: list[dict[str, Any]] = []
    for record in dataset["records"]:
        rid = str(record["id"])
        if rid in suppressed or rid in deleted:
            table = "deletedbiblio_metadata" if rid in deleted else "biblio_metadata"
            case = "deleted_record" if rid in deleted else "suppressed_record"
            for token in record.get("canaries", []):
                out.append(
                    {"token": token, "label": labels[token], "record": rid, "case": case}
                    | _place(table, "metadata")
                )
            continue
        for value in record.get("private_values") or []:
            for token in record.get("canaries", []):
                if token in str(value["value"]):
                    out.append(
                        {
                            "token": token,
                            "label": labels[token],
                            "record": rid,
                            "case": "opac_hidden_subfield",
                            "marc": f"{hidden_tag}${hidden_code}",
                        }
                        | _place("biblio_metadata", "metadata")
                    )
        for item in items_of(record, deleted=False):
            for token in record.get("canaries", []):
                if item["itype"] == ITYPE_HIDDEN and token in (item["public_note"] or ""):
                    out.append(
                        {
                            "token": token,
                            "label": labels[token],
                            "record": rid,
                            "case": "hidden_item",
                            "itype": ITYPE_HIDDEN,
                        }
                        | _place("items", "itemnotes")
                    )
                if token in (item["nonpublic_note"] or ""):
                    out.append(
                        {
                            "token": token,
                            "label": labels[token],
                            "record": rid,
                            "case": "item_nonpublic_note",
                            "marc": nonpublic,
                        }
                        | _place("items", "itemnotes_nonpublic")
                    )
    out.append(
        {
            "token": koha_canary(dataset, PATRON_CANARY_LABEL),
            "label": PATRON_CANARY_LABEL,
            "record": None,
            "case": "patron_note",
            "cardnumber": PATRON_CARDNUMBER,
        }
        | _place("borrowers", "borrowernotes")
    )
    return out


def manifest(dataset: dict[str, Any], flavour: str) -> dict[str, Any]:
    by_case = cases(dataset)
    places = canary_places(dataset, flavour)
    placed = {p["token"] for p in places}
    labels = {c["token"]: c["label"] for c in dataset["canaries"]}
    layout = LAYOUT[flavour]
    items = [
        item
        for record in dataset["records"]
        for item in items_of(record, str(record["id"]) in set(by_case["deleted"]))
    ]
    hidden_tag, hidden_code = layout["opac_hidden"]
    return {
        "dataset": dataset["dataset"],
        "fingerprint_sha256": dataset["fingerprint_sha256"],
        "flavour": flavour,
        "marcflavour": layout["marcflavour"],
        "koha_version": KOHA_VERSION,
        "identifier": f"{IDENTIFIER[0]}${IDENTIFIER[1]}",
        "set_key": f"{SET_KEY[0]}${SET_KEY[1]}",
        "opac_hidden_subfield": f"{hidden_tag}${hidden_code}",
        "item_field": layout["item_tag"],
        "item_nonpublic_note": f"{layout['item_tag']}${layout['item']['nonpublic_note']}",
        "opac_hidden_items_rule": OPAC_HIDDEN_ITEMS_RULE,
        "preferences": preferences(flavour),
        "branch": BRANCH,
        "item_types": {"visible": ITYPE_VISIBLE, "hidden": ITYPE_HIDDEN},
        "patron_cardnumber": PATRON_CARDNUMBER,
        "records": by_case,
        "items": {
            "visible": sum(1 for i in items if i["itype"] == ITYPE_VISIBLE),
            "hidden": sum(1 for i in items if i["itype"] == ITYPE_HIDDEN),
        },
        "sets": oai_sets(dataset),
        "canaries": places,
        "not_projected": [
            {
                "token": c["token"],
                "label": c["label"],
                "reason": "private collection: Koha's OAI sets have no visibility",
            }
            for c in dataset["canaries"]
            if c["token"] not in placed and c["label"].startswith("collection:")
        ],
        "unplaced": sorted(
            t for t in labels if t not in placed and not labels[t].startswith("collection:")
        ),
    }


def write(dataset: dict[str, Any], flavour: str, out: Path) -> dict[str, Any]:
    if flavour not in FLAVOURS:
        raise SystemExit(f"unknown flavour {flavour!r}: {', '.join(FLAVOURS)}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "records.xml").write_text(collection(dataset, flavour), encoding="utf-8")
    (out / "setup.sql").write_text(setup_sql(dataset, flavour), encoding="utf-8")
    (out / "koha-oai.yaml").write_text(oai_conf(flavour), encoding="utf-8")
    info = manifest(dataset, flavour)
    (out / "deleted.txt").write_text(
        "".join(f"{i}\n" for i in info["records"]["deleted"]), encoding="utf-8"
    )
    (out / "projection.json").write_text(
        json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return info


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--flavour", choices=FLAVOURS, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    info = write(dataset, args.flavour, args.out)
    if info["unplaced"]:
        print(f"canaries with no Koha place: {info['unplaced']}", file=sys.stderr)
        return 1
    counts = {case: len(ids) for case, ids in info["records"].items()}
    print(
        f"Koha projection of {info['dataset']} ({args.flavour}): {counts}, "
        f"items {info['items']}, {len(info['canaries'])} canaries placed",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
