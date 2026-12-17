"""The declared perimeter in a browser, in French and in English (decision I-60, L8-p).

A qualified name the server resolves to an internal address (here
loopback, through the ``names`` of ``running_app``) is the intranet case:

* the assistant asks once, before it sends anything to the source; the
  stand-in receives nothing until "Yes", then the source declared keeps
  ``address_scope: internal``;
* the dashboard of a live source behind such a name proposes the
  confirmation; once given, the active revision carries
  ``address_scope: internal`` and the source is read.

Each new screen passes axe (no serious or critical violation) and the
keyboard walk.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from app.config.models import AppConfig
from tests._replay import RecordedOai, serve
from tests._uvicorn import UVICORN_ADMIN_KEY, running_app
from tests.browser._axe import blocking, describe, run_axe, write_report
from tests.browser._engine import INDEX, fake_engine
from tests.browser._harness import LANGS, new_context
from tests.browser._keyboard import walk

pytestmark = pytest.mark.browser

# A qualified name: public by its name, internal by what it resolves to.
NAME = "catalogue.intranet-l8p.example"
VISIBILITY = {
    "strategy": "verified_public_surface",
    "evidence": "a stand-in index holding public records only",
}


def _check(page: Any, name: str) -> None:
    result = run_axe(page)
    write_report(name, result)
    found = blocking(result)
    assert not found, f"{name}:\n{describe(found)}"
    walk(page, name)


def _admin(base: str, path: str) -> Any:
    answer = httpx.get(
        f"{base}{path}", headers={"x-api-key": UVICORN_ADMIN_KEY}, timeout=10, trust_env=False
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.mark.parametrize("lang", LANGS)
def test_the_assistant_asks_once_before_any_request(
    chromium: Any, tmp_path_factory: pytest.TempPathFactory, lang: str
) -> None:
    home = tmp_path_factory.mktemp(f"perimeter-assistant-{lang}")
    with (
        serve(lambda origin: RecordedOai("/oai")) as (origin, source),
        running_app(AppConfig(), home, names={NAME: "127.0.0.1"}) as port,
    ):
        base = f"http://127.0.0.1:{port}"
        address = f"http://{NAME}:{origin.rsplit(':', 1)[1]}/oai"
        context = new_context(chromium, base, lang, signed_in=True)
        try:
            page = context.new_page()
            page.goto(f"{base}/admin/ui/setup")
            page.check("input[name=deployment][value=local]")
            page.click("form[action$='/setup/welcome'] button[type=submit]")
            page.wait_for_url(f"{base}/admin/ui/setup/connect")
            page.fill("#assistant-address-input", address)
            page.click("form[action$='/connect/detect'] button[type=submit]")
            page.wait_for_selector("#assistant-perimeter")
            assert source.requests == []  # nothing before the answer
            assert page.locator("#assistant-found").count() == 0
            _check(page, f"{lang}/assistant/perimeter-question")

            page.click("#assistant-perimeter button[type=submit]")
            page.wait_for_selector("#assistant-found")
            assert page.locator("#assistant-perimeter").count() == 0
            assert source.requests  # detection ran once answered
            page.check("form[action$='/connect/source'] input[name=acknowledge]")
            page.click("form[action$='/connect/source'] button[type=submit]")
            page.wait_for_url(re.compile(r".*/sources/\d+/collections$"))
        finally:
            context.close()
        (declared,) = _admin(base, "/admin/v1/imports")
        assert declared["url"] == address
        assert declared["address_scope"] == "internal"


@pytest.fixture(scope="module")
def engine_seen() -> Iterator[tuple[str, list[str]]]:
    seen: list[str] = []
    with fake_engine(seen) as url:
        yield url, seen


@pytest.mark.parametrize("lang", LANGS)
def test_the_dashboard_proposes_the_confirmation_then_records_it(
    chromium: Any,
    engine_seen: tuple[str, list[str]],
    tmp_path_factory: pytest.TempPathFactory,
    lang: str,
) -> None:
    engine, seen = engine_seen
    url = f"http://{NAME}:{engine.rsplit(':', 1)[1]}"
    config = AppConfig.model_validate(
        {
            "backend": {"type": "elasticsearch", "url": url, "index": INDEX},
            "publication": {"scope": {"visibility": VISIBILITY}},
        }
    )
    home = tmp_path_factory.mktemp(f"perimeter-dashboard-{lang}")
    with running_app(config, home, names={NAME: "127.0.0.1"}) as port:
        base = f"http://127.0.0.1:{port}"
        context = new_context(chromium, base, lang, signed_in=True)
        try:
            page = context.new_page()
            page.goto(f"{base}/admin/ui")
            page.wait_for_selector("form#confirm-internal")
            assert (
                page.get_attribute("#ind-source-connection", "data-message")
                == "source.connection.internal_not_confirmed"
            )
            assert seen == []  # the guard refused before any request
            _check(page, f"{lang}/admin/ui#confirm-internal")

            page.click("form#confirm-internal button[type=submit]")
            page.wait_for_selector("form#confirm-internal", state="detached")
            assert page.locator(".success").count() == 1
        finally:
            context.close()
        assert _admin(base, "/admin/v1/config")["backend"]["address_scope"] == "internal"
        # The live source is read once confirmed.
        for _ in range(50):
            if seen:
                break
            httpx.get(f"{base}/v1/readyz", timeout=10, trust_env=False)
        assert seen
    seen.clear()
