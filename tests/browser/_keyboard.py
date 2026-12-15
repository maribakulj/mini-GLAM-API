"""Keyboard checks shared by the browser tests (lots L6-a, L6-d, decision I-9).

* every element Tab reaches shows a focus outline of non-zero width;
* no trap: Tab goes through every focusable element of the page in
  document order and leaves the page after the last one, and Shift+Tab
  walks back to the first.
"""

from __future__ import annotations

from typing import Any

# Numbers what Tab should reach, in document order (``data-kb``), and
# returns how many. A radio group is one stop: its checked button, or
# its first one when none is checked.
TAG = """() => {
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
FOCUSED = """() => {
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


def tab(page: Any, key: str = "Tab") -> dict[str, Any] | None:
    page.keyboard.press(key)
    focused: dict[str, Any] | None = page.evaluate(FOCUSED)
    return focused


def assert_outlined(focused: dict[str, Any], where: str) -> None:
    assert focused["visible"], (where, focused)
    assert focused["outlineStyle"] != "none", (where, focused)
    assert focused["outlineWidth"] > 0, (where, focused)


def walk(page: Any, where: str) -> int:
    """Tab through the whole page, then Shift+Tab back; returns the stop count.

    The page is freshly loaded (the focus on the document): Tab starts at
    its first element.
    """
    count: int = page.evaluate(TAG)
    assert count > 0, where
    seen: list[int] = []
    left = False
    for _ in range(count + 1):
        focused = tab(page)
        if focused is None or focused["kb"] is None:
            # Past the last element: the focus left the page content.
            left = True
            break
        assert_outlined(focused, f"{where} #{focused['kb']}")
        seen.append(focused["kb"])
    assert seen == list(range(count)), f"{where}: tab order {seen}, expected 0..{count - 1}"
    assert left, f"{where}: the focus never left the page after its last element"
    page.locator(f"[data-kb='{count - 1}']").focus()
    back = [count - 1]
    for _ in range(count - 1):
        focused = tab(page, "Shift+Tab")
        assert focused is not None and focused["kb"] is not None, where
        back.append(focused["kb"])
    assert back == list(range(count - 1, -1, -1)), f"{where}: shift+tab order {back}"
    return count
