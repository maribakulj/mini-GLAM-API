"""Lot L5-h: preflight of the CollectiveAccess 2.0.12 harness (decisions D-5, I-43, I-45).

Runs against the instance ``scripts/qualification/collectiveaccess/ca.sh
install`` started from the tag archive of Providence 2.0.12 and populated
with the CollectiveAccess projection of ``silene-synthetic-v1``
(``project.py``). It qualifies nothing (the report says ``qualified:
false``): it proves the instance holds what the later suites rely on,
before Silene reads anything, and records what the harness measured.

* every canary of the projection is in CollectiveAccess's database, where
  the projection put it: private objects' labels, descriptions and notes,
  restricted representations' labels, the private collection's label and
  description, the provenance (the non-approved field) and the internal
  notes (the private values);
* the objects, collections and representations have the access codes the
  projection gave them, and the relations to private objects exist;
* the write points of the dedicated account (I-45), probed by the harness
  (never Silene, ``probe.py``): GraphQL ``Edit`` **accepts** its writes in
  2.0.12, whatever its role holds; ``Config`` refuses it (the
  administrator, asked the same, is not refused); the GraphQL import
  service declares no mutation. A read-only role is therefore not proven:
  a fact of CollectiveAccess 2.0.12, recorded and kept as a sentinel (the
  day ``Edit`` refuses the role, this test fails and I-45 is revisited);
* the version the dedicated account can read (I-43): none through
  GraphQL; the conclusion is in ``scripts/qualification/README.md``.

Environment (``instance.env`` of the instance):

* ``SILENE_QUAL_CA_URL``: the installation; skipped without it;
* ``SILENE_QUAL_CA_DB_CONTAINER``: where MySQL runs (``docker exec``);
* ``SILENE_QUAL_CA_PROJECTION``, ``SILENE_QUAL_CA_IDS``,
  ``SILENE_QUAL_CA_WRITE_POINTS``, ``SILENE_QUAL_CA_VERSION_SEARCH``;
* ``SILENE_QUAL_REPORT``: where to write the JSON report (``conftest.py``).
"""

from __future__ import annotations

import json
import re
import subprocess
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.env import env_str

CA_URL = env_str("QUAL_CA_URL")
VERSION = env_str("QUAL_CA_VERSION")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(not CA_URL, reason="needs a CollectiveAccess instance (SILENE_QUAL_CA_URL)"),
]
# A harness check: it must pass, and qualifies nothing (conftest.py).
QUALIFIES = False

TOKEN = re.compile(r"^SILENECANARY[0-9a-f]{12}$")
# Datamodel table numbers of CollectiveAccess 2.0.12.
OBJECTS, COLLECTIONS = 57, 13

_ATTRIBUTE = (
    "SELECT {idno} FROM ca_attribute_values v "
    "JOIN ca_attributes a ON a.attribute_id = v.attribute_id "
    "JOIN ca_metadata_elements e ON e.element_id = v.element_id "
    "JOIN {table} t ON t.{pk} = a.row_id AND a.table_num = {num} "
    "WHERE e.element_code = '{element}' AND v.value_longtext1 LIKE {{like}}"
)
# Where a canary may be, and how its record is found: SQL is built from
# these, never from text.
PLACES = {
    "object_label": (
        "SELECT o.idno FROM ca_object_labels l JOIN ca_objects o ON o.object_id = l.object_id "
        "WHERE l.name LIKE {like}"
    ),
    "object_description": _ATTRIBUTE.format(
        idno="t.idno", table="ca_objects", pk="object_id", num=OBJECTS, element="description"
    ),
    "object_internal_notes": _ATTRIBUTE.format(
        idno="t.idno", table="ca_objects", pk="object_id", num=OBJECTS, element="internal_notes"
    ),
    "object_provenance": _ATTRIBUTE.format(
        idno="t.idno", table="ca_objects", pk="object_id", num=OBJECTS, element="provenance"
    ),
    "object_notes": _ATTRIBUTE.format(
        idno="t.idno", table="ca_objects", pk="object_id", num=OBJECTS, element="notes"
    ),
    "representation_label": (
        "SELECT o.idno FROM ca_object_representation_labels l "
        "JOIN ca_objects_x_object_representations x ON x.representation_id = l.representation_id "
        "JOIN ca_objects o ON o.object_id = x.object_id WHERE l.name LIKE {like}"
    ),
    "collection_label": (
        "SELECT c.idno FROM ca_collection_labels l "
        "JOIN ca_collections c ON c.collection_id = l.collection_id WHERE l.name LIKE {like}"
    ),
    "collection_description": _ATTRIBUTE.format(
        idno="t.idno",
        table="ca_collections",
        pk="collection_id",
        num=COLLECTIONS,
        element="description",
    ),
}


@pytest.fixture(autouse=True)
def _harness_only(qual_facts: dict[str, Any]) -> None:
    qual_facts.setdefault(
        "harness", "preflight (lot L5-h): instance, canaries, write points, version search"
    )


def _json(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(Path(env_str(name)).read_text(encoding="utf-8"))
    return data


@cache
def projection() -> dict[str, Any]:
    return _json("QUAL_CA_PROJECTION")


@cache
def ca_ids() -> dict[str, Any]:
    return _json("QUAL_CA_IDS")


def sql(query: str) -> list[list[str]]:
    """Rows of ``query``, run by ``mysql`` in the MySQL container."""
    done = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            env_str("QUAL_CA_DB_CONTAINER"),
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


def test_every_canary_is_where_the_projection_put_it(qual_facts: dict[str, Any]) -> None:
    places = projection()["canaries"]
    assert places
    by_case: dict[str, int] = {}
    for place in places:
        token = place["token"]
        assert TOKEN.match(token), token
        rows = sql(PLACES[place["place"]].format(like=_literal(f"%{token}%")) + ";")
        holders = {r[0] for r in rows}
        assert place["record"] in holders, (place, holders)
        by_case[place["case"]] = by_case.get(place["case"], 0) + 1
    # Every canary of the dataset has a place in CollectiveAccess.
    dataset = json.loads(Path(env_str("QUAL_DATASET")).read_text(encoding="utf-8"))
    assert {c["token"] for c in dataset["canaries"]} == {p["token"] for p in places}
    qual_facts["canaries_in_collectiveaccess"] = dict(sorted(by_case.items()))
    qual_facts["not_projected"] = sorted(projection()["not_projected"])


def test_access_codes_relations_and_representations_are_the_projection(
    qual_facts: dict[str, Any],
) -> None:
    objects = {o["idno"]: o for o in projection()["objects"]}
    rows = sql("SELECT idno, access FROM ca_objects WHERE deleted = 0;")
    found = {idno: int(access) for idno, access in rows if idno in objects}
    assert found == {idno: o["access"] for idno, o in objects.items()}
    codes: dict[int, int] = {}
    for code in found.values():
        codes[code] = codes.get(code, 0) + 1
    assert set(codes) == {0, 1, 2}, codes
    collections = {c["idno"]: c["access"] for c in projection()["collections"]}
    rows = sql("SELECT idno, access FROM ca_collections WHERE deleted = 0;")
    assert {i: int(a) for i, a in rows} == collections
    assert 0 in collections.values()
    # Relations: a public object related to a private one.
    rows = sql(
        "SELECT l.idno, r.idno, r.access FROM ca_objects_x_objects x "
        "JOIN ca_objects l ON l.object_id = x.object_left_id "
        "JOIN ca_objects r ON r.object_id = x.object_right_id;"
    )
    pairs = {(a, b) for a, b, _code in rows} | {(b, a) for a, b, _code in rows}
    wanted = {(o["idno"], r) for o in objects.values() for r in o["related"]}
    assert wanted <= pairs
    to_private = sorted(
        (a, b) for a, b in wanted if objects[a]["access"] == 1 and objects[b]["access"] != 1
    )
    assert to_private
    # Representations: restricted ones (access 0) on public objects.
    rows = sql("SELECT access, COUNT(*) FROM ca_object_representations GROUP BY access;")
    reps = {int(a): int(n) for a, n in rows}
    assert reps.get(0) and reps.get(1), reps
    assert sum(reps.values()) == len(ca_ids()["representations"])
    qual_facts["objects_by_access"] = {str(k): v for k, v in sorted(codes.items())}
    qual_facts["representations_by_access"] = {str(k): v for k, v in sorted(reps.items())}
    qual_facts["relations_to_private_objects"] = len(to_private)
    qual_facts["dates_refused_by_collectiveaccess"] = ca_ids()["dates_refused"]


def test_the_dedicated_account_is_not_read_only_in_2_0_12(qual_facts: dict[str, Any]) -> None:
    """The write points I-45 names, as the harness found them.

    A fact of CollectiveAccess 2.0.12, not a test relaxed: GraphQL ``Edit``
    checks nothing beyond ``can_use_graphql_services`` (which a reader of
    GraphQL needs), so no role both reads through GraphQL and is refused
    its writes. This test is the sentinel: it fails the day ``Edit``
    refuses the role, and the read-only role can then be proven.
    """
    found = _json("QUAL_CA_WRITE_POINTS")
    points = found["points"]
    reader = ca_ids()["reader"]
    assert reader["roles"] == ["silene_reader"]
    assert sorted(reader["actions"]) == sorted(
        [
            "can_use_graphql_services",
            "can_search_ca_objects",
            "can_search_ca_collections",
            "can_search_ca_object_representations",
        ]
    )
    assert points["Edit"]["add"]["outcome"] == "accepted", points["Edit"]
    assert points["Edit"]["edit"]["outcome"] == "accepted", points["Edit"]
    assert points["Config"]["outcome"] == "refused", points["Config"]
    assert points["Config"]["control"]["outcome"] == "accepted", points["Config"]
    assert points["MetadataImport"]["mutations"] == []
    assert points["MetadataImport"]["control"]["mutations"] == []
    assert found["read_only_role_proven"] is False
    # The probe object is gone for good.
    assert sql("SELECT COUNT(*) FROM ca_objects WHERE idno = 'silene-write-probe';") == [["0"]]
    qual_facts["write_points"] = {name: point["outcome"] for name, point in points.items()}
    qual_facts["read_only_role_proven"] = False
    qual_facts["consequence"] = (
        "profile C (decision I-45): the read-only role cannot be proven on 2.0.12; "
        "revising I-45 is the maintainer's decision"
    )


def test_no_version_is_readable_through_graphql_by_the_dedicated_account(
    qual_facts: dict[str, Any],
) -> None:
    found = _json("QUAL_CA_VERSION_SEARCH")
    assert found["expected"] == VERSION
    places = found["places"]
    assert found["exact_version_through_graphql"] is False
    assert places["graphql_status_info"]["versions"] == []
    assert places["oai_identify"]["toolkit_version"] == "2.0"
    assert places["health_check"]["versions"] == []
    assert places["readme"]["versions"] == [VERSION]
    # The source itself declares the version (app/version.php).
    declared = Path(env_str("QUAL_CA_SRC"), "app", "version.php").read_text("utf-8")
    assert f"define('__CollectiveAccess_Version__', '{VERSION}');" in declared
    qual_facts["version_search"] = {
        name: {"who": place["who"], "versions": place["versions"]} for name, place in places.items()
    }
    qual_facts["version_conclusion"] = found["conclusion"]


def test_the_oai_provider_and_the_graphql_services_answer() -> None:
    with httpx.Client(timeout=60.0, follow_redirects=False) as client:
        identify = client.get(f"{CA_URL}/service.php/OAI/dc", params={"verb": "Identify"})
        assert identify.status_code == 200
        assert "<deletedRecord>transient</deletedRecord>" in identify.text
        anonymous = client.post(
            f"{CA_URL}/service.php/Search",
            json={"query": '{ search(table: "ca_objects", search: "*") { count } }'},
        )
    # GraphQL refuses an anonymous search, without naming the product.
    body = anonymous.json()
    assert body.get("ok") is False and (body.get("data") or {}).get("search") is None, body
    assert "collectiveaccess" not in anonymous.text.lower()
