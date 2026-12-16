"""Lot L5-e: Koha's Zebra SRU server serves what the OPAC hides (I-41).

A sentinel, not a qualification. On the L5-b instance, Zebra's public
server is on (``koha.sh`` sets ``ENABLE_SRU``), as an operator would
turn it on to expose SRU. Anonymous searchRetrieve requests by record
number show that it serves:

* every record suppressed from the OPAC (942$n = 1), canaries included;
* every item's non-public note (952$x in MARC 21, 995$z in UNIMARC).

This is Koha bug 42952: Zebra knows nothing of the OPAC's rules. It is
why the Koha profile reads Koha through OAI-PMH only, why its registry
entry names no SRU format, and why the generic SRU acknowledgement names
this case (I-40, I-41).

If this test fails on a tested Koha line (bug 42952 fixed there: Zebra
no longer serves a suppressed record or an internal note), decision
I-41 must be revised for that line; until then, do not relax it.

What else the server serves (the OPAC-hidden subfield, the items of a
hidden item type) is recorded as facts, not checked.

Environment: ``instance.env`` of the instance (``SILENE_QUAL_KOHA_SRU_URL``,
``SILENE_QUAL_KOHA_PROJECTION``, ``SILENE_QUAL_KOHA_IDS``); skipped without
``SILENE_QUAL_KOHA_SRU_URL``.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from functools import cache
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.connectors.registry import load_registry
from app.env import env_str

SRU_URL = env_str("QUAL_KOHA_SRU_URL")
SRW = "{http://www.loc.gov/zing/srw/}"
TOKEN = re.compile(r"SILENECANARY[0-9a-f]{12}")

pytestmark = [
    pytest.mark.qualification,
    pytest.mark.skipif(not SRU_URL, reason="needs a Koha instance (SILENE_QUAL_KOHA_SRU_URL)"),
]
# A harness check: it must pass, and qualifies nothing (conftest.py).
QUALIFIES = False


@pytest.fixture(autouse=True)
def _sentinel_only(qual_facts: dict[str, Any]) -> None:
    qual_facts["sru_sentinel"] = "Koha bug 42952 (I-41): Zebra's public server, anonymous"


@cache
def projection() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        Path(env_str("QUAL_KOHA_PROJECTION")).read_text(encoding="utf-8")
    )
    return data


@cache
def live_numbers() -> dict[str, int]:
    ids = json.loads(Path(env_str("QUAL_KOHA_IDS")).read_text(encoding="utf-8"))
    return {k: int(v) for k, v in ids["live"].items()}


def by_number(client: httpx.Client, number: int) -> tuple[int, str]:
    """What an anonymous client reads of record ``number`` (its count, its text)."""
    resp = client.get(
        SRU_URL,
        params={
            "version": "1.1",
            "operation": "searchRetrieve",
            "query": f"rec.id={number}",
            "recordSchema": "marcxml",
            "maximumRecords": "5",
        },
    )
    assert resp.status_code == 200, resp.status_code
    root = ET.fromstring(resp.content)
    assert root.find(f"{SRW}diagnostics") is None, resp.text[:500]
    count = root.findtext(f"{SRW}numberOfRecords")
    assert count is not None, resp.text[:500]
    return int(count), resp.text


def _readable(client: httpx.Client, cases: set[str]) -> dict[str, list[str]]:
    """For each record holding a canary of ``cases``: the canaries SRU serves."""
    wanted: dict[str, set[str]] = {}
    for canary in projection()["canaries"]:
        if canary["case"] in cases and canary["record"] in live_numbers():
            wanted.setdefault(canary["record"], set()).add(canary["token"])
    served: dict[str, list[str]] = {}
    for record, tokens in sorted(wanted.items()):
        count, text = by_number(client, live_numbers()[record])
        served[record] = sorted(tokens & set(TOKEN.findall(text))) if count else []
    return served


def test_zebra_serves_every_suppressed_record(qual_facts: dict[str, Any]) -> None:
    suppressed = projection()["records"]["suppressed"]
    assert suppressed
    with httpx.Client(timeout=30.0, follow_redirects=False) as client:
        found = {r: by_number(client, live_numbers()[r])[0] for r in suppressed}
        canaries = _readable(client, {"suppressed_record"})
    qual_facts["sru_suppressed_records_served"] = sum(1 for c in found.values() if c == 1)
    qual_facts["sru_suppressed_canaries_served"] = sum(len(t) for t in canaries.values())
    # The sentinel: should this fail, bug 42952 is fixed on this line and
    # I-41 must be revised (see the module docstring).
    assert found == dict.fromkeys(suppressed, 1)
    expected = {c["token"] for c in projection()["canaries"] if c["case"] == "suppressed_record"}
    assert {t for tokens in canaries.values() for t in tokens} == expected


def test_zebra_serves_every_non_public_item_note(qual_facts: dict[str, Any]) -> None:
    notes = [c for c in projection()["canaries"] if c["case"] == "item_nonpublic_note"]
    assert notes
    with httpx.Client(timeout=30.0, follow_redirects=False) as client:
        served = _readable(client, {"item_nonpublic_note"})
        # Facts only: the rest of what the OPAC hides.
        for case in ("opac_hidden_subfield", "hidden_item"):
            qual_facts[f"sru_{case}_canaries_served"] = sum(
                len(t) for t in _readable(client, {case}).values()
            )
    qual_facts["sru_item_nonpublic_note_canaries_served"] = sum(len(t) for t in served.values())
    qual_facts["sru_item_nonpublic_note_field"] = projection()["item_nonpublic_note"]
    # The sentinel (see the module docstring).
    assert {t for tokens in served.values() for t in tokens} == {c["token"] for c in notes}


def test_the_registry_reads_koha_through_oai_pmh_only() -> None:
    koha = load_registry().get("koha")
    assert koha is not None
    assert [i.protocol for i in koha.interfaces] == ["oai_pmh"]
    assert not [f for f in koha.formats if "SRU" in f.upper()]
    assert "42952" in (koha.source_configuration or "")
