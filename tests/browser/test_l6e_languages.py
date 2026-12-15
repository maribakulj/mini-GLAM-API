"""Each page in one language shows nothing of the other (lot L6-e, spec V1 §5.1).

In a real browser, signed in or not, every admin page in French shows no
text of the English catalogue, and in English none of the French one:
the visible text (``innerText``) and the visible attributes
(``placeholder``, ``title``, ``aria-label``, ``alt``), outside the
elements that declare another language themselves (``lang="en"`` on the
language switch, on the English detail of an error in expert mode).

"As far as sensible": a catalogue value counts when it is a phrase of
its own language (two words at least, twelve characters, no field), and
is not also a text of the page's language (a proper name, a format).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

import pytest

from app.i18n import EN, FR
from tests.browser._harness import LANGS, SIGNED_IN_PAGES, SIGNED_OUT_PAGES

pytestmark = pytest.mark.browser

CATALOGUES = {"en": EN, "fr": FR}

# The page's text in its own language: elements that declare another
# language (and code) are left out.
_VISIBLE_TEXT = """(lang) => {
  const body = document.body.cloneNode(true);
  body.querySelectorAll('script, style, code').forEach((e) => e.remove());
  body.querySelectorAll('[lang]').forEach((e) => {
    if (e.getAttribute('lang') !== lang) e.remove();
  });
  const names = ['placeholder', 'title', 'aria-label', 'alt'];
  const attributes = [];
  body.querySelectorAll('*').forEach((e) => {
    names.forEach((n) => { if (e.getAttribute(n)) attributes.push(e.getAttribute(n)); });
  });
  document.body.append(body);
  body.style.position = 'absolute';
  const text = body.innerText;
  body.remove();
  return (text + ' ' + attributes.join(' ')).replace(/\\s+/g, ' ');
}"""


def _foreign_phrases(lang: str) -> list[str]:
    """Values of the other catalogue that cannot be a text of ``lang``."""
    own, other = CATALOGUES[lang], CATALOGUES["fr" if lang == "en" else "en"]
    own_values = set(own.values())
    return sorted(
        {
            value
            for key, value in other.items()
            if value != own.get(key)
            and value not in own_values
            and "{" not in value
            and " " in value.strip()
            and len(value) >= 12
        }
    )


# Words that only English sentences use: a French page showing one has
# a text that skipped the catalogue (hard-coded, or an API message).
_ENGLISH_WORDS = re.compile(r"\b(the|your|this|with|could|should|please|click|failed)\b", re.I)


def _check(page: Any, lang: str, name: str) -> None:
    text = " " + page.evaluate(_VISIBLE_TEXT, lang) + " "
    found = [phrase for phrase in _foreign_phrases(lang) if phrase in text]
    if lang == "fr":
        found += sorted(set(_ENGLISH_WORDS.findall(text)))
    assert not found, f"{name}: {found[:5]}"


def test_the_check_sees_a_foreign_phrase() -> None:
    assert "Save the configuration" in _foreign_phrases("fr")
    assert "Enregistrer la configuration" in _foreign_phrases("en")
    assert _ENGLISH_WORDS.search("Backend check failed")
    assert not _ENGLISH_WORDS.search("Vérifier la source, puis cliquer")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("path", SIGNED_IN_PAGES)
def test_a_signed_in_page_shows_only_its_language(
    page_for: Callable[..., Any], server: str, lang: str, path: str
) -> None:
    page = page_for(lang)
    response = page.goto(f"{server}{path}")
    assert response is not None and response.status == 200, path
    assert page.get_attribute("html", "lang") == lang
    _check(page, lang, f"{lang}{path}")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(("path", "status"), SIGNED_OUT_PAGES)
def test_a_signed_out_page_shows_only_its_language(
    page_for: Callable[..., Any], server: str, lang: str, path: str, status: int
) -> None:
    page = page_for(lang, signed_in=False)
    response = page.goto(f"{server}{path}")
    assert response is not None and response.status == status, path
    _check(page, lang, f"{lang}{path}")


@pytest.mark.parametrize("lang", LANGS)
def test_the_public_home_pages_show_only_their_language(
    page_for: Callable[..., Any], server: str, lang: str
) -> None:
    page = page_for(lang, signed_in=False)
    for path in ("/", "/about"):
        response = page.goto(f"{server}{path}")
        assert response is not None and response.status == 200, path
        _check(page, lang, f"{lang}{path}")
