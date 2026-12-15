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

pytestmark = pytest.mark.browser

PAGES = (*SIGNED_IN_PAGES, "/admin/login")
NAVIGATION = (
    "/admin/ui",
    "/admin/ui/setup",
    "/admin/ui/config",
    "/admin/ui/config/history",
    "/admin/ui/maintenance",
    "/admin/ui/network",
    "/admin/ui/mapping",
    "/admin/ui/keys",
    "/admin/ui/imports",
    "/admin/ui/usage",
    "/admin/ui/help",
    "/admin/logout",
    "/admin/logout-everywhere",
)

# Numbers what Tab should reach, in document order (``data-kb``), and
# returns how many. A radio group is one stop: its checked button, or
# its first one when none is checked.
_TAG = """() => {
  const selector = 'a[href], button:not([disabled]), select:not([disabled]),'
    + ' textarea:not([disabled]), input:not([type=hidden]):not([disabled]),'
    + ' summary, [tabindex]:not([tabindex="-1"])';
  const groups = new Set();
  let n = 0;
  for (const el of document.querySelectorAll(selector)) {
    const style = getComputedStyle(el);
    const box = el.getBoundingClientRect();
    if (style.visibility === 'hidden' || (box.width === 0 && box.height === 0)) continue;
    if (el.type === 'radio' && el.name) {
      if (groups.has(el.name)) continue;
      const all = [...document.querySelectorAll(`input[type=radio][name="${el.name}"]`)];
      groups.add(el.name);
      (all.find((r) => r.checked) || all[0]).dataset.kb = String(n++);
      continue;
    }
    el.dataset.kb = String(n++);
  }
  return n;
}"""

# The focused element: its number, what it points to, and its outline.
_FOCUSED = """() => {
  const el = document.activeElement;
  if (!el || el === document.body || el === document.documentElement) return null;
  const style = getComputedStyle(el);
  const box = el.getBoundingClientRect();
  return {
    kb: el.dataset.kb === undefined ? null : Number(el.dataset.kb),
    id: el.id,
    tag: el.tagName.toLowerCase(),
    target: el.getAttribute('href') || (el.form ? el.form.getAttribute('action') : null),
    outlineStyle: style.outlineStyle,
    outlineWidth: parseFloat(style.outlineWidth),
    visible: box.width > 0 && box.height > 0 && box.bottom > 0 && box.right > 0,
  };
}"""


def _open(page_for: Callable[..., Any], server: str, lang: str, path: str) -> Any:
    page = page_for(lang, signed_in=path != "/admin/login")
    response = page.goto(server + path)
    assert response is not None and response.status == 200, path
    assert page.url == server + path, path
    return page


def _tab(page: Any, key: str = "Tab") -> dict[str, Any] | None:
    page.keyboard.press(key)
    focused: dict[str, Any] | None = page.evaluate(_FOCUSED)
    return focused


def _assert_outlined(focused: dict[str, Any], where: str) -> None:
    assert focused["visible"], (where, focused)
    assert focused["outlineStyle"] != "none", (where, focused)
    assert focused["outlineWidth"] > 0, (where, focused)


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
    page = _open(page_for, server, lang, path)
    count = page.evaluate(_TAG)
    assert count > 0
    seen: list[int] = []
    left = False
    for _ in range(count + 1):
        focused = _tab(page)
        if focused is None or focused["kb"] is None:
            # Past the last element: the focus left the page content.
            left = True
            break
        _assert_outlined(focused, f"{path} #{focused['kb']}")
        seen.append(focused["kb"])
    assert seen == list(range(count)), f"{path}: tab order {seen}, expected 0..{count - 1}"
    assert left, f"{path}: the focus never left the page after its last element"
    # And back: Shift+Tab from the last element walks to the skip link.
    page.locator(f"[data-kb='{count - 1}']").focus()
    back = [count - 1]
    for _ in range(count - 1):
        focused = _tab(page, "Shift+Tab")
        assert focused is not None and focused["kb"] is not None, path
        back.append(focused["kb"])
    assert back == list(range(count - 1, -1, -1)), f"{path}: shift+tab order {back}"
