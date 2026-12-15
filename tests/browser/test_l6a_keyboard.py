"""Keyboard use of the admin UI, scripted (lot L6-a, decision I-9).

* the first Tab reaches the skip link, visible, and Enter moves the
  focus to ``<main>``;
* the navigation is tabbed through in its reading order;
* every element Tab reaches shows a focus outline of non-zero width;
* no trap: Tab goes through every focusable element of the page in
  document order and leaves the page after the last one, and Shift+Tab
  walks back to the skip link.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.browser._harness import LANGS, SIGNED_IN_PAGES
from tests.browser._keyboard import assert_outlined as _assert_outlined, tab as _tab, walk

pytestmark = pytest.mark.browser

PAGES = (*SIGNED_IN_PAGES, "/admin/login")
NAVIGATION = (
    # Simple mode first ...
    "/admin/ui",
    "/admin/ui/setup",
    "/admin/ui/network",
    "/admin/ui/keys",
    "/admin/ui/maintenance",
    "/admin/ui/retire",
    "/admin/ui/help",
    # ... then the labelled expert group (L6-e) ...
    "/admin/ui/setup/backend",
    "/admin/ui/config",
    "/admin/ui/config/history",
    "/admin/ui/mapping",
    "/admin/ui/imports",
    "/admin/ui/usage",
    "/admin/ui/help/expert",
    # ... then the session.
    "/admin/logout",
    "/admin/logout-everywhere",
)


def _open(page_for: Callable[..., Any], server: str, lang: str, path: str) -> Any:
    page = page_for(lang, signed_in=path != "/admin/login")
    response = page.goto(server + path)
    assert response is not None and response.status == 200, path
    assert page.url == server + path, path
    return page


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("path", PAGES)
def test_the_first_tab_reaches_the_skip_link(
    page_for: Callable[..., Any], server: str, lang: str, path: str
) -> None:
    page = _open(page_for, server, lang, path)
    focused = _tab(page)
    assert focused is not None
    assert (focused["tag"], focused["target"]) == ("a", "#main"), focused
    _assert_outlined(focused, path)
    box = page.locator(".skip-link").bounding_box()
    assert box is not None and box["y"] >= 0, "the focused skip link is off screen"
    page.keyboard.press("Enter")
    assert page.evaluate("() => document.activeElement.id") == "main"
    assert page.evaluate("() => location.hash") == "#main"


@pytest.mark.parametrize("lang", LANGS)
def test_the_navigation_is_tabbed_in_reading_order(
    page_for: Callable[..., Any], server: str, lang: str
) -> None:
    page = _open(page_for, server, lang, "/admin/ui/keys")
    _tab(page)  # the skip link
    reached = []
    for _ in NAVIGATION:
        focused = _tab(page)
        assert focused is not None
        _assert_outlined(focused, str(focused["target"]))
        reached.append(focused["target"])
    assert tuple(reached) == NAVIGATION
    # Then the language switch, named in the other language.
    switch = _tab(page)
    other = "en" if lang == "fr" else "fr"
    assert switch is not None and switch["target"] == f"?lang={other}"


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("path", PAGES)
def test_tab_visits_everything_in_order_with_a_visible_focus_and_no_trap(
    page_for: Callable[..., Any], server: str, lang: str, path: str
) -> None:
    walk(_open(page_for, server, lang, path), path)
