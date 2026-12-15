"""Lot L5-e: Koha through SRU, the negative proof, offline (decisions I-40, I-41).

The live sentinel is ``tests/qualification/koha/test_sru_sentinel_koha.py``
(step « Preflight and SRU sentinel » of both Koha jobs). Here, without
an instance:

* the answers the jobs recorded from Zebra's public server
  (``tests/fixtures/koha-25.11.11/``) hold the suppressed record and the
  item's non-public note, canaries included (bug 42952);
* the Koha profile reads OAI-PMH only and says why;
* the generic SRU acknowledgement names the case and sends Koha to
  OAI-PMH; the support sheet of a Koha source explains how to enable it.

If the recorded answers or the live sentinel stop showing the leak on a
tested line (bug 42952 fixed there), I-41 must be revised for that line.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.admin_api.imports import SRU_ACKNOWLEDGEMENT
from app.admin_ui.assistant import sheet
from app.admin_ui.assistant.state import Found
from app.connectors.registry import load_registry
from app.i18n import EN, FR

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "scripts" / "qualification" / "koha"
FIXTURES = ROOT / "tests" / "fixtures" / "koha-25.11.11"
SRW = "{http://www.loc.gov/zing/srw/}"
TOKEN = re.compile(r"SILENECANARY[0-9a-f]{12}")


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


project = _load("silene_qual_koha_project_l5e", HARNESS / "project.py")
make_dataset = _load(
    "silene_qual_make_dataset_l5e", ROOT / "scripts" / "qualification" / "make_dataset.py"
)


@cache
def canaries(flavour: str) -> tuple[dict[str, Any], ...]:
    dataset = make_dataset.build_dataset(make_dataset.DEFAULT_SEED)
    return tuple(project.manifest(dataset, flavour)["canaries"])


@pytest.mark.parametrize("flavour", ["marc21", "unimarc"])
@pytest.mark.parametrize("case", ["suppressed_record", "item_nonpublic_note"])
def test_zebra_served_what_the_opac_hides(flavour: str, case: str) -> None:
    manifest = json.loads((FIXTURES / flavour / "manifest.json").read_text(encoding="utf-8"))
    name = f"sru-search-{case.replace('_', '-')}.xml"
    entry = manifest["files"][name]
    assert entry["case"] == case and entry["request"]["query"].startswith("rec.id=")
    body = (FIXTURES / flavour / name).read_text(encoding="utf-8")
    root = ET.fromstring(body)
    # Anonymous, one record: Zebra knows nothing of the OPAC's rules.
    assert root.findtext(f"{SRW}numberOfRecords") == "1"
    expected = {
        c["token"]
        for c in canaries(flavour)
        if c["case"] == case and c["record"] == entry["dataset_id"]
    }
    assert expected and expected <= set(TOKEN.findall(body))


def test_the_koha_profile_reads_oai_pmh_only_and_says_why() -> None:
    koha = load_registry()["koha"]
    assert [i.protocol for i in koha.interfaces] == ["oai_pmh"]
    assert not [f for f in koha.formats if "SRU" in f.upper()]
    text = koha.source_configuration
    for words in ("42952", "OAI-PMH", "25.11.05", "OAI-PMH:DeletedRecord", "oai.pl"):
        assert words in text, words


def test_the_generic_sru_acknowledgement_names_the_case() -> None:
    texts = {
        "api": SRU_ACKNOWLEDGEMENT,
        "imports.en": EN["imports.add.sru_acknowledge"],
        "imports.fr": FR["imports.add.sru_acknowledge"],
        "assistant.en": EN["assistant.found.expert_sru"],
        "assistant.fr": FR["assistant.found.expert_sru"],
    }
    for where, text in texts.items():
        assert "42952" in text and "Koha" in text and "OAI-PMH" in text, where
        assert "25.11.05" in text, where
    assert "internal notes" in SRU_ACKNOWLEDGEMENT and "hides" in SRU_ACKNOWLEDGEMENT
    assert "notes internes" in FR["imports.add.sru_acknowledge"]
    assert "masque" in FR["imports.add.sru_acknowledge"]


@pytest.mark.parametrize("catalogue", [EN, FR])
def test_the_koha_support_sheet_explains_how_to_enable_oai_pmh(
    catalogue: dict[str, str],
) -> None:
    built = sheet.build(
        Found("https://k.example.org", "sheet", "koha", "probable", None, "not_supported")
    )
    assert built.interface_key == "assistant.sheet.interface.koha"
    text = sheet.text(built, lambda key: catalogue.get(key, key))
    for words in ("OAI-PMH", "OAI-PMH:DeletedRecord", "/cgi-bin/koha/oai.pl", "25.11.05"):
        assert words in text, words
    assert "42952" in text and "37713" in text
    # Another product keeps the protocol's own text.
    other = sheet.build(Found("https://a.example.org", "sheet", "atom", "probable", None))
    assert other.interface_key == "assistant.sheet.interface.oai_pmh"


def test_the_live_sentinel_says_when_i41_must_be_revised() -> None:
    sentinel = (ROOT / "tests" / "qualification" / "koha" / "test_sru_sentinel_koha.py").read_text(
        encoding="utf-8"
    )
    assert "I-41 must be revised" in sentinel and "42952" in sentinel
    script = (HARNESS / "koha.sh").read_text(encoding="utf-8")
    assert 'echo "ENABLE_SRU=\\"yes\\""' in script
