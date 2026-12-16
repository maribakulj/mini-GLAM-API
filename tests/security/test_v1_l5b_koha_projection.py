"""Lot L5-b: the Koha projection of ``silene-synthetic-v1`` and its harness.

Offline: the projection (``scripts/qualification/koha/project.py``) and
the id map (``export_ids.py``) run on the generated dataset; the harness's
pins and the workflow jobs are read as text. The instance itself only
runs in the ``Koha 25.11.11 (marc21)`` and ``(unimarc)`` jobs of
``qualification.yml`` (``tests/qualification/koha``).

* the dataset is not changed (its fingerprint, D-5);
* both flavours give well-formed MARCXML, every record identified by
  035$a, titles in 245 or 200, items in 952 or 995;
* private records are suppressed (942$n) or deleted, and nothing else is;
  private media become hidden items, ``internal_note`` the non-public item
  note, private values the OPAC-hidden subfield; the private collection is
  no set, a set holds only deleted records;
* every canary of the dataset is placed in Koha or listed as not
  projected, and none is in a field the OPAC shows;
* the SQL, the OAI configuration and the harness's pins (images by
  digest, commits) are what the plan asks;
* the id map keeps only the dataset's records and refuses a missing,
  duplicated or misplaced one;
* the fixtures recorded by the jobs (``tests/fixtures/koha-25.11.11/``)
  name only dataset records and carry no CSRF token.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "scripts" / "qualification" / "koha"
MARC = "{http://www.loc.gov/MARC21/slim}"
FLAVOURS = ("marc21", "unimarc")


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


project = _load("silene_qual_koha_project", HARNESS / "project.py")
export_ids = _load("silene_qual_koha_export_ids", HARNESS / "export_ids.py")
record_fixtures = _load("silene_qual_koha_record_fixtures", HARNESS / "record_fixtures.py")
make_dataset = _load(
    "silene_qual_make_dataset", ROOT / "scripts" / "qualification" / "make_dataset.py"
)


@cache
def dataset() -> dict[str, Any]:
    data: dict[str, Any] = make_dataset.build_dataset(make_dataset.DEFAULT_SEED)
    return data


def records_of(flavour: str) -> dict[str, ET.Element]:
    root = ET.fromstring(project.collection(dataset(), flavour).encode("utf-8"))
    out = {}
    for record in root.iter(f"{MARC}record"):
        out[subfields(record, "035", "a")[0]] = record
    return out


def subfields(record: ET.Element, tag: str, code: str) -> list[str]:
    return [
        sf.text or ""
        for field in record.iter(f"{MARC}datafield")
        if field.get("tag") == tag
        for sf in field.iter(f"{MARC}subfield")
        if sf.get("code") == code
    ]


def items(record: ET.Element, flavour: str) -> list[dict[str, str]]:
    layout = project.LAYOUT[flavour]
    codes = {v: k for k, v in layout["item"].items()}
    out = []
    for field in record.iter(f"{MARC}datafield"):
        if field.get("tag") == layout["item_tag"]:
            out.append({codes[sf.get("code") or ""]: sf.text or "" for sf in field})
    return out


@pytest.fixture(params=FLAVOURS)
def flavour(request: pytest.FixtureRequest) -> Iterator[str]:
    yield str(request.param)


def test_the_dataset_is_not_changed(flavour: str, tmp_path: Path) -> None:
    before = json.dumps(dataset(), sort_keys=True)
    project.write(dataset(), flavour, tmp_path)
    assert json.dumps(dataset(), sort_keys=True) == before
    assert make_dataset.fingerprint(dataset()) == dataset()["fingerprint_sha256"]


def test_the_projection_is_deterministic(flavour: str, tmp_path: Path) -> None:
    project.write(dataset(), flavour, tmp_path / "a")
    project.write(dataset(), flavour, tmp_path / "b")
    for name in ("records.xml", "setup.sql", "koha-oai.yaml", "deleted.txt", "projection.json"):
        assert (tmp_path / "a" / name).read_bytes() == (tmp_path / "b" / name).read_bytes()


def test_every_record_is_projected_and_identified(flavour: str) -> None:
    records = records_of(flavour)
    assert sorted(records) == sorted(str(r["id"]) for r in dataset()["records"])
    title_tag = "245" if flavour == "marc21" else "200"
    for source in dataset()["records"]:
        record = records[str(source["id"])]
        expected = [source["title"]] if source["title"] else []
        assert subfields(record, title_tag, "a") == expected
        leader = record.find(f"{MARC}leader")
        assert leader is not None and len(leader.text or "") == 24
    # UNIMARC 001 is Koha's biblionumber: only MARC21 keeps the id there.
    some = records["silene-v1-0030"]
    controls = [c.text for c in some.iter(f"{MARC}controlfield") if c.get("tag") == "001"]
    assert controls == (["silene-v1-0030"] if flavour == "marc21" else [])


def test_unimarc_declares_unicode_in_100() -> None:
    for record in records_of("unimarc").values():
        (value,) = subfields(record, "100", "a")
        assert len(value) == 36 and value[26:28] == "50"


def test_private_records_are_suppressed_or_deleted(flavour: str) -> None:
    cases = project.cases(dataset())
    private = [str(r["id"]) for r in dataset()["records"] if not r["public"]]
    assert cases["suppressed"] + cases["deleted"] == private
    assert len(cases["deleted"]) == project.DELETED_COUNT
    records = records_of(flavour)
    for rid, record in records.items():
        assert subfields(record, "942", "n") == (["1"] if rid in cases["suppressed"] else [])
        if rid in cases["deleted"]:
            assert items(record, flavour) == []  # DelBiblio refuses a record with items


def test_media_become_items_hidden_when_private(flavour: str) -> None:
    records = records_of(flavour)
    hidden = 0
    for source in dataset()["records"]:
        if str(source["id"]) in project.cases(dataset())["deleted"]:
            continue
        got = items(records[str(source["id"])], flavour)
        media = source["media"] or [None]
        assert len(got) == len(media)
        for item, medium in zip(got, media, strict=True):
            assert item["homebranch"] == item["holdingbranch"] == project.BRANCH
            if medium is not None and not medium["public"]:
                hidden += 1
                assert item["itype"] == project.ITYPE_HIDDEN
                assert item["public_note"] == medium["title"]
            else:
                assert item["itype"] == project.ITYPE_VISIBLE
    assert hidden == 8
    barcodes = [i["barcode"] for r in records.values() for i in items(r, flavour)]
    assert len(barcodes) == len(set(barcodes))


def test_internal_note_is_the_non_public_item_note(flavour: str) -> None:
    records = records_of(flavour)
    for source in dataset()["records"]:
        notes = [i.get("nonpublic_note") for i in items(records[str(source["id"])], flavour)]
        notes = [n for n in notes if n]
        assert notes == ([source["internal_note"]] if source["internal_note"] else [])


def test_private_values_go_to_the_opac_hidden_subfield(flavour: str) -> None:
    tag, code = project.LAYOUT[flavour]["opac_hidden"]
    records = records_of(flavour)
    for source in dataset()["records"]:
        expected = [v["value"] for v in source["private_values"]]
        assert subfields(records[str(source["id"])], tag, code) == expected


def test_sets_leave_out_the_private_collection_and_one_holds_only_deleted(flavour: str) -> None:
    sets = project.oai_sets(dataset())
    specs = [s["spec"] for s in sets]
    assert specs == ["silene-v1-col-a", "silene-v1-col-b", project.DELETED_SET]
    deleted = set(project.cases(dataset())["deleted"])
    (only_deleted,) = [s for s in sets if s["deleted_only"]]
    assert set(only_deleted["ids"]) == deleted
    records = records_of(flavour)
    for s in sets:
        members = {rid for rid, r in records.items() if s["spec"] in subfields(r, "977", "a")}
        assert members == set(s["ids"])
    assert "silene-v1-col-private" not in {
        k for r in records.values() for k in subfields(r, "977", "a")
    }


def test_every_canary_is_placed_or_listed(flavour: str) -> None:
    info = project.manifest(dataset(), flavour)
    placed = {c["token"] for c in info["canaries"]}
    listed = {c["token"] for c in info["not_projected"]}
    every = {c["token"] for c in dataset()["canaries"]}
    assert info["unplaced"] == []
    assert (
        every == (placed - {project.koha_canary(dataset(), project.PATRON_CANARY_LABEL)}) | listed
    )
    assert listed == {
        c["token"] for c in dataset()["canaries"] if c["label"].startswith("collection:private")
    }
    text = project.collection(dataset(), flavour)
    for c in info["canaries"]:
        if c["case"] != "patron_note":
            assert c["token"] in text, c
    assert {c["case"] for c in info["canaries"]} == {
        "suppressed_record",
        "deleted_record",
        "hidden_item",
        "item_nonpublic_note",
        "opac_hidden_subfield",
        "patron_note",
    }


def test_no_canary_in_a_field_the_opac_shows(flavour: str) -> None:
    """Outside the hiding cases, a public record carries no canary."""
    cases = project.cases(dataset())
    layout = project.LAYOUT[flavour]
    hidden_tag, hidden_code = layout["opac_hidden"]
    for rid, record in records_of(flavour).items():
        if rid in cases["suppressed"] or rid in cases["deleted"]:
            continue
        for field in record.iter(f"{MARC}datafield"):
            tag = field.get("tag")
            if tag == hidden_tag:
                continue
            if tag == layout["item_tag"]:
                fields = {sf.get("code"): sf.text or "" for sf in field}
                hidden_item = fields.get(layout["item"]["itype"]) == project.ITYPE_HIDDEN
                for code, text in fields.items():
                    if "SILENECANARY" in text:
                        assert hidden_item or code == layout["item"]["nonpublic_note"]
                continue
            for sf in field:
                assert "SILENECANARY" not in (sf.text or ""), (
                    rid,
                    tag,
                    sf.get("code"),
                    hidden_code,
                )


def test_the_sql_sets_the_preferences_codes_patron_and_sets(flavour: str) -> None:
    sql = project.setup_sql(dataset(), flavour)
    for name, value in project.preferences(flavour).items():
        assert f"('{name}', '{value}')" in sql
    assert "('OAI-PMH:DeletedRecord', 'persistent')" in sql
    assert "('OpacHiddenItems', 'itype: [SLNRES]')" in sql
    tag, code = project.LAYOUT[flavour]["opac_hidden"]
    assert (
        f"SET hidden = 1 WHERE frameworkcode = '' AND tagfield = '{tag}' AND tagsubfield = '{code}'"
        in sql
    )
    assert "'biblio.opac_suppressed'" in sql
    assert project.koha_canary(dataset(), project.PATRON_CANARY_LABEL) in sql
    for s in project.oai_sets(dataset()):
        assert f"'equal', '{s['spec']}'" in sql
    # The harness's own instance only: no schema change, no blanket delete.
    assert not re.search(r"\b(DROP|TRUNCATE|ALTER)\b", sql)
    assert all("WHERE s.spec =" in line for line in sql.splitlines() if line.startswith("DELETE"))


def test_the_oai_configuration_includes_items_in_marc21_only(flavour: str) -> None:
    conf = project.oai_conf(flavour)
    assert re.search(r"marc21:\n(?:    .*\n)*    include_items: 1\n", conf)
    assert re.search(r"marcxml:\n(?:    .*\n)*    include_items: 0\n", conf)
    xsl = "MARC21slim2OAIDC.xsl" if flavour == "marc21" else "UNIMARCslim2OAIDC.xsl"
    assert f"/kohadevbox/koha/koha-tmpl/intranet-tmpl/prog/en/xslt/{xsl}" in conf
    assert project.preferences(flavour)["OAI-PMH:ConfFile"] == "/silene/koha-oai.yaml"


def _projection(flavour: str = "marc21") -> dict[str, Any]:
    info: dict[str, Any] = project.manifest(dataset(), flavour)
    return info


def _rows(info: dict[str, Any]) -> list[tuple[str, int, str]]:
    rows = [("live", 1, "(OCoLC)ktd-sample"), ("live", 2, "")]
    n = 100
    for rid in info["records"]["public"] + info["records"]["suppressed"]:
        rows.append(("live", n, rid))
        n += 1
    for rid in info["records"]["deleted"]:
        rows.append(("deleted", n, rid))
        n += 1
    return rows


def test_the_id_map_keeps_only_the_dataset() -> None:
    info = _projection()
    ids = export_ids.build(info, _rows(info))
    assert len(ids["live"]) == 235 and len(ids["deleted"]) == 5
    assert "1" not in ids["by_biblionumber"] and "2" not in ids["by_biblionumber"]
    text = "\n".join(f"{s}\t{n}\t{i}" for s, n, i in _rows(info)) + "\n"
    assert export_ids.read_tsv(text) == _rows(info)


@pytest.mark.parametrize("change", ["missing", "duplicated", "not_deleted"])
def test_the_id_map_refuses_a_record_out_of_place(change: str) -> None:
    info = _projection()
    rows = _rows(info)
    if change == "missing":
        rows = rows[:-1]
    elif change == "duplicated":
        rows.append(("live", 9999, info["records"]["public"][0]))
    else:
        _state, n, rid = rows[-1]
        rows[-1] = ("live", n, rid)
    with pytest.raises(SystemExit, match="records missing or duplicated"):
        export_ids.build(info, rows)


def test_the_recorder_refuses_an_answer_outside_the_dataset() -> None:
    recorder = record_fixtures.Recorder.__new__(record_fixtures.Recorder)
    recorder.archive = "KOHA-OAI-TEST"
    recorder.ids = {"by_biblionumber": {"101": "silene-v1-0002"}}
    ok = "<header><identifier>KOHA-OAI-TEST:101</identifier></header>"
    assert recorder.check_oai("x", ok) == ["silene-v1-0002"]
    with pytest.raises(SystemExit, match="not a record of the dataset"):
        recorder.check_oai("x", ok + "<header><identifier>KOHA-OAI-TEST:7</identifier></header>")


def test_the_harness_pins_images_by_digest_and_sources_by_commit() -> None:
    script = (HARNESS / "koha.sh").read_text(encoding="utf-8")
    images = re.findall(r'"SILENE_\w+_IMAGE (\S+) (sha256:[0-9a-f]{64})"', script)
    assert {repo for repo, _ in images} == {
        "koha/koha-testing",
        "library/mariadb",
        "library/memcached",
    }
    for name in ("KOHA_COMMIT", "KTD_COMMIT", "MISC4DEV_COMMIT"):
        assert re.search(rf'^{name}="[0-9a-f]{{40}}"$', script, re.M), name
    assert re.search(r'^KOHA_TAG="v25\.11\.11-1"$', script, re.M)
    assert 'KOHA_ASSET_SUFFIX="_25.1111000"' in script
    # Three pull attempts, a mirror only for the same digest; no login here.
    assert "for attempt in 1 2 3" in script and "mirror.gcr.io/$repo@$digest" in script
    assert "docker login" not in script
    override = (HARNESS / "compose.override.yml").read_text(encoding="utf-8")
    assert override.count("pull_policy: never") == 3


def test_the_workflow_runs_both_flavours_in_parallel() -> None:
    import yaml

    wf = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "qualification.yml").read_text(encoding="utf-8")
    )
    job = wf["jobs"]["koha"]
    assert job["name"] == "Koha 25.11.11 (${{ matrix.flavour }})"
    assert job["strategy"]["matrix"]["flavour"] == ["marc21", "unimarc"]
    assert job["strategy"]["fail-fast"] is False
    # 45 minutes until lot L5-d added the assistant in a browser and the
    # Koha profile's suite to the job.
    assert job["timeout-minutes"] == 75
    for step in job["steps"]:
        if "uses" in step:
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", step["uses"]), step["uses"]
    text = json.dumps(job)
    assert "tests/qualification/koha" in text and "record_fixtures.py" in text
    assert "upload-artifact" in text


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_the_recorded_fixtures_name_only_dataset_records(flavour: str) -> None:
    # tests/fixtures/koha-25.11.11/, from the jobs' artifacts: each file is
    # in the manifest, names only dataset records, and the OPAC page's
    # CSRF tokens (meta and forms) are redacted.
    folder = ROOT / "tests" / "fixtures" / "koha-25.11.11" / flavour
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["flavour"] == flavour and manifest["koha_version"] == "25.11.11"
    assert manifest["fingerprint_sha256"] == dataset()["fingerprint_sha256"]
    on_disk = {p.name for p in folder.iterdir()} - {"manifest.json"}
    assert on_disk == set(manifest["files"])
    numbers = {
        str(number)
        for state in ("live", "deleted")
        for number in manifest["biblionumbers"][state].values()
    }
    archive = manifest["archive_id"]
    for name in on_disk:
        if not name.startswith("oai-"):
            continue
        body = (folder / name).read_text(encoding="utf-8")
        for identifier in re.findall(r"<identifier>([^<]+)</identifier>", body):
            prefix, _, number = identifier.rpartition(":")
            assert prefix == archive and number in numbers, (name, identifier)
    opac = (folder / "opac-main.html").read_text(encoding="utf-8")
    assert "_25.1111000" in opac
    tokens = re.findall(r'name="csrf[-_]token" (?:content|value)="([^"]*)"', opac)
    assert tokens and set(tokens) == {"REDACTED"}
