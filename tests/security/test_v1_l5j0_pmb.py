"""Lot L5-j0: the PMB 8.1 harness (decision I-47), offline.

The instance only runs in the ``PMB 8.1`` job of ``qualification.yml``
(the generic OAI-PMH suite, ``tests/qualification/oai_generic``). Here the
projection, the descriptor and the harness's pins are checked as code and
text:

* the dataset is not changed (its fingerprint, D-5);
* every record is one well-formed UNIMARC record in ISO 2709, UTF-8
  declared in 100$a, its description in 330$a (the key the harness finds
  it by), ``internal_note`` in 610$a;
* public records go to ``public.mrc``, private ones to ``reserved.mrc``
  (the reserved status, never in the repository's set), nothing else;
* every canary is placed in PMB or listed as not projected, with a reason;
* the descriptor matches PMB's records by description and status, lists
  what PMB refused, keeps itself current after a change, and declares
  PMB's departures, each proven by the generic suite;
* the archive is the publisher's, pinned by SHA-256; no third-party
  image; the set is refreshed by the repository, never by the form that
  loses deletions;
* the job runs the generic suite with actions pinned by commit.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "scripts" / "qualification" / "pmb"
FIELD_END = b"\x1e"
RECORD_END = b"\x1d"
SUBFIELD = b"\x1f"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


project = _load("silene_qual_pmb_project", HARNESS / "project.py")
oai_repository = _load("silene_qual_pmb_oai_repository", HARNESS / "oai_repository.py")
populate = _load("silene_qual_pmb_populate", HARNESS / "populate.py")
make_dataset = _load(
    "silene_qual_make_dataset_pmb", ROOT / "scripts" / "qualification" / "make_dataset.py"
)


@cache
def dataset() -> dict[str, Any]:
    data: dict[str, Any] = make_dataset.build_dataset(make_dataset.DEFAULT_SEED)
    return data


def read_iso2709(data: bytes) -> list[dict[str, list[bytes]]]:
    """Records of an ISO 2709 file: tag -> field bodies, lengths checked."""
    records = []
    while data:
        total = int(data[:5])
        record, data = data[:total], data[total:]
        assert record.endswith(RECORD_END)
        base = int(record[12:17])
        directory = record[24 : base - 1]
        assert record[base - 1 : base] == FIELD_END
        assert len(directory) % 12 == 0
        fields: dict[str, list[bytes]] = {}
        for k in range(0, len(directory), 12):
            entry = directory[k : k + 12]
            tag, length, start = entry[:3].decode(), int(entry[3:7]), int(entry[7:12])
            body = record[base + start : base + start + length]
            assert body.endswith(FIELD_END), tag
            fields.setdefault(tag, []).append(body[:-1])
        records.append(fields)
    return records


def subfield(body: bytes, code: str) -> list[str]:
    return [p[1:].decode("utf-8") for p in body.split(SUBFIELD)[1:] if p[:1] == code.encode()]


@cache
def projected(tmp: str) -> dict[str, Any]:
    info: dict[str, Any] = project.write(dataset(), Path(tmp))
    return info


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("pmb")
    projected(str(path))
    return path


def test_the_dataset_is_not_changed(out: Path) -> None:
    info = projected(str(out))
    assert info["fingerprint_sha256"] == dataset()["fingerprint_sha256"]
    assert info["pmb_version"] == "8.1.1.8"


def test_each_case_is_one_file_of_well_formed_unimarc(out: Path) -> None:
    info = projected(str(out))
    by_id = {str(r["id"]): r for r in dataset()["records"]}
    for case in ("public", "reserved"):
        records = read_iso2709((out / info["files"][case]).read_bytes())
        ids = info["records"][case]
        assert len(records) == len(ids)
        for rid, fields in zip(ids, records, strict=True):
            record = by_id[rid]
            assert record["public"] is (case == "public")
            assert fields["001"] == [rid.encode()]
            # UTF-8 declared where PMB's import reads it.
            assert subfield(fields["100"][0], "a")[0][26:28] == "50"
            assert subfield(fields["330"][0], "a") == [record["description"]]
            if record.get("title"):
                assert subfield(fields["200"][0], "a") == [record["title"]]
            else:
                assert "200" not in fields
            note = record.get("internal_note")
            assert [subfield(b, "a")[0] for b in fields.get("610", [])] == ([note] if note else [])


def test_the_descriptions_are_the_key_and_unique(out: Path) -> None:
    info = projected(str(out))
    descriptions = list(info["descriptions"].values())
    assert len(set(descriptions)) == len(descriptions) == len(dataset()["records"])


def test_every_canary_is_placed_or_left_with_a_reason(out: Path) -> None:
    info = projected(str(out))
    placed = {c["token"] for c in info["canaries"]}
    left = {c["token"] for c in info["not_projected"]}
    assert not placed & left
    assert placed | left == {c["token"] for c in dataset()["canaries"]}
    assert all(c["reason"] for c in info["not_projected"])
    public = set(info["records"]["public"])
    for c in info["canaries"]:
        # In a public record, a canary is only in the free keywords (610$a),
        # which PMB's Dublin Core does not carry.
        if c["record"] in public:
            assert c["case"] == "free_keyword" and c["marc"] == "610$a"


def _notices(info: dict[str, Any], refuse: set[str]) -> list[tuple[int, int, str]]:
    rows = []
    n = 0
    for case, status in (("public", 1), ("reserved", 5)):
        for rid in info["records"][case]:
            if rid in refuse:
                continue
            n += 1
            rows.append((n, status, info["descriptions"][rid]))
    return rows


SETUP = {
    "status_public": 1,
    "status_reserved": 5,
    "set_spec": "set_1",
    "oai_url": "http://127.0.0.1:63201/pmb/ws/oai/1",
    "repository_identifier": "qualification.silene.example",
}


def test_the_descriptor_finds_each_record_and_lists_the_refused(out: Path) -> None:
    info = projected(str(out))
    untitled = next(str(r["id"]) for r in dataset()["records"] if not r.get("title"))
    notices = _notices(info, {untitled})
    descriptor = oai_repository.build(dataset(), info, SETUP, notices, ["pmb.sh", "mutate"])
    assert descriptor["not_loaded"] == [
        {"id": untitled, "reason": "refused by PMB's import (a record needs a title, 200$a)"}
    ]
    assert untitled not in descriptor["public"] + descriptor["hidden"]
    assert descriptor["sets"] == {"set_1": descriptor["public"]}
    assert descriptor["deleted_record"] == "persistent"
    first = info["records"]["public"][0]
    assert descriptor["identifiers"][first] == "oai:qualification.silene.example:1"


def test_a_record_in_the_wrong_status_stops_the_descriptor(out: Path) -> None:
    info = projected(str(out))
    notices = _notices(info, set())
    notices[0] = (notices[0][0], 5, notices[0][2])
    with pytest.raises(ValueError, match="status"):
        oai_repository.build(dataset(), info, SETUP, notices, ["pmb.sh", "mutate"])


def test_the_descriptor_follows_the_changes(out: Path) -> None:
    info = projected(str(out))
    descriptor = oai_repository.build(
        dataset(), info, SETUP, _notices(info, set()), ["pmb.sh", "mutate"]
    )
    a, b = descriptor["mutable"][:2]
    hidden = oai_repository.apply(descriptor, "hide", [a])
    assert a in hidden["hidden"] and a not in hidden["public"] + hidden["sets"]["set_1"]
    shown = oai_repository.apply(hidden, "show", [a])
    assert a in shown["public"] and a in shown["sets"]["set_1"]
    gone = oai_repository.apply(shown, "delete", [b])
    assert b in gone["deleted"] and b not in gone["public"] + gone["sets"]["set_1"]
    assert b not in gone["mutable"]
    with pytest.raises(ValueError):
        oai_repository.apply(gone, "rename", [a])


def test_the_descriptor_declares_the_departures_of_the_repository() -> None:
    codes = [d["code"] for d in oai_repository.PROTOCOL_DEVIATIONS]
    assert codes == ["window_to_the_minute"]
    deviations = oai_repository.XSD_DEVIATIONS + oai_repository.PROTOCOL_DEVIATIONS
    assert all(d["reason"] for d in deviations)
    for d in oai_repository.XSD_DEVIATIONS:
        re.compile(d["pattern"])
        assert d["verbs"]
    # The generic suite proves the protocol departure before it takes
    # another route.
    suite = ROOT / "tests" / "qualification" / "oai_generic" / "test_qualification_oai_generic.py"
    text = suite.read_text(encoding="utf-8")
    assert '"window_to_the_minute" in declared' in text
    assert '"from is now read to the second"' in text


def test_the_set_is_refreshed_by_the_repository() -> None:
    # The form's manual update passes no caller to updateDeletedRecords and
    # would lose the records that left the set: the harness asks the
    # repository instead (Identify, once the set's cache has expired).
    text = (HARNESS / "populate.py").read_text(encoding="utf-8")
    refresh = text[text.index("def _refresh") : text.index("def _delete")]
    assert "verb=Identify" in refresh and "manual_update" not in refresh
    assert populate.SET_CACHE_WAIT > 1
    # A record keeps its datestamp for the record cache's duration.
    assert populate.RECORD_CACHE_SECONDS == "1"
    assert populate.DELETION_PERSISTENT == "2"


def test_the_pins_of_the_harness() -> None:
    script = (HARNESS / "pmb.sh").read_text(encoding="utf-8")
    url = re.search(r'^PMB_ARCHIVE_URL="([^"]+)"$', script, re.M)
    assert url and url.group(1).startswith("https://forge.sigb.net/attachments/download/")
    assert re.search(r'^PMB_ARCHIVE_SHA256="[0-9a-f]{64}"$', script, re.M)
    assert re.search(r'^PMB_VERSION="8\.1\.1\.8"$', script, re.M)
    assert "sha256sum" in script
    # Never a third-party image (I-47): no container at all.
    for path in HARNESS.iterdir():
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "docker" not in text.lower(), path
    # Only the harness changes PMB; the application never reaches it.
    for path in (ROOT / "app").rglob("*.py"):
        assert "connector_out.php" not in path.read_text(encoding="utf-8"), path


def test_the_pmb_job_runs_the_generic_suite() -> None:
    import yaml

    workflow = ROOT / ".github" / "workflows" / "qualification.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["pmb"]
    assert job["name"] == "PMB 8.1"
    assert job["services"]["mariadb"]["image"] == "mariadb:11.4"
    steps = {s.get("name", ""): s for s in job["steps"]}
    install = steps["Install and populate PMB 8.1.1.8"]
    assert "scripts/qualification/pmb/install.sh" in install["run"]
    suite = steps["Generic OAI-PMH suite (tests/qualification/oai_generic)"]
    assert "tests/qualification/oai_generic" in suite["run"]
    assert suite["env"]["SILENE_QUAL_DESTRUCTIVE"] == "1"
    php = next(s for s in job["steps"] if "setup-php" in str(s.get("uses", "")))
    assert php["with"]["php-version"] == "8.3"
    assert "xsl" in php["with"]["extensions"]
    for step in job["steps"]:
        uses = step.get("uses")
        if uses:
            assert re.search(r"@[0-9a-f]{40}$", uses), uses


def test_the_projection_runs_as_a_script(tmp_path: Path) -> None:
    source = tmp_path / "dataset.json"
    source.write_text(json.dumps(dataset()), encoding="utf-8")
    assert project.main(["--dataset", str(source), "--out", str(tmp_path / "out")]) == 0
    info = json.loads((tmp_path / "out" / "projection.json").read_text(encoding="utf-8"))
    assert set(info["files"].values()) == {p.name for p in (tmp_path / "out").glob("*.mrc")}
