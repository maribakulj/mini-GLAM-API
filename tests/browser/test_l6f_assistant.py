"""The simple assistant in a real browser, three sources, two languages (lot L6-f).

A CSV file, an OAI-PMH repository replayed from ``tests/fixtures/oai_pmh``
(two sets, one ``deleted`` record) and an Omeka S 4.2.1 replayed from the
recordings of ``tests/fixtures/omeka_s/4.2.1``, each driven from screen 0
to the go-live by an operator's browser against a real uvicorn, in
French and in English. Every screen on the way, the support sheet
included, passes axe (no serious or critical violation), the keyboard
walk (every control reached in order, the focus visible, no trap), shows
only its own language and none of the technical words of the expert
mode. The run ends with a call to the public API that answers the
record published.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.admin_ui.modes import BANNED_SIMPLE_WORDS
from app.config.models import AppConfig
from tests._replay import RecordedOai, RecordedOmeka, serve
from tests._uvicorn import running_app
from tests.browser._axe import blocking, describe, run_axe, write_report
from tests.browser._harness import LANGS, new_context
from tests.browser._keyboard import walk
from tests.browser.test_l6e_languages import _VISIBLE_TEXT, _check as check_language

pytestmark = pytest.mark.browser

BANNED = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in BANNED_SIMPLE_WORDS) + r")\b", re.IGNORECASE
)
CSV = (
    "id,title,creator,description,date\n"
    "csv-1,Vue du port,Nadar,Une vue du port de Valbrume,1850\n"
    "csv-2,Carte marine,Anonyme,Une carte du littoral,1750\n"
)
# (source, collection to tick, a record it publishes, its title)
PATHS = {
    "csv": ("file", "csv-1", "Vue du port"),
    "oai": ("set-photos", "vb-0001", "Vue du port de Valbrume"),
    "omeka": ("set-1", "7", None),
}


class Screens:
    """Each screen checked once: axe, keyboard, language, simple words."""

    def __init__(self, page: Any, lang: str, run: str) -> None:
        self.page = page
        self.lang = lang
        self.run = run
        self.axe: dict[str, list[dict[str, Any]]] = {}

    def check(self, name: str) -> None:
        where = f"{self.lang}/assistant/{self.run}/{name}"
        assert self.page.get_attribute("html", "lang") == self.lang, where
        result = run_axe(self.page)
        write_report(where, result)
        self.axe[name] = blocking(result)
        check_language(self.page, self.lang, where)
        text = self.page.evaluate(_VISIBLE_TEXT, self.lang)
        assert not BANNED.search(text), (where, BANNED.search(text))
        assert self.page.locator("#expert-banner").count() == 0, where
        # Every screen is reached by a navigation: the focus is on the
        # document, where the keyboard walk starts.
        walk(self.page, where)


def _submit(page: Any, action: str) -> None:
    page.click(f"form[action$='{action}'] button[type=submit]")


def _drive(screens: Screens, base: str, kind: str, address: str | None, tmp: Path) -> str:
    """Screens 0 to 6 for one source; the public address of the record published."""
    page = screens.page
    collection, record, _title = PATHS[kind]
    page.goto(f"{base}/admin/ui/setup")
    screens.check("welcome")
    page.check("input[name=deployment][value=local]")
    _submit(page, "/setup/welcome")
    page.wait_for_url(f"{base}/admin/ui/setup/connect")
    screens.check("connect")

    # An address nothing recognises: the support sheet, never a failure.
    page.fill("#assistant-address-input", f"{base.rsplit(':', 1)[0]}:{_unused_port()}/nothing")
    _submit(page, "/connect/detect")
    page.wait_for_selector("#assistant-found")
    page.click("a[href$='/support-sheet']")
    page.wait_for_url(f"{base}/admin/ui/setup/support-sheet")
    screens.check("support-sheet")
    page.goto(f"{base}/admin/ui/setup/connect")

    if kind == "csv":
        csv = tmp / "collection.csv"
        csv.write_text(CSV, encoding="utf-8")
        page.select_option("#assistant-file-format", "csv")
        page.set_input_files("#assistant-file-input", str(csv))
        page.check("form[action$='/connect/file'] input[name=acknowledge]")
        _submit(page, "/connect/file")
    else:
        assert address is not None
        page.fill("#assistant-address-input", address)
        _submit(page, "/connect/detect")
        page.wait_for_selector("#assistant-found")
        screens.check(f"detected-{kind}")
        if kind == "oai":
            page.check("form[action$='/connect/source'] input[name=acknowledge]")
        _submit(page, "/connect/source")
    page.wait_for_url(re.compile(r".*/sources/\d+/collections$"))
    screens.check("collections")
    sources = page.url.rsplit("/", 1)[0]

    page.check(f"input[name=collection][value='{collection}']")
    _submit(page, "/collections")
    page.wait_for_url(f"{sources}/records")
    screens.check("records")
    for name in ("title", "creators"):
        page.check(f"input[name=show][value='{name}']")
    _submit(page, "/records")
    page.wait_for_url(f"{sources}/copy")
    # No automatic refresh (WCAG 2.2.1): the operator asks for the progress.
    for _ in range(150):
        if page.locator("a.button[href$='/publication']").count():
            break
        page.wait_for_timeout(200)
        page.goto(page.url)
    screens.check("copy")

    page.click("a.button[href$='/publication']")
    page.wait_for_url(f"{sources}/publication")
    screens.check("publication")
    page.check("input[name=access][value=public]")
    _submit(page, "/publication")
    page.wait_for_url(f"{sources}/verification")
    _submit(page, "/verification")
    page.wait_for_url(f"{sources}/verification")
    if page.locator("form[action$='/verification/accept']").count():
        screens.check("verification-warnings")
        _submit(page, "/verification/accept")
    else:
        screens.check("verification")
        page.click("a.button[href$='/service']")
    page.wait_for_url(f"{sources}/service")
    screens.check("service")
    _submit(page, "/service")
    page.wait_for_selector("#assistant-published")
    assert page.locator("#assistant-local").count() == 1  # §5.3: this computer only
    screens.check("published")

    # The dashboard of the published copy (lot L6-d): synchronised, served,
    # the suspend button.
    page.goto(f"{base}/admin/ui")
    assert page.get_attribute("#ind-sync-last_success", "data-level") == "ok"
    assert page.locator("form[action$='/publication/suspend']").count() == 1
    screens.check("dashboard")
    return f"{base}/v1/records/{record}"


def _unused_port() -> int:
    from tests._uvicorn import free_port

    return int(free_port())


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("kind", sorted(PATHS))
def test_the_assistant_publishes_each_kind_of_source(
    chromium: Any, tmp_path_factory: pytest.TempPathFactory, kind: str, lang: str
) -> None:
    home = tmp_path_factory.mktemp(f"assistant-{kind}-{lang}")
    makers = {
        "oai": lambda origin: RecordedOai("/oai"),
        "omeka": lambda origin: RecordedOmeka(f"{origin}/omeka", "4.2.1"),
        "csv": lambda origin: RecordedOai("/unused"),
    }
    with serve(makers[kind]) as (origin, _source), running_app(AppConfig(), home) as port:
        base = f"http://127.0.0.1:{port}"
        address = {"oai": f"{origin}/oai", "omeka": f"{origin}/omeka", "csv": None}[kind]
        context = new_context(chromium, base, lang, signed_in=True)
        try:
            screens = Screens(context.new_page(), lang, kind)
            record_url = _drive(screens, base, kind, address, home)
        finally:
            context.close()
        # The public API answers, anonymously, with the record published.
        answer = httpx.get(record_url, timeout=10, trust_env=False)
        assert answer.status_code == 200, answer.text
        _collection, record, title = PATHS[kind]
        assert answer.json()["id"] == record
        if title is not None:
            assert answer.json()["title"] == title
        assert "SILENECANARY" not in answer.text
    failing = {name: describe(found) for name, found in screens.axe.items() if found}
    assert not failing, failing
    expected = {
        "welcome",
        "connect",
        "support-sheet",
        "collections",
        "records",
        "copy",
        "publication",
        "service",
        "published",
        "dashboard",
    }
    assert expected <= set(screens.axe), sorted(screens.axe)
