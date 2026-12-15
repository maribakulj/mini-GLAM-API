"""The dashboard in a browser, in each of its states, in French and in English (L6-d).

axe (no ``serious`` or ``critical`` violation) and the keyboard walk
(visible focus, no trap) on the dashboard:

* level C measured on the source: the expert acknowledgement form, in the
  Security zone, reached by "check the source now" on a stand-in engine;
* level C acknowledged through that form: the withdraw button;
* suspended by Silene, with an acknowledgement and no backup: the resume
  form, incidents;
* the fresh installation is in the L6-a suites (``SIGNED_IN_PAGES``), and
  the published mirror at the end of the Omeka S assistant
  (``test_l6a_axe.py``).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from app.config.models import AppConfig
from tests._uvicorn import running_app
from tests.browser._axe import blocking, describe, run_axe, write_report
from tests.browser._engine import INDEX, fake_engine
from tests.browser._harness import LANGS, new_context
from tests.browser._keyboard import walk

pytestmark = pytest.mark.browser

VISIBILITY = {
    "strategy": "verified_public_surface",
    "evidence": "a stand-in index holding public records only",
}


def _check(page: Any, name: str) -> None:
    result = run_axe(page)
    write_report(name, result)
    found = blocking(result)
    assert not found, f"{name}:\n{describe(found)}"
    page.reload()
    walk(page, name)


def _level(page: Any, indicator: str) -> str | None:
    found: str | None = page.get_attribute(f"#ind-{indicator.replace('.', '-')}", "data-level")
    return found


@pytest.fixture(scope="module")
def engine() -> Iterator[str]:
    with fake_engine() as url:
        yield url


@pytest.fixture(scope="module")
def level_c_server(
    chromium: Any, engine: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    config = AppConfig.model_validate(
        {
            "backend": {"type": "elasticsearch", "url": engine, "index": INDEX},
            "publication": {"scope": {"visibility": VISIBILITY}},
        }
    )
    with running_app(config, tmp_path_factory.mktemp("dashboard-c")) as port:
        yield f"http://127.0.0.1:{port}"


@pytest.mark.parametrize("lang", LANGS)
def test_level_c_then_its_acknowledgement(chromium: Any, level_c_server: str, lang: str) -> None:
    context = new_context(chromium, level_c_server, lang, signed_in=True)
    try:
        page = context.new_page()
        page.goto(f"{level_c_server}/admin/ui")
        assert page.get_attribute("html", "lang") == lang
        assert _level(page, "source.connection") == "ok"
        page.click("#zone-source form[action$='/support-level/check'] button")
        page.wait_for_selector("form#level-c textarea")
        assert _level(page, "source.level") == "conseil"
        assert _level(page, "security.level_c") == "conseil"
        _check(page, f"{lang}/admin/ui#level-c-form")

        page.fill("#level-c-reason", "Tested on a copy of the index first")
        page.check("#level-c-confirm")
        page.click("form#level-c button[type=submit]")
        page.wait_for_selector("form#level-c[action$='/withdraw']")
        assert page.locator(".success").count() == 1
        _check(page, f"{lang}/admin/ui#level-c-acknowledged")

        # Back to the first state, for the other language.
        page.click("form#level-c button[type=submit]")
        page.wait_for_selector("form#level-c textarea")
    finally:
        context.close()


@pytest.fixture(scope="module")
def suspended_server(
    chromium: Any, engine: str, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[str]:
    config = AppConfig.model_validate(
        {
            "backend": {"type": "elasticsearch", "url": engine, "index": INDEX},
            "publication": {
                "status": "suspended",
                "resume_status": "private",
                "suspension_reason": "Support level D: access to the source is refused",
                "scope": {"visibility": VISIBILITY},
                "level_override": {
                    "reason": "Tested on a copy of the index first",
                    "acknowledged_at": "2026-12-01T09:00:00+00:00",
                },
            },
        }
    )
    with running_app(config, tmp_path_factory.mktemp("dashboard-suspended")) as port:
        yield f"http://127.0.0.1:{port}"


@pytest.mark.parametrize("lang", LANGS)
def test_suspended_by_silene_without_a_backup(
    chromium: Any, suspended_server: str, lang: str
) -> None:
    context = new_context(chromium, suspended_server, lang, signed_in=True)
    try:
        page = context.new_page()
        page.goto(f"{suspended_server}/admin/ui")
        assert _level(page, "publication.status") == "incident"
        assert _level(page, "maintenance.backup") == "incident"
        assert _level(page, "security.level_c") == "conseil"
        assert page.locator("form[action$='/publication/resume']").count() == 1
        assert page.locator("form#level-c[action$='/withdraw']").count() == 1
        _check(page, f"{lang}/admin/ui#suspended")
    finally:
        context.close()
