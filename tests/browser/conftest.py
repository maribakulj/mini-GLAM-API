"""Browser harness: Chromium driven by Playwright against a real uvicorn (L6-a, I-9).

Every test here carries the ``browser`` marker and talks to the
application the way an operator's browser does: ``tests/_uvicorn.py``
starts ``uvicorn app.main:app`` in a subprocess, never ``TestClient``.

Without Playwright or without a Chromium it can launch, the tests are
skipped, not failed, unless ``SILENE_TEST_BROWSER=required`` (the CI
``browser`` job), where a missing browser is an error.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from app.config.models import AppConfig
from tests._uvicorn import running_app
from tests.browser._harness import new_context, seed_backup, seed_wizard_draft

REQUIRED_ENV = "SILENE_TEST_BROWSER"

# Playwright's sync API keeps its event loop current in the thread while
# it is started: an asyncio test run after it in the same process (an
# xdist worker of the default suite) fails with "cannot be called from a
# running event loop". The browser, the server and the contexts therefore
# live for one module, never for the whole session.


def _unavailable(reason: str) -> None:
    if os.environ.get(REQUIRED_ENV) == "required":
        pytest.fail(f"{REQUIRED_ENV}=required but {reason}", pytrace=False)
    pytest.skip(reason)


@pytest.fixture(scope="module")
def chromium() -> Iterator[Any]:
    """A headless Chromium, or a skip saying why there is none."""
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        _unavailable("playwright is not installed (pip install -e '.[dev]')")
    manager = sync_playwright().start()
    try:
        try:
            browser = manager.chromium.launch()
        except Error as exc:
            first = (exc.message or str(exc)).strip().splitlines()[0]
            _unavailable(f"no Chromium for Playwright ({first}); playwright install chromium")
        yield browser
        browser.close()
    finally:
        manager.stop()


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory, chromium: Any) -> Iterator[str]:
    """``http://127.0.0.1:<port>`` of a fresh install served by uvicorn."""
    home = tmp_path_factory.mktemp("browser-home")
    with running_app(AppConfig(), home) as port:
        seed_wizard_draft(home)
        seed_backup(home)
        yield f"http://127.0.0.1:{port}"


@pytest.fixture(scope="module")
def contexts(chromium: Any, server: str) -> Iterator[Callable[[str, bool], Any]]:
    """``contexts(lang, signed_in)``: one browser context per pair, reused."""
    made: dict[tuple[str, bool], Any] = {}

    def get(lang: str, signed_in: bool) -> Any:
        key = (lang, signed_in)
        if key not in made:
            made[key] = new_context(chromium, server, lang, signed_in=signed_in)
        return made[key]

    yield get
    for context in made.values():
        context.close()


@pytest.fixture
def page_for(
    contexts: Callable[[str, bool], Any],
) -> Iterator[Callable[[str, bool], Any]]:
    """``page_for(lang, signed_in)``: a new tab, closed after the test."""
    opened: list[Any] = []

    def make(lang: str, signed_in: bool = True) -> Any:
        page = contexts(lang, signed_in).new_page()
        opened.append(page)
        return page

    yield make
    for page in opened:
        page.close()
