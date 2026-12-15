"""What the browser tests share: languages, pages, contexts, the seeded draft and backup (L6-a, L6-c)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from app.admin_ui.setup_service import WIZARD_STEPS, SetupDraft, propose_mapping
from app.runtime_paths import DEFAULT_STATE_DB_RELATIVE
from app.storage.sqlite_store import SQLiteStore
from tests._uvicorn import ROOT, UVICORN_ADMIN_KEY

LANGS = ("fr", "en")
# ``ensure_admin_key``: the key the bootstrap admin signs in with.
BOOTSTRAP_KEY_ID = "admin"
FIELDS = {"id": "keyword", "title": "text", "creator": "keyword", "description": "text"}

# Every page the admin UI serves on GET to a signed-in operator; the
# generic wizard's steps render the draft ``seed_wizard_draft`` leaves at
# its last step.
SIGNED_IN_PAGES = (
    "/admin/ui",
    "/admin/ui/config",
    "/admin/ui/config/history",
    "/admin/ui/maintenance",
    "/admin/ui/retire",
    "/admin/ui/network",
    "/admin/ui/mapping",
    "/admin/ui/keys",
    "/admin/ui/imports",
    "/admin/ui/usage",
    "/admin/ui/help",
    "/admin/ui/help/expert",
    "/admin/ui/setup",
    "/admin/ui/setup/backend",
    "/admin/ui/setup/source",
    "/admin/ui/setup/mapping",
    "/admin/ui/setup/security",
    "/admin/ui/setup/exposure",
    "/admin/ui/setup/keys",
    "/admin/ui/setup/test",
    "/admin/ui/setup/done",
    "/admin/ui/setup/connect",
)
# Signed out: the sign-in page, and the same page refusing a used link.
SIGNED_OUT_PAGES = (("/admin/login", 200), ("/admin/setup-otp/expired-link", 401))


def new_context(chromium: Any, base: str, lang: str, *, signed_in: bool) -> Any:
    """A browser context in ``lang``, signed in with the bootstrap key or not.

    The language is the operator's own choice (the ``silene_lang``
    cookie), so every page of the context is in that language.
    """
    context = chromium.new_context(locale=lang)
    context.add_cookies([{"name": "silene_lang", "value": lang, "url": base}])
    if signed_in:
        page = context.new_page()
        page.goto(f"{base}/admin/login")
        page.fill("#api_key", UVICORN_ADMIN_KEY)
        page.click("main button[type=submit]")
        page.wait_for_url(f"{base}/admin/ui")
        page.close()
    return context


def seed_wizard_draft(home: Path) -> None:
    """A generic-wizard draft that reached its last step, for the bootstrap admin.

    Each step of that wizard redirects to the first one not answered
    yet; driving it to the end needs a search engine. The draft is the
    one the steps would have saved for an Elasticsearch index, written
    where the server reads it (its state database), so that every step
    page renders as an operator sees it.
    """
    draft = SetupDraft(
        backend={"type": "elasticsearch", "url": "http://127.0.0.1:9", "auth": {"mode": "none"}},
        source={"index": "records"},
        detected_version="8.15.3",
        available_indices=["records"],
        available_fields=FIELDS,
        mapping=propose_mapping(FIELDS, profile="library"),
    )
    store = SQLiteStore(home / DEFAULT_STATE_DB_RELATIVE)
    store.save_setup_draft(BOOTSTRAP_KEY_ID, draft.to_json(), WIZARD_STEPS[-1])


def seed_backup(home: Path) -> None:
    """One manual backup, so that the Maintenance page shows its table and buttons."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    env["SILENE_HOME"] = str(home)
    done = subprocess.run(
        [sys.executable, "-m", "app", "backup", "create", "--label", "browser", "--json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
