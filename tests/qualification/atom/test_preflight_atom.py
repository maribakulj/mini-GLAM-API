"""Lot L5-f: preflight of the AtoM 2.10.2 harness (decisions D-5, I-43).

Runs against the instance ``scripts/qualification/atom/atom.sh install``
started with AtoM's development compose file at its tag and populated
with the AtoM projection of ``silene-synthetic-v1`` (``project.py``). It
qualifies nothing (the AtoM profile is lot L5-g; the report says
``qualified: false``): it proves the instance holds what the later suites
rely on, before anything is read from it.

* every canary of the projection is in AtoM's database, where the
  projection put it: the drafts' and the non-communicable descriptions'
  titles, scopes and subjects, the private fonds' title and scope, the
  archival history (the non-approved field) and the archivist's notes
  (the private values);
* the settings written in SQL are there, arOaiPlugin is enabled, the
  anonymous group is denied reading exactly the non-communicable
  descriptions;
* the descriptions have the publication status and the parent the
  projection gave them: three levels (fonds, series, item);
* OAI-PMH answers ``Identify`` at ``/;oai`` with ``deletedRecord`` ``no``.

The search for a public proof of AtoM's version (I-43) is a deliverable of
the harness: its conclusion is in ``scripts/qualification/README.md``, and
the facts it rests on are recorded here (the version qubitConfiguration
declares in the container, the EAD export's ``creation``).

Environment (``instance.env`` of the instance):

* ``SILENE_QUAL_ATOM_OAI_URL``: ``/;oai``; skipped without it;
* ``SILENE_QUAL_ATOM_SITE_URL``, ``SILENE_QUAL_ATOM_VERSION``;
* ``SILENE_QUAL_ATOM_CONTAINER``, ``SILENE_QUAL_ATOM_DB_CONTAINER``: where
  AtoM and MySQL run (``docker exec``);
* ``SILENE_QUAL_ATOM_PROJECTION``, ``SILENE_QUAL_ATOM_IDS``:
  ``projection.json`` and ``atom-ids.json``;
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

from app.connectors.detection import Response, detect_atom_ead_version, locate_atom_description
from app.env import env_str

OAI_URL = env_str("QUAL_ATOM_OAI_URL")
SITE_URL = env_str("QUAL_ATOM_SITE_URL")
OAI_NS = "{http://www.openarchives.org/OAI/2.0/}"

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(not OAI_URL, reason="needs an AtoM instance (SILENE_QUAL_ATOM_OAI_URL)"),
]
# A harness check: it must pass, and qualifies nothing (conftest.py).
QUALIFIES = False

TOKEN = re.compile(r"^SILENECANARY[0-9a-f]{12}$")
SOURCE = "silene-synthetic-v1"
# QubitAclGroup::ANONYMOUS_ID
ANONYMOUS = 98

# Where a canary may be, and how its description is found: SQL is built
# from these, never from text.
PLACES = {
    ("information_object_i18n", "title"): (
        "SELECT k.source_id FROM information_object_i18n x "
        "JOIN keymap k ON k.target_id = x.id WHERE x.title LIKE {like}"
    ),
    ("information_object_i18n", "scope_and_content"): (
        "SELECT k.source_id FROM information_object_i18n x "
        "JOIN keymap k ON k.target_id = x.id WHERE x.scope_and_content LIKE {like}"
    ),
    ("information_object_i18n", "archival_history"): (
        "SELECT k.source_id FROM information_object_i18n x "
        "JOIN keymap k ON k.target_id = x.id WHERE x.archival_history LIKE {like}"
    ),
    ("term_i18n", "name"): (
        "SELECT k.source_id FROM term_i18n t "
        "JOIN object_term_relation r ON r.term_id = t.id "
        "JOIN keymap k ON k.target_id = r.object_id WHERE t.name LIKE {like}"
    ),
    ("note_i18n", "content"): (
        "SELECT k.source_id FROM note_i18n ni JOIN note n ON n.id = ni.id "
        "JOIN keymap k ON k.target_id = n.object_id WHERE ni.content LIKE {like}"
    ),
}


@pytest.fixture(autouse=True)
def _harness_only(qual_facts: dict[str, Any]) -> None:
    qual_facts.setdefault(
        "harness", "preflight (lot L5-f): instance and canaries, no profile level"
    )


@cache
def projection() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        Path(env_str("QUAL_ATOM_PROJECTION")).read_text(encoding="utf-8")
    )
    return data


@cache
def atom_ids() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(Path(env_str("QUAL_ATOM_IDS")).read_text(encoding="utf-8"))
    return data


def sql(query: str) -> list[list[str]]:
    """Rows of ``query``, run by ``mysql`` in the MySQL container."""
    done = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            env_str("QUAL_ATOM_DB_CONTAINER"),
            "sh",
            "-c",
            'exec mysql --user="$MYSQL_USER" --password="$MYSQL_PASSWORD" '
            '--default-character-set=utf8mb4 --batch --raw --skip-column-names "$MYSQL_DATABASE"',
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


def _object_ids(legacy_ids: list[str]) -> list[int]:
    descriptions = atom_ids()["descriptions"]
    return sorted(int(descriptions[i]["object_id"]) for i in legacy_ids)


def test_every_canary_is_where_the_projection_put_it(qual_facts: dict[str, Any]) -> None:
    places = projection()["canaries"]
    assert places and not projection()["unplaced"]
    by_case: dict[str, int] = {}
    for place in places:
        token = place["token"]
        assert TOKEN.match(token), token
        query = PLACES[(place["table"], place["column"])]
        rows = sql(
            query.format(like=_literal(f"%{token}%"))
            + f" AND k.source_name = {_literal(SOURCE)} AND k.target_name = 'information_object';"
        )
        holders = {r[0] for r in rows}
        assert place["record"] in holders, (place, holders)
        by_case[place["case"]] = by_case.get(place["case"], 0) + 1
    qual_facts["canaries_in_atom"] = dict(sorted(by_case.items()))
    qual_facts["canaries_not_projected"] = [c["label"] for c in projection()["not_projected"]]


def test_the_settings_and_the_plugin_are_set() -> None:
    expected = projection()["settings"]
    names = ",".join(_literal(name) for name in expected)
    rows = sql(
        "SELECT s.name, si.value FROM setting s JOIN setting_i18n si ON si.id = s.id "
        f"WHERE s.name IN ({names});"
    )
    found: dict[str, set[str]] = {}
    for name, value in rows:
        found.setdefault(name, set()).add(value)
    assert found == {name: {value} for name, value in expected.items()}
    [[plugins]] = sql(
        "SELECT si.value FROM setting s JOIN setting_i18n si ON si.id = s.id "
        "WHERE s.name = 'plugins';"
    )
    assert '"arOaiPlugin"' in plugins


def test_only_the_non_communicable_descriptions_are_denied_to_the_anonymous_group(
    qual_facts: dict[str, Any],
) -> None:
    rows = sql(
        "SELECT object_id FROM acl_permission "
        f"WHERE group_id = {ANONYMOUS} AND action = 'read' AND grant_deny = 0;"
    )
    denied = sorted(int(r[0]) for r in rows)
    assert denied == _object_ids(projection()["records"]["non_communicable"])
    qual_facts["denied_to_the_anonymous_group"] = len(denied)


def test_the_publication_statuses_and_the_hierarchy_are_the_projection(
    qual_facts: dict[str, Any],
) -> None:
    descriptions = atom_ids()["descriptions"]
    cases = projection()["records"]
    for did in cases["public"] + cases["non_communicable"]:
        assert descriptions[did]["published"], did
    for did in cases["draft"] + cases["in_private_fonds"]:
        assert not descriptions[did]["published"], did
    parents = projection()["parents"]
    # Three levels: fonds, series, item.
    series = projection()["series"]
    [series_id] = list(series)
    assert parents[series_id] == series[series_id]["parent"]
    items_in_series = [d for d, p in parents.items() if p == series_id]
    assert items_in_series
    levels = sql(
        "SELECT COUNT(DISTINCT i.level_of_description_id) FROM information_object i "
        f"JOIN keymap k ON k.target_id = i.id WHERE k.source_name = {_literal(SOURCE)};"
    )
    assert levels == [["3"]]
    qual_facts["hierarchy"] = {
        "fonds": len(projection()["fonds"]),
        "series": len(series),
        "items_in_the_series": len(items_in_series),
    }


def test_oai_pmh_answers_and_the_version_is_public(qual_facts: dict[str, Any]) -> None:
    with httpx.Client(timeout=60.0, follow_redirects=False) as client:
        resp = client.get(OAI_URL, params={"verb": "Identify"})
        assert resp.status_code == 200
        identify = ET.fromstring(resp.content).find(f"{OAI_NS}Identify")
        assert identify is not None
        assert identify.findtext(f"{OAI_NS}protocolVersion") == "2.0"
        assert identify.findtext(f"{OAI_NS}deletedRecord") == "no"
        page = client.get(OAI_URL, params={"verb": "ListRecords", "metadataPrefix": "oai_dc"})
        located = locate_atom_description(Response(page.status_code, {}, page.content))
        assert located is not None
        ead = client.get(SITE_URL + located)
    finding = detect_atom_ead_version(Response(ead.status_code, {}, ead.content))
    declared = subprocess.run(
        [
            "docker",
            "exec",
            env_str("QUAL_ATOM_CONTAINER"),
            "grep",
            "-o",
            "const VERSION = '[0-9.]*'",
            "/atom/src/apps/qubit/config/qubitConfiguration.class.php",
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    qual_facts["version_proof_search"] = {
        "identify_names_a_version": False,
        "qubit_configuration": declared.stdout.strip(),
        "ead_export": located,
        "ead_status": ead.status_code,
        "ead_creation_version": finding.version if finding else None,
    }
    assert finding is not None and finding.version == env_str("QUAL_ATOM_VERSION")
    assert f"'{env_str('QUAL_ATOM_VERSION')}'" in declared.stdout
    # Identify names no version: the EAD export is the only public proof.
    assert env_str("QUAL_ATOM_VERSION") not in resp.text
