"""Lot L8-c: the guides, in French and in English (spec V1 §14, §18).

Spec V1 §14 asks for a ten-minute guide, troubleshooting, a glossary,
compatibility, a privacy policy, security, migration and recovery, and
§18 lists "guides FR/EN" among the deliverables. The guides live in
``docs/guide/en`` and ``docs/guide/fr``; what can be kept in step by a
machine is:

* the same pages in both languages, with the same structure of
  headings, and the French one is not the English one;
* every relative link resolves, anchors included;
* the error catalogue and the glossary are generated from the console's
  catalogue (``python -m app.admin_ui.messages.catalogue_doc --check``),
  and every error code of ``app/`` is in both;
* the index, README and INSTALL lead to them.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import pytest

from app.admin_ui.messages import catalogue_doc
from tests.security.test_v1_l6e_i18n import JOB_CODES, _scan_codes

ROOT = Path(__file__).resolve().parents[2]
GUIDE = ROOT / "docs" / "guide"
LANGUAGES = ("en", "fr")
PAGES = (
    "quickstart.md",
    "operations.md",
    "api.md",
    "compatibility.md",
    "troubleshooting.md",
    "privacy.md",
    "glossary.md",
    "errors.md",
)
GENERATED = ("errors.md", "glossary.md")

_HEADING = re.compile(r"^(#{1,6}) +(.+?) *$", re.M)
_FENCE = re.compile(r"^```.*?^```", re.M | re.S)
_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def _text(path: Path) -> str:
    # Headings and links inside code blocks are not the page's.
    return _FENCE.sub("", path.read_text(encoding="utf-8"))


def _levels(path: Path) -> list[int]:
    return [len(m.group(1)) for m in _HEADING.finditer(_text(path))]


def _slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = re.sub(r"[`*_]|\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    text = unicodedata.normalize("NFC", text)
    text = "".join(c for c in text if c.isalnum() or c in " -_")
    return text.replace(" ", "-")


def _anchors(path: Path) -> set[str]:
    return {_slug(m.group(2)) for m in _HEADING.finditer(_text(path))}


def _guide_files() -> list[Path]:
    return sorted(GUIDE.rglob("*.md"))


def test_both_languages_hold_exactly_the_listed_pages() -> None:
    # Review finding F8: a page added in one language, or not listed in
    # PAGES, escaped every check of this module.
    en = {p.name for p in (GUIDE / "en").glob("*.md")}
    fr = {p.name for p in (GUIDE / "fr").glob("*.md")}
    assert en == fr == set(PAGES), (en ^ set(PAGES), fr ^ set(PAGES))


@pytest.mark.parametrize("page", PAGES)
def test_every_page_exists_in_both_languages_with_the_same_structure(page: str) -> None:
    en, fr = GUIDE / "en" / page, GUIDE / "fr" / page
    assert en.is_file() and fr.is_file(), page
    assert _levels(en) == _levels(fr), page
    assert _levels(en)[0] == 1, page
    assert en.read_text(encoding="utf-8") != fr.read_text(encoding="utf-8"), page


@pytest.mark.parametrize("page", [p for p in PAGES if p not in GENERATED])
def test_the_french_page_is_in_french_and_the_english_one_in_english(page: str) -> None:
    def ratio(text: str, words: set[str]) -> float:
        tokens = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", text.lower())
        return sum(1 for t in tokens if t in words) / max(1, len(tokens))

    french = {"le", "la", "les", "des", "du", "une", "est", "pour", "dans", "qui", "et"}
    english = {"the", "of", "to", "and", "is", "for", "in", "that", "with", "a"}
    fr = _text(GUIDE / "fr" / page)
    en = _text(GUIDE / "en" / page)
    assert ratio(fr, french) > ratio(fr, english), page
    assert ratio(en, english) > ratio(en, french), page


def test_every_relative_link_of_the_guides_resolves() -> None:
    broken = []
    for source in [*_guide_files(), ROOT / "README.md", ROOT / "INSTALL.md"]:
        for target in _LINK.findall(_text(source)):
            if re.match(r"[a-z][a-z0-9+.-]*:", target):
                continue  # http:, https:, mailto:
            path_part, _, anchor = target.partition("#")
            resolved = (source.parent / path_part).resolve() if path_part else source
            if not resolved.exists():
                broken.append(f"{source.relative_to(ROOT)} -> {target}")
                continue
            if anchor and resolved.suffix == ".md" and GUIDE in resolved.parents:
                if anchor not in _anchors(resolved):
                    broken.append(f"{source.relative_to(ROOT)} -> {target} (anchor)")
    assert not broken, broken


def test_the_generated_pages_match_the_console_catalogue() -> None:
    assert catalogue_doc.main(["--check"]) == 0


def test_every_error_code_of_the_application_is_documented_in_both_languages() -> None:
    codes, _ = _scan_codes()
    codes |= JOB_CODES
    assert len(codes) > 90
    for lang in LANGUAGES:
        page = (GUIDE / lang / "errors.md").read_text(encoding="utf-8")
        listed = set(re.findall(r"^\| `([a-z0-9_]+)`", page, re.M))
        missing = sorted(codes - listed)
        assert not missing, (lang, missing)


def test_both_glossaries_hold_every_term_of_the_help_pages() -> None:
    from app.admin_ui.messages import console

    for lang, catalogue in (("en", console.EN), ("fr", console.FR)):
        page = (GUIDE / lang / "glossary.md").read_text(encoding="utf-8")
        terms = [v for k, v in catalogue.items() if ".term." in k and k.startswith("help.")]
        assert len(terms) >= 15
        for term in terms:
            assert f"**{term}**" in page, (lang, term)


def test_the_index_readme_and_install_lead_to_every_page() -> None:
    index = (GUIDE / "README.md").read_text(encoding="utf-8")
    for lang in LANGUAGES:
        for page in PAGES:
            assert f"({lang}/{page})" in index, (lang, page)
    for top in ("README.md", "INSTALL.md"):
        text = (ROOT / top).read_text(encoding="utf-8")
        assert "docs/guide/README.md" in text, top
