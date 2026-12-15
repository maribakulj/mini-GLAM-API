"""axe on every admin page, signed in or not, in French and in English (L6-a, I-9).

Rules tagged ``wcag2a``, ``wcag2aa``, ``wcag21aa`` and ``wcag22aa``: a
``serious`` or ``critical`` violation fails the page; the others are
written to the report (``SILENE_AXE_REPORT_DIR``, the CI artifact).

The screens of the simple assistant that need a source (collections,
records, copy, access, verification, go-live) are reached by going
through it, in ``tests/browser/test_l6f_assistant.py`` (lot L6-f).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from tests.browser._axe import blocking, describe, run_axe, write_report
from tests.browser._harness import LANGS, SIGNED_IN_PAGES, SIGNED_OUT_PAGES

pytestmark = pytest.mark.browser


def _violations(page: Any, name: str) -> list[dict[str, Any]]:
    result = run_axe(page)
    write_report(name, result)
    return blocking(result)


def _check(page: Any, name: str) -> None:
    found = _violations(page, name)
    assert not found, f"{name}:\n{describe(found)}"


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("path", SIGNED_IN_PAGES)
def test_signed_in_page_has_no_serious_violation(
    page_for: Callable[..., Any], server: str, lang: str, path: str
) -> None:
    page = page_for(lang)
    response = page.goto(server + path)
    assert response is not None and response.status == 200, path
    assert page.url == server + path, "redirected: the session or the draft was lost"
    assert page.get_attribute("html", "lang") == lang
    _check(page, f"{lang}{path}")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize(("path", "status"), SIGNED_OUT_PAGES)
def test_signed_out_page_has_no_serious_violation(
    page_for: Callable[..., Any], server: str, lang: str, path: str, status: int
) -> None:
    page = page_for(lang, signed_in=False)
    response = page.goto(server + path)
    assert response is not None and response.status == status, path
    assert page.get_attribute("html", "lang") == lang
    _check(page, f"{lang}{path}")


@pytest.mark.parametrize("lang", LANGS)
def test_the_error_page_has_no_serious_violation(
    page_for: Callable[..., Any], server: str, lang: str
) -> None:
    """A form sent without its CSRF token: the error page (403)."""
    page = page_for(lang)
    page.goto(server + "/admin/ui/keys")
    with page.expect_navigation():
        page.evaluate(
            """() => {
              const form = document.createElement('form');
              form.method = 'post';
              form.action = '/admin/ui/setup/start';
              document.body.append(form);
              form.submit();
            }"""
        )
    assert "/admin/ui/setup/start" in page.url
    assert page.get_attribute("html", "lang") == lang
    _check(page, f"{lang}/admin/ui/setup/start-csrf-refused")
