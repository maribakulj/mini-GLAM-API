"""The simple assistant against a real Omeka S, in a browser (lot L6-f, decision D-5).

Run by ``.github/workflows/qualification.yml`` on the instance it
installs (Omeka S 4.2.1 and 4.1.1, populated with ``silene-synthetic-v1``),
before the destructive tests; skipped anywhere else (no
``SILENE_QUAL_OMEKA_URL``). An operator's browser goes from screen 0 to
the go-live: detection confirms the version installed, every collection
listed is published, and the public API then answers searches with the
dataset's public records and none of its canaries.
"""

from __future__ import annotations

import re
from typing import Any

import httpx
import pytest

from app.config.models import AppConfig
from app.env import env_str
from tests._uvicorn import running_app
from tests.browser._axe import blocking, describe, run_axe, write_report
from tests.browser._harness import new_context

URL = env_str("QUAL_OMEKA_URL").rstrip("/")
VERSION = env_str("QUAL_OMEKA_VERSION")

pytestmark = [
    pytest.mark.browser,
    pytest.mark.qualification,
    pytest.mark.skipif(not URL, reason="needs an Omeka S instance (SILENE_QUAL_OMEKA_URL)"),
]


def _submit(page: Any, action: str) -> None:
    page.click(f"form[action$='{action}'] button[type=submit]")


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_the_assistant_publishes_a_real_omeka_s(
    chromium: Any, tmp_path_factory: pytest.TempPathFactory, lang: str
) -> None:
    home = tmp_path_factory.mktemp(f"qualification-assistant-{lang}")
    found: dict[str, list[dict[str, Any]]] = {}
    with running_app(AppConfig(), home) as port:
        base = f"http://127.0.0.1:{port}"
        context = new_context(chromium, base, lang, signed_in=True)
        try:
            page = context.new_page()

            def check(name: str) -> None:
                result = run_axe(page)
                write_report(f"{lang}/qualification/omeka-{VERSION}/{name}", result)
                found[name] = blocking(result)

            page.goto(f"{base}/admin/ui/setup")
            _submit(page, "/setup/welcome")
            page.wait_for_url(f"{base}/admin/ui/setup/connect")
            page.fill("#assistant-address-input", URL)
            _submit(page, "/connect/detect")
            page.wait_for_selector("#assistant-found")
            check("detected")
            assert VERSION and VERSION in page.inner_text("#assistant-found")
            _submit(page, "/connect/source")
            page.wait_for_url(re.compile(r".*/sources/\d+/collections$"), timeout=120_000)
            check("collections")
            sources = page.url.rsplit("/", 1)[0]
            boxes = page.locator("input[name=collection]")
            assert boxes.count() >= 2  # the public item sets, and "without collection"
            for index in range(boxes.count()):
                boxes.nth(index).check()
            _submit(page, "/collections")
            page.wait_for_url(f"{sources}/records", timeout=120_000)
            check("records")
            for name in ("title", "creators"):
                page.check(f"input[name=show][value='{name}']")
            _submit(page, "/records")
            page.wait_for_url(f"{sources}/copy", timeout=120_000)
            for _ in range(600):
                if page.locator("a.button[href$='/publication']").count():
                    break
                assert page.locator("#assistant-copy .error").count() == 0, page.inner_text(
                    "#assistant-copy"
                )
                page.wait_for_timeout(1000)
                page.goto(page.url)
            check("copy")
            page.click("a.button[href$='/publication']")
            page.check("input[name=access][value=public]")
            _submit(page, "/publication")
            page.wait_for_url(f"{sources}/verification")
            _submit(page, "/verification")
            page.wait_for_url(f"{sources}/verification", timeout=120_000)
            check("verification")
            if page.locator("form[action$='/verification/accept']").count():
                _submit(page, "/verification/accept")
            else:
                page.click("a.button[href$='/service']")
            page.wait_for_url(f"{sources}/service")
            _submit(page, "/service")
            page.wait_for_selector("#assistant-published", timeout=120_000)
            check("published")
        finally:
            context.close()

        # The public API, anonymously: public records, no canary.
        with httpx.Client(base_url=base, timeout=30, trust_env=False) as api:
            search = api.get("/v1/search", params={"q": "Sorelande", "page_size": 20})
            assert search.status_code == 200, search.text
            assert search.json()["results"], search.text
            assert "SILENECANARY" not in search.text
            for record in search.json()["results"][:10]:
                answer = api.get(f"/v1/records/{record['id']}")
                assert answer.status_code == 200
                assert "SILENECANARY" not in answer.text
    failing = {name: describe(v) for name, v in found.items() if v}
    assert not failing, failing
