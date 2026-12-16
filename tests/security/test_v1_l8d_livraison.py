"""Lot L8-d: the delivery dossier of spec V1 §18 (``docs/livraison-v1.md``).

The dossier maps every condition of done and every deliverable of §18,
every blocking scenario of §15.3 and every acceptance indicator of
§15.1 to its evidence, or to what is missing. A machine can keep it
honest on three points:

* nothing of §18, §15.3 or §15.1 is left out;
* every file it cites exists (a renamed test would leave a dead proof);
* every CI run it cites is listed, with its workflow and commit, in the
  table of runs checked against the GitHub API (a test cannot call it).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOSSIER = ROOT / "docs" / "livraison-v1.md"
SPEC = ROOT / "docs" / "specs" / "silene-v1.md"
PLAN = ROOT / "docs" / "plan-v1.md"


def _dossier() -> str:
    return DOSSIER.read_text(encoding="utf-8")


def _section(text: str, title: str) -> str:
    start = text.index(f"\n## {title}")
    end = text.find("\n## ", start + 1)
    return text[start : end if end != -1 else len(text)]


def _spec_18() -> str:
    spec = SPEC.read_text(encoding="utf-8")
    start = spec.index("## 18.")
    return spec[start : spec.index("## 19.", start)]


def test_every_condition_of_done_has_its_row() -> None:
    conditions = re.findall(r"^- (.+?)(?: ;|\.)$", _spec_18(), re.M)
    assert len(conditions) == 8
    table = _section(_dossier(), "Conditions de terminé")
    for condition in conditions:
        assert condition in table, condition


def test_every_deliverable_has_its_row() -> None:
    line = next(x for x in _spec_18().splitlines() if x.startswith("Livrables :"))
    listed = line.removeprefix("Livrables :").split(". Une suite")[0]
    deliverables = [d.strip(" .") for d in listed.split(",")]
    assert len(deliverables) == 14
    table = _section(_dossier(), "Livrables")
    rows = {r.split("|")[1].strip() for r in table.splitlines() if r.startswith("| ")}
    missing = [d for d in deliverables if d not in rows]
    assert not missing, missing


def test_every_blocking_scenario_and_indicator_is_there() -> None:
    dossier = _dossier()
    scenarios = _section(dossier, "Scénarios bloquants")
    for n in range(1, 25):
        assert re.search(rf"^\| TST-{n:02d} \|", scenarios, re.M), n
    spec = SPEC.read_text(encoding="utf-8")
    table = spec[spec.index("| Indicateur |") : spec.index("Les objectifs chiffrés")]
    indicators = [r.split("|")[1].strip() for r in table.splitlines()[2:] if r.startswith("|")]
    assert len(indicators) == 13
    found = _section(dossier, "Indicateurs de recette")
    for indicator in indicators:
        assert f"| {indicator} |" in found, indicator


def test_every_state_is_one_of_the_honest_words() -> None:
    allowed = re.compile(
        r"^(fait|livré|partiel|BLOQUÉ \(humain\)|non prouvé|fait sur runner|"
        r"fait \(.+\)|construits et testés, jamais publiés|produits à blanc)$"
    )
    for title in ("Conditions de terminé", "Livrables", "Scénarios bloquants"):
        table = _section(_dossier(), title)
        rows = [r for r in table.splitlines() if r.startswith("| ") and not r.startswith("| #")]
        rows = [r for r in rows if not r.startswith(("| Livrable", "| ID"))]
        column = 3 if title == "Conditions de terminé" else 2
        for row in rows:
            state = row.split("|")[column].strip()
            assert allowed.match(state), (title, row[:60], state)


_PATH = re.compile(
    r"`((?:app|tests|scripts|docs|packaging|\.github)/[\w./*-]+|"
    r"[A-Z]+\.md|Dockerfile|requirements\.txt)`"
)
_LINK = re.compile(r"\]\((\.{1,2}/[^)#\s]+|[\w-]+\.md)(?:#[^)]*)?\)")


def test_every_file_the_dossier_cites_exists() -> None:
    text = _dossier()
    cited = set(_PATH.findall(text))
    assert len(cited) > 30
    missing = sorted(c for c in cited if not list(ROOT.glob(c)))
    assert not missing, missing
    links = _LINK.findall(text)
    assert links
    dead = sorted(link for link in links if not (DOSSIER.parent / link).exists())
    assert not dead, dead


def test_every_cited_run_is_in_the_table_of_checked_runs() -> None:
    text = _dossier()
    table = _section(text, "Runs CI cités")
    listed = set(re.findall(r"^\| (\d{11}) \| [^|]+ \| [^|]+ \| `[0-9a-f]{7}` \|", table, re.M))
    assert listed
    cited = set(re.findall(r"\brun (\d{11})\b|\bruns? (?:\d{11}, )*(\d{11})", text, re.I))
    numbers = set(re.findall(r"\b(\d{11})\b", text))
    assert cited and numbers <= listed, sorted(numbers - listed)


@pytest.mark.parametrize("sub_lot", ["L8-e", "L8-f", "L8-g", "L8-h", "L8-i"])
def test_each_human_sub_lot_is_blocked_in_the_plan_and_named_here(sub_lot: str) -> None:
    plan = PLAN.read_text(encoding="utf-8")
    line = next(x for x in plan.splitlines() if f"**{sub_lot}**" in x)
    assert "**BLOQUÉ (humain)**" in line
    assert line.startswith("- [ ]")
    assert f"**{sub_lot}**" in _section(_dossier(), "Ce qui reste bloqué sur un humain")


def test_the_dossier_does_not_claim_the_v1_is_done() -> None:
    text = _dossier()
    assert "n'est pas terminée" in text
    assert "1.0.0-rc.N" in text
