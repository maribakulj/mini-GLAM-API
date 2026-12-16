"""The independent review of lot L5: the fixes that span several profiles.

* detection reads untrusted XML through defusedxml, the cut ``ListRecords``
  page included: no DTD entity is expanded, no external entity resolved,
  whatever the body (finding 7);
* the qualification workflow reads each report it writes: a step that
  qualified nothing (every test skipped) is red (finding 4).

The fixes of one profile are tested with it (``test_v1_l5a_sru.py``,
``test_v1_l5d_koha.py``, ``test_v1_l5g_atom.py``,
``test_v1_l5i_collectiveaccess.py``).
"""

from __future__ import annotations

import html
import time
from pathlib import Path

from app.connectors import detection
from app.connectors.detection import (
    Response,
    detect_oai,
    detect_sru,
    locate_atom_description,
)

ROOT = Path(__file__).resolve().parents[2]
ATOM = ROOT / "tests" / "fixtures" / "atom-2.10.2"

# ---------------------------------------------------------------------------
# Detection parses untrusted XML safely (finding 7)
# ---------------------------------------------------------------------------

_IDENTIFY = (
    '<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
    "<responseDate>2026-12-16T10:00:00Z</responseDate>"
    '<request verb="Identify">http://example.org/;oai</request>'
    "<Identify><repositoryName>r</repositoryName><protocolVersion>{version}</protocolVersion>"
    "</Identify></OAI-PMH>"
)
# Ten levels of ten: 10^10 characters once expanded.
_LAUGHS = '<!DOCTYPE OAI-PMH [<!ENTITY l0 "ha">' + "".join(
    f'<!ENTITY l{i} "{("&l" + str(i - 1) + ";") * 10}">' for i in range(1, 11)
)
_BOMB = _LAUGHS + "]>"
_EXTERNAL = '<!DOCTYPE OAI-PMH [<!ENTITY x SYSTEM "file:///etc/hostname">]>'
_INTERNAL = '<!DOCTYPE OAI-PMH [<!ENTITY v "2.0">]>'


def _resp(text: str) -> Response:
    return Response(200, {}, text.encode())


def test_an_identify_is_still_recognised() -> None:
    assert detect_oai(_resp(_IDENTIFY.format(version="2.0"))) is not None


def test_an_entity_is_never_expanded_in_an_answer() -> None:
    # The standard library expands a small internal entity: "2.0" would be
    # read from the DTD and the answer recognised. defusedxml refuses it.
    assert detect_oai(_resp(_INTERNAL + _IDENTIFY.format(version="&v;"))) is None
    started = time.monotonic()
    assert detect_oai(_resp(_BOMB + _IDENTIFY.format(version="&l10;"))) is None
    assert detect_oai(_resp(_EXTERNAL + _IDENTIFY.format(version="&x;"))) is None
    assert time.monotonic() - started < 2.0


def _explain(zeerex: str) -> str:
    return (
        '<srw:explainResponse xmlns:srw="http://www.loc.gov/zing/srw/">'
        "<srw:version>1.2</srw:version><srw:record>"
        "<srw:recordSchema>http://explain.z3950.org/dtd/2.0/</srw:recordSchema>"
        "<srw:recordPacking>string</srw:recordPacking>"
        f"<srw:recordData>{html.escape(zeerex)}</srw:recordData>"
        "</srw:record></srw:explainResponse>"
    )


_ZEEREX = (
    '<explain xmlns="http://explain.z3950.org/dtd/2.0/">'
    "<serverInfo><host>{host}</host><port>210</port></serverInfo></explain>"
)


def test_an_explain_packed_as_a_string_is_parsed_safely() -> None:
    found = detect_sru(_resp(_explain(_ZEEREX.format(host="h"))))
    assert found is not None and found.version == "1.2"
    for dtd, ref in (
        ('<!DOCTYPE explain [<!ENTITY h "h">]>', "&h;"),
        (_LAUGHS.replace("OAI-PMH", "explain") + "]>", "&l10;"),
        ('<!DOCTYPE explain [<!ENTITY x SYSTEM "file:///etc/hostname">]>', "&x;"),
    ):
        assert detect_sru(_resp(_explain(dtd + _ZEEREX.format(host=ref)))) is None


def test_a_cut_page_is_read_safely() -> None:
    page = (ATOM / "oai-list-records-oai_dc-col-a-page1.xml").read_text(encoding="utf-8")
    assert locate_atom_description(_resp(page)) is not None
    assert len(detection._complete_records(page.encode())) == 50
    # The declaration goes after the XML declaration, before the root.
    head, rest = page.split("?>", 1)
    for dtd, ref in ((_INTERNAL, "&v;"), (_BOMB, "&l10;"), (_EXTERNAL, "&x;")):
        hostile = head + "?>" + dtd + rest.replace("<dc:title>", "<dc:title>" + ref, 1)
        started = time.monotonic()
        assert detection._complete_records(hostile.encode()) == []
        assert locate_atom_description(_resp(hostile)) is None
        assert time.monotonic() - started < 2.0
    # Cut short, as the probe's body cap leaves it: what is whole is read.
    assert 0 < len(detection._complete_records(page.encode()[: len(page) // 2])) < 50
