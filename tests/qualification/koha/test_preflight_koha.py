"""Lot L5-b: preflight of the Koha 25.11.11 harness (decisions D-5, I-46).

Runs against the instance ``scripts/qualification/koha/install.sh``
started with koha-testing-docker and populated with the Koha projection
of ``silene-synthetic-v1`` (``project.py``), one instance per MARC flavour.
It qualifies nothing (the Koha profile is lot L5-d; the report says
``qualified: false``): it proves the instance holds what the later suites
rely on, before anything is read from it.

* every canary of the projection is in Koha's database, where the
  projection put it: suppressed records (942$n, ``biblio.opac_suppressed``),
  deleted records (``deletedbiblio_metadata`` only), the hidden item's
  public note, the item's non-public note, the OPAC-hidden subfield and
  the patron's circulation note;
* the preferences set in SQL are there, the framework hides the
  OPAC-hidden subfield and maps 942$n;
* the items, by item type, and the OAI sets, the deleted-only one
  included, hold exactly the projection's records;
* OAI-PMH answers ``Identify``, the OPAC carries the asset suffix of the
  installed version, Zebra's public server answers an SRU ``explain``.

Koha's answers to a suppressed and a deleted record are recorded as
facts, not checked: that is the profile's suite (L5-c, L5-d).

Environment (``instance.env`` of the instance):

* ``SILENE_QUAL_KOHA_OAI_URL``: ``/cgi-bin/koha/oai.pl``; skipped without it;
* ``SILENE_QUAL_KOHA_OPAC_URL``, ``SILENE_QUAL_KOHA_SRU_URL``;
* ``SILENE_QUAL_KOHA_CONTAINER``, ``SILENE_QUAL_KOHA_INSTANCE``: where
  ``koha-mysql`` runs (``docker exec``);
* ``SILENE_QUAL_KOHA_PROJECTION``, ``SILENE_QUAL_KOHA_IDS``:
  ``projection.json`` and ``koha-ids.json``;
* ``SILENE_QUAL_KOHA_VERSION``, ``SILENE_QUAL_KOHA_ASSET_SUFFIX``,
  ``SILENE_QUAL_KOHA_FLAVOUR``;
* ``SILENE_QUAL_REPORT``: where to write the JSON report (``conftest.py``).
"""

from __future__ import annotations

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.env import env_str

OAI_URL = env_str("QUAL_KOHA_OAI_URL")
OAI_NS = "{http://www.openarchives.org/OAI/2.0/}"

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(not OAI_URL, reason="needs a Koha instance (SILENE_QUAL_KOHA_OAI_URL)"),
]
# A harness check: it must pass, and qualifies nothing (conftest.py).
QUALIFIES = False

# What a canary place may name: SQL is built from these, never from text.
PLACES = {
    ("biblio_metadata", "metadata"),
    ("deletedbiblio_metadata", "metadata"),
    ("items", "itemnotes"),
    ("items", "itemnotes_nonpublic"),
    ("borrowers", "borrowernotes"),
}
TOKEN = re.compile(r"^SILENECANARY[0-9a-f]{12}$")
# marc_subfield_structure.hidden values hidden at the OPAC
# (Koha::Filter::MARC::ViewPolicy).
OPAC_HIDDEN = {-8, 1, 2, 3, 4, 5, 6, 7, 8}


@pytest.fixture(autouse=True)
def _harness_only(qual_facts: dict[str, Any]) -> None:
    qual_facts.setdefault(
        "harness", "preflight (lot L5-b): instance and canaries, no profile level"
    )


@cache
def projection() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        Path(env_str("QUAL_KOHA_PROJECTION")).read_text(encoding="utf-8")
    )
    return data


@cache
def koha_ids() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(Path(env_str("QUAL_KOHA_IDS")).read_text(encoding="utf-8"))
    return data


def sql(query: str) -> list[list[str]]:
    """Rows of ``query``, run by ``koha-mysql`` in the Koha container."""
    done = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            env_str("QUAL_KOHA_CONTAINER"),
            "koha-mysql",
            env_str("QUAL_KOHA_INSTANCE") or "kohadev",
            "--batch",
            "--raw",
            "--skip-column-names",
        ],
        input=query,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return [line.split("\t") for line in done.stdout.splitlines()]


def _literal(value: str) -> str:
    assert re.fullmatch(r"[A-Za-z0-9:/%._ -]+", value), value
    return "'" + value + "'"


def _numbers(ids: list[str]) -> str:
    live, deleted = koha_ids()["live"], koha_ids()["deleted"]
    return ",".join(str(int((live | deleted)[i])) for i in ids)


def test_the_preferences_are_set() -> None:
    expected = projection()["preferences"]
    names = ",".join(_literal(name) for name in expected)
    rows = sql(f"SELECT variable, value FROM systempreferences WHERE variable IN ({names});")
    assert {r[0]: r[1] for r in rows} == expected


def test_the_framework_hides_the_subfield_and_maps_942n() -> None:
    tag, code = projection()["opac_hidden_subfield"].split("$")
    rows = sql(
        "SELECT tagfield, tagsubfield, hidden, IFNULL(kohafield, '') FROM marc_subfield_structure"
        " WHERE frameworkcode = '' AND ((tagfield = "
        f"{_literal(tag)} AND tagsubfield = {_literal(code)})"
        " OR (tagfield = '942' AND tagsubfield = 'n'));"
    )
    by_subfield = {f"{r[0]}${r[1]}": r for r in rows}
    assert int(by_subfield[f"{tag}${code}"][2]) in OPAC_HIDDEN
    assert by_subfield["942$n"][3] == "biblio.opac_suppressed"


def test_every_canary_is_in_kohas_database(qual_facts: dict[str, Any]) -> None:
    canaries = projection()["canaries"]
    parts = []
    for c in canaries:
        assert TOKEN.match(c["token"]), c
        assert (c["table"], c["column"]) in PLACES, c
        parts.append(
            f"SELECT {_literal(c['token'])}, {_literal(c['table'])}, COUNT(*) FROM {c['table']}"
            f" WHERE INSTR({c['column']}, {_literal(c['token'])}) > 0"
        )
    rows = sql("\nUNION ALL\n".join(parts) + ";")
    found = {(r[0], r[1]): int(r[2]) for r in rows}
    missing = [c["label"] for c in canaries if found.get((c["token"], c["table"]), 0) < 1]
    assert not missing, f"canaries missing from Koha's database: {missing}"
    qual_facts["canaries_in_database"] = len(canaries)
    qual_facts["canaries_by_case"] = {
        case: sum(1 for c in canaries if c["case"] == case)
        for case in sorted({c["case"] for c in canaries})
    }


def test_deleted_records_are_only_in_deletedbiblio() -> None:
    deleted = [c for c in projection()["canaries"] if c["case"] == "deleted_record"]
    assert deleted
    parts = [
        f"SELECT {_literal(c['token'])}, COUNT(*) FROM biblio_metadata"
        f" WHERE INSTR(metadata, {_literal(c['token'])}) > 0"
        for c in deleted
    ]
    rows = sql("\nUNION ALL\n".join(parts) + ";")
    assert all(int(r[1]) == 0 for r in rows), rows
    numbers = _numbers(projection()["records"]["deleted"])
    assert sql(f"SELECT COUNT(*) FROM biblio WHERE biblionumber IN ({numbers});") == [["0"]]
    assert sql(f"SELECT COUNT(*) FROM deletedbiblio WHERE biblionumber IN ({numbers});") == [
        [str(len(projection()["records"]["deleted"]))]
    ]


def test_suppressed_records_and_only_they_are_suppressed() -> None:
    records = projection()["records"]
    rows = sql(
        "SELECT biblionumber, opac_suppressed FROM biblio WHERE biblionumber IN"
        f" ({_numbers(records['public'] + records['suppressed'])});"
    )
    suppressed = {int(r[0]) for r in rows if r[1] == "1"}
    assert len(rows) == len(records["public"]) + len(records["suppressed"])
    assert suppressed == {int(koha_ids()["live"][i]) for i in records["suppressed"]}


def test_items_by_item_type(qual_facts: dict[str, Any]) -> None:
    p = projection()
    rows = sql(
        "SELECT itype, COUNT(*) FROM items WHERE homebranch = "
        f"{_literal(p['branch'])} GROUP BY itype ORDER BY itype;"
    )
    counts = {r[0]: int(r[1]) for r in rows}
    assert counts == {
        p["item_types"]["visible"]: p["items"]["visible"],
        p["item_types"]["hidden"]: p["items"]["hidden"],
    }
    qual_facts["items"] = counts


def test_oai_sets_hold_the_projected_records() -> None:
    p = projection()
    specs = ",".join(_literal(s["spec"]) for s in p["sets"])
    rows = sql(
        "SELECT s.spec, b.biblionumber FROM oai_sets s"
        " JOIN oai_sets_biblios b ON b.set_id = s.id"
        f" WHERE s.spec IN ({specs});"
    )
    by_number = koha_ids()["by_biblionumber"]
    held: dict[str, set[str]] = {}
    for spec, number in rows:
        held.setdefault(spec, set()).add(by_number.get(number, f"(not in the dataset: {number})"))
    for oai_set in p["sets"]:
        assert held.get(oai_set["spec"], set()) == set(oai_set["ids"]), oai_set["spec"]
        if oai_set["deleted_only"]:
            assert set(oai_set["ids"]) <= set(p["records"]["deleted"])


def test_koha_answers_oai_the_opac_and_sru(qual_facts: dict[str, Any]) -> None:
    version = env_str("QUAL_KOHA_VERSION")
    suffix = env_str("QUAL_KOHA_ASSET_SUFFIX")
    with httpx.Client(timeout=30.0, follow_redirects=False) as client:
        identify = client.get(OAI_URL, params={"verb": "Identify"})
        assert identify.status_code == 200
        assert "<Identify>" in identify.text
        assert "<deletedRecord>persistent</deletedRecord>" in identify.text
        opac = client.get(env_str("QUAL_KOHA_OPAC_URL") + "/cgi-bin/koha/opac-main.pl")
        assert opac.status_code == 200
        assets = sorted(
            set(re.findall(r"[\w./-]+" + re.escape(suffix) + r"\.(?:css|js)", opac.text))
        )
        assert len(assets) >= 2, assets
        explain = client.get(
            env_str("QUAL_KOHA_SRU_URL"), params={"version": "1.1", "operation": "explain"}
        )
        assert explain.status_code == 200
        assert "explainResponse" in explain.text
    qual_facts["koha_version"] = version
    qual_facts["asset_suffix"] = suffix
    qual_facts["opac_assets_with_suffix"] = len(assets)


def _status(client: httpx.Client, prefix: str, dataset_id: str, live: bool) -> str:
    number = (koha_ids()["live"] if live else koha_ids()["deleted"])[dataset_id]
    # Koha's identifiers are OAI-PMH:archiveID, a colon and the biblionumber.
    identifier = f"{projection()['preferences']['OAI-PMH:archiveID']}:{number}"
    answer = client.get(
        OAI_URL, params={"verb": "GetRecord", "metadataPrefix": prefix, "identifier": identifier}
    ).content
    # Parsed, not matched: Koha quotes its attributes with apostrophes.
    root = ET.fromstring(answer)
    error = root.find(f"{OAI_NS}error")
    if error is not None:
        return f"error {error.get('code', '?')}"
    header = root.find(f"{OAI_NS}GetRecord/{OAI_NS}record/{OAI_NS}header")
    if header is None:
        return "no record"
    return "deleted" if header.get("status") == "deleted" else "record"


def test_kohas_answers_to_the_cases_are_recorded(qual_facts: dict[str, Any]) -> None:
    """Facts only (the profile's suites check them): what GetRecord answers."""
    records = projection()["records"]
    observed: dict[str, str] = {}
    with httpx.Client(timeout=30.0, follow_redirects=False) as client:
        observed["public"] = _status(client, "marc21", records["public"][0], live=True)
        observed["suppressed"] = _status(client, "marc21", records["suppressed"][0], live=True)
        observed["deleted"] = _status(client, "marc21", records["deleted"][0], live=False)
    qual_facts["getrecord_status"] = observed
    assert observed["public"] == "record"
