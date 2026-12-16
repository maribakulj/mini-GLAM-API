"""Lot L5-c: the generic OAI-PMH connector, offline (decisions I-6, I-42, I-48).

The suite itself (``tests/qualification/oai_generic``) runs against the
real repositories of ``qualification.yml``; here, without one:

* the ``oai-dc-v1`` mapping profile ships and maps what the Dublin Core
  reader gives, nothing else;
* the registry entry names an adapter, its visibility is the operator's
  acknowledgement (``verified_public_surface``) and names the case of
  library systems that serve hidden records over OAI-PMH (I-42);
* the generic acknowledgement, in English and French, names that case;
* the repository descriptor of the Koha harness (``oai_repository.py``)
  and its ``mutate`` command are what the suite relies on.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.admin_ui.assistant.source import EVIDENCE, OAI_KIND
from app.connectors.contracts import Capabilities
from app.connectors.levels import LiveChecks, SourceIdentity, support_level
from app.connectors.registry import load_mapping_profile, load_registry
from app.i18n import EN, FR
from app.importers.oaipmh import dc_record_to_doc
from app.mapping.service import mapping_profile

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "scripts" / "qualification" / "koha"
OAI = "http://www.openarchives.org/OAI/2.0/"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


oai_repository = _load("silene_qual_koha_oai_repository", HARNESS / "oai_repository.py")
project = _load("silene_qual_koha_project_l5c", HARNESS / "project.py")
make_dataset = _load(
    "silene_qual_make_dataset_l5c", ROOT / "scripts" / "qualification" / "make_dataset.py"
)


def _record(dc: str) -> tuple[ET.Element, ET.Element]:
    root = ET.fromstring(
        f'<record xmlns="{OAI}"><header><identifier>oai:x:1</identifier>'
        "<datestamp>2026-12-15T00:00:00Z</datestamp></header><metadata>"
        '<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/"'
        ' xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"{dc}</oai_dc:dc></metadata></record>"
    )
    header, metadata = root.find(f"{{{OAI}}}header"), root.find(f"{{{OAI}}}metadata")
    assert header is not None and metadata is not None
    return header, metadata


def test_the_oai_dc_profile_ships_and_maps_what_the_reader_gives() -> None:
    rules = load_mapping_profile("oai-dc-v1")
    assert mapping_profile("oaipmh") == ("oai-dc-v1", rules)
    doc = dc_record_to_doc(
        *_record(
            "<dc:identifier>rec-1</dc:identifier>"
            "<dc:identifier>https://iiif.example.org/rec-1/manifest.json</dc:identifier>"
            "<dc:title>Vue du port</dc:title><dc:description>Une vue.</dc:description>"
            "<dc:creator>Anonyme</dc:creator><dc:subject>Ports</dc:subject>"
            "<dc:date>1890</dc:date><dc:type>Image</dc:type><dc:language>fre</dc:language>"
            "<dc:rights>Domaine public</dc:rights>"
        )
    )
    assert doc is not None
    sources = {rule.source for rule in rules.values()}
    # Every rule reads a field the reader gives; nothing is invented.
    assert sources <= set(doc), sources - set(doc)
    assert rules["id"].criticality == "required" and rules["type"].criticality == "required"
    assert rules["links.iiif_manifest"].mode == "url_passthrough"
    # Without dc:identifier (Koha's MARC 21 stylesheet), the header's identifier.
    bare = dc_record_to_doc(*_record("<dc:title>Sans identifiant</dc:title>"))
    assert bare is not None and bare["id"] == "oai:x:1" and bare["type"] == "record"


def test_the_registry_entry_has_an_adapter_and_an_acknowledged_visibility() -> None:
    entry = load_registry()["oai-pmh"]
    [interface] = entry.interfaces
    assert interface.adapter == "oai_pmh_v1" and interface.modes == ("mirror",)
    assert entry.mapping_profile == "oai-dc-v1"
    assert entry.visibility.strategy == "verified_public_surface"
    assert "Koha before 25.11.05" in entry.visibility.notes


def test_the_generic_acknowledgement_names_the_case_of_i42() -> None:
    assert "Koha before 25.11.05" in EN["assistant.found.oai.acknowledge"]
    assert "Koha before 25.11.05" in EN["assistant.found.oai.reads"]
    # The words of I-42.
    words = "certains SIGB servent en OAI les notices masquées à l'OPAC, par exemple Koha avant 25.11.05"
    for key in ("assistant.found.oai.acknowledge", "assistant.found.oai.reads"):
        assert words.lower() in FR[key].lower(), key
    assert "Koha before 25.11.05" in EVIDENCE[OAI_KIND]
    assert "Koha before 25.11.05" in EN["imports.add.url_help"]
    assert "Koha avant 25.11.05" in FR["imports.add.url_help"]


def test_the_connect_page_asks_for_the_acknowledgement() -> None:
    page = ROOT / "app" / "admin_ui" / "templates" / "setup" / "assistant" / "connect.html"
    text = page.read_text(encoding="utf-8")
    assert "t('assistant.found.oai.acknowledge')" in text
    assert 'name="acknowledge" value="yes" required' in text


# ---------------------------------------------------------------------------
# The Koha harness's repository descriptor
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def dataset() -> dict[str, Any]:
    data: dict[str, Any] = make_dataset.build_dataset(make_dataset.DEFAULT_SEED)
    return data


@pytest.mark.parametrize("flavour", ["marc21", "unimarc"])
def test_the_descriptor_lists_what_the_suite_needs(
    flavour: str, dataset: dict[str, Any], tmp_path: Path
) -> None:
    project.write(dataset, flavour, tmp_path)
    projection = json.loads((tmp_path / "projection.json").read_text(encoding="utf-8"))
    cases = projection["records"]
    numbers = iter(range(1000, 2000))
    ids = {
        "live": {i: str(next(numbers)) for i in cases["public"] + cases["suppressed"]},
        "deleted": {i: str(next(numbers)) for i in cases["deleted"]},
    }
    d = oai_repository.build(dataset, projection, ids, "http://k/oai.pl", ["/h/koha.sh", "mutate"])
    label = {"marc21": "MARC 21", "unimarc": "UNIMARC"}[flavour]
    assert d["name"] == f"Koha 25.11.11 ({label})" and d["variant"] == flavour
    assert d["mutate"] == ["/h/koha.sh", "mutate", flavour]
    archive = projection["preferences"]["OAI-PMH:archiveID"]
    everyone = cases["public"] + cases["suppressed"] + cases["deleted"]
    assert sorted(d["identifiers"]) == sorted(everyone)
    assert all(v.startswith(archive + ":") for v in d["identifiers"].values())
    assert (d["public"], d["hidden"], d["deleted"]) == (
        cases["public"],
        cases["suppressed"],
        cases["deleted"],
    )
    # Every canary of the dataset and every place the projection put one.
    tokens = {c["token"] for c in d["canaries"]}
    assert {c["token"] for c in dataset["canaries"]} <= tokens
    assert {c["token"] for c in projection["canaries"]} <= tokens
    # Only plain public records may be changed, enough for the suite (2+2+1, 2+1).
    by_id = {str(r["id"]): r for r in dataset["records"]}
    assert len(d["mutable"]) >= 8 and set(d["mutable"]) <= set(cases["public"])
    assert not [i for i in d["mutable"] if by_id[i]["roles"] or by_id[i].get("edge_cases")]
    # Each schema departure says why Silene is not affected.
    for deviation in d["xsd_deviations"]:
        assert deviation["verbs"] and deviation["pattern"] and len(deviation["reason"]) > 40


def test_koha_sh_mutate_refuses_an_unknown_action() -> None:
    done = subprocess.run(
        ["bash", str(HARNESS / "koha.sh"), "mutate", "marc21", "drop"],
        input="silene-v1-0030\n",
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 2 and "modify|hide|show|delete" in done.stderr


def test_mutate_pl_checks_every_record_before_changing_any() -> None:
    script = (HARNESS / "container" / "mutate.pl").read_text(encoding="utf-8")
    assert "035" in script and "@found == 1" in script
    # The lookups all come before the first change.
    assert script.index("@found == 1") < script.index("for my $target (@targets)")
    for action in ("modify", "hide", "show", "delete"):
        assert action in script
    shell = (HARNESS / "koha.sh").read_text(encoding="utf-8")
    assert "mutate) cmd_mutate ;;" in shell and "/silene/mutate.pl" in shell
    assert "oai_repository.py" in shell and "SILENE_QUAL_OAI_REPOSITORY" in shell


# ---------------------------------------------------------------------------
# Certification (I-48) and the generic fallback of D-5
# ---------------------------------------------------------------------------

LIVE = LiveChecks(
    Capabilities(
        text_search=False,
        lookup=False,
        filters=False,
        facets=False,
        sorts=False,
        suggest=False,
        date_range=False,
        enumeration=True,
        exact_totals=False,
        deletions=True,
        max_depth=None,
        visibility="public_surface",
    )
)
OAI_2 = SourceIdentity("oai-pmh", "protocol_recognized", "2.0")


def test_oai_pmh_is_certified_on_koha_and_level_b() -> None:
    q = load_registry()["oai-pmh"].qualification
    assert q.status == "certified"
    # One line per real repository of the CI (I-48): Koha's (L5-c), then
    # AtoM 2.10.2's (lot L5-f, run 49778413458), then CollectiveAccess
    # 2.0.12's provider (lot L5-h, run 49800893608), then PMB 8.1.1.8's
    # outgoing OAI connector (lot L5-j0, run 49831788948): one line per
    # repository, as I-48 asks.
    assert [(t.line, t.exact) for t in q.tested_versions] == [("2.0", "2.0")] * 4
    assert "dépôt Koha 25.11.11" in q.tested_versions[0].ci
    assert "dépôt AtoM 2.10.2" in q.tested_versions[1].ci
    assert "dépôt CollectiveAccess 2.0.12" in q.tested_versions[2].ci
    assert "dépôt PMB 8.1.1.8" in q.tested_versions[3].ci
    assert all("oai_generic" in t.ci for t in q.tested_versions)
    level = support_level(OAI_2, load_registry()["oai-pmh"], LIVE, "passed")
    assert level.level == "B", level.reasons
    # Without the acknowledgement of what the repository serves: D.
    assert support_level(OAI_2, load_registry()["oai-pmh"], LIVE, "absent").level == "D"
    # A version outside the range is not B.
    other = SourceIdentity("oai-pmh", "protocol_recognized", "1.1")
    assert support_level(other, load_registry()["oai-pmh"], LIVE, "passed").level == "C"


def test_the_generic_fallback_of_d5_is_real() -> None:
    registry = load_registry()
    koha = support_level(
        SourceIdentity("koha", "confirmed", "25.11.11"), registry["koha"], LIVE, "passed"
    )
    assert koha.level != "A" and koha.fallback == "oai-pmh"
    fallback = support_level(OAI_2, registry[koha.fallback], LIVE, "passed")
    assert fallback.level == "B"
