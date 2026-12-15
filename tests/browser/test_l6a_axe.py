"""axe on every admin page, signed in or not, in French and in English (L6-a, I-9).

Rules tagged ``wcag2a``, ``wcag2aa``, ``wcag21aa`` and ``wcag22aa``: a
``serious`` or ``critical`` violation fails the page; the others are
written to the report (``SILENE_AXE_REPORT_DIR``, the CI artifact).

The pages of the Omeka S assistant that need a site (information to
show, copy, publication, published) are reached by going through it,
against a stand-in Omeka S on a real socket, with its own server.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from app.config.models import AppConfig
from tests._uvicorn import running_app
from tests.browser._axe import blocking, describe, run_axe, write_report
from tests.browser._harness import LANGS, SIGNED_IN_PAGES, SIGNED_OUT_PAGES, new_context
from tests.browser._keyboard import walk
from tests.browser._omeka import fake_omeka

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


@pytest.mark.parametrize("lang", LANGS)
def test_the_omeka_assistant_has_no_serious_violation(
    chromium: Any, tmp_path_factory: pytest.TempPathFactory, lang: str
) -> None:
    """Address, detection, information to show, copy, publication, published, dashboard."""
    home = tmp_path_factory.mktemp(f"omeka-{lang}")
    found: dict[str, list[dict[str, Any]]] = {}
    with fake_omeka() as site, running_app(AppConfig(), home) as port:
        base = f"http://127.0.0.1:{port}"
        context = new_context(chromium, base, lang, signed_in=True)
        try:
            page = context.new_page()
            prefix = f"{base}/admin/ui/setup/omeka"

            def check(step: str) -> None:
                assert page.get_attribute("html", "lang") == lang, step
                found[step] = _violations(page, f"{lang}/admin/ui/setup/omeka/{step}")

            page.goto(prefix)
            page.fill("#omeka-address", site)
            page.click("form[action$='/detect'] button[type=submit]")
            page.wait_for_selector("#omeka-detected")
            check("detected")

            page.click("form[action$='/connect'] button[type=submit]")
            page.wait_for_url(f"{prefix}/*/fields")
            check("fields")

            for name in ("title", "description", "creators"):
                page.check(f"input[name=show][value={name}]")
            page.click("form[action$='/fields'] button[type=submit]")
            page.wait_for_url(f"{prefix}/*/copy")
            check("copy")

            # No automatic refresh (WCAG 2.2.1): the operator asks for it.
            for _ in range(100):
                if page.locator("a.button[href$='/publish']").count():
                    break
                page.wait_for_timeout(200)
                page.goto(page.url)
            check("copy-done")

            page.click("a.button[href$='/publish']")
            page.wait_for_url(f"{prefix}/*/publish")
            check("publish")

            page.check("input[name=access][value=private]")
            page.click("form[action$='/publish'] button[type=submit]")
            page.wait_for_selector(".success")
            check("published")

            # The dashboard of the published mirror (lot L6-d): synchronised,
            # served privately, the suspend button; then the keyboard.
            page.goto(f"{base}/admin/ui")
            assert page.get_attribute("#ind-sync-last_success", "data-level") == "ok"
            assert page.locator("form[action$='/publication/suspend']").count() == 1
            found["dashboard"] = _violations(page, f"{lang}/admin/ui#mirror-published")
            page.reload()
            walk(page, f"{lang}/admin/ui#mirror-published")
        finally:
            context.close()
    failing = {step: describe(v) for step, v in found.items() if v}
    assert not failing, failing
    assert set(found) == {
        "detected",
        "fields",
        "copy",
        "copy-done",
        "publish",
        "published",
        "dashboard",
    }
