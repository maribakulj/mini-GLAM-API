"""Lot L5-k: the negative corpus grows with the real applications' answers.

Every answer recorded from Koha 25.11.11 (MARC21 and UNIMARC), AtoM 2.10.2,
CollectiveAccess 2.0.12 and Zebra 2.2.7 by the qualification harnesses is
run through every detector. Each answer may only be recognised as what it
is: the protocol it speaks, and its own product where a profile declares a
signature for that answer. Nothing else may fire. In particular:

- no answer of one application names another product;
- CollectiveAccess, whose profile is C without a signature (I-45), and
  Zebra, a generic SRU server (I-40), are never named: the protocol only;
- Koha's SRU explain stays a protocol answer (I-41: SRU is not read from
  Koha); its OAI Identify names Koha only through the path-scoped
  detector judged on Koha's own path (I-43).

PMB 8.1.1.8 has no recorded answers here: its generic suite (lot L5-j0)
already asserts, on the live repository in CI, that detection names no
software (``tests/qualification/oai_generic``).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.connectors.detection import DETECTORS, Response, classify

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

APPLICATIONS = (
    "koha-25.11.11",
    "atom-2.10.2",
    "collectiveaccess-2.0.12",
    "sru/zebra-2.2.7",
)

#: ``answer -> {signature: (product, class)}``; every other answer, none.
RECOGNISED: dict[str, dict[str, tuple[str, str]]] = {
    **{
        f"koha-25.11.11/{flavour}/oai-identify.xml": {
            "oai_identify": ("oai-pmh", "protocol_recognized"),
            "koha_oai_identify": ("koha", "probable"),
        }
        for flavour in ("marc21", "unimarc")
    },
    **{
        f"koha-25.11.11/{flavour}/opac-main.html": {
            "koha_opac_assets": ("koha", "probable"),
        }
        for flavour in ("marc21", "unimarc")
    },
    **{
        f"koha-25.11.11/{flavour}/sru-explain-1.1.xml": {
            "sru_explain": ("sru", "protocol_recognized"),
        }
        for flavour in ("marc21", "unimarc")
    },
    "atom-2.10.2/ead-public.xml": {"atom_ead_version": ("atom", "probable")},
    "atom-2.10.2/oai-identify.xml": {
        "oai_identify": ("oai-pmh", "protocol_recognized"),
        "atom_oai_identify": ("atom", "probable"),
    },
    "collectiveaccess-2.0.12/oai-identify.xml": {
        "oai_identify": ("oai-pmh", "protocol_recognized"),
    },
    **{
        f"sru/zebra-2.2.7/{name}": {"sru_explain": ("sru", "protocol_recognized")}
        for name in ("explain-1.1.xml", "explain-1.2.xml", "explain-without-version.xml")
    },
}


def _answers() -> list[Path]:
    return sorted(
        path
        for app in APPLICATIONS
        for path in (FIXTURES / app).rglob("*")
        if path.is_file()
        and path.suffix in {".xml", ".json", ".html"}
        and path.name != "manifest.json"
    )


def _key(path: Path) -> str:
    return path.relative_to(FIXTURES).as_posix()


def test_the_corpus_holds_every_application_s_answers() -> None:
    answers = [_key(p) for p in _answers()]
    # Recorded answers, not a handful: GraphQL finds, OAI pages, errors,
    # diagnostics, the OPAC and the EAD export.
    assert len(answers) >= 100
    for app in APPLICATIONS:
        assert sum(a.startswith(app + "/") for a in answers) >= 7, app
    # Every recognised answer is still in the corpus: none is checked empty.
    assert set(RECOGNISED) <= set(answers)


@pytest.mark.parametrize("path", _answers(), ids=_key)
def test_an_application_s_answer_is_only_what_it_is(path: Path) -> None:
    resp = Response(200, {}, path.read_bytes())
    found = {
        signature: (finding.product, finding.detection_class)
        for signature in DETECTORS
        if (finding := classify(signature, resp)) is not None
    }
    assert found == RECOGNISED.get(_key(path), {})


def test_no_application_is_ever_confirmed_by_one_answer_alone() -> None:
    # ``confirmed`` needs the structure and a version read in another answer
    # of the same origin (I-43): a single recorded answer is at most probable.
    for path in _answers():
        resp = Response(200, {}, path.read_bytes())
        for signature in DETECTORS:
            finding = classify(signature, resp)
            if finding is not None and finding.product not in {"oai-pmh", "sru"}:
                assert finding.detection_class == "probable", (_key(path), signature)
