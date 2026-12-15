"""Lot L6-g, TST-22: unpublish and remove Silene on a real ``uvicorn`` (§13.4, I-7, I-38).

An installation in mirror mode publishes two records of collection
``main``; a third, a canary, sits in collection ``reserve``, never
published, so never served. Over HTTP, against ``uvicorn app.main:app``:

* stopping the synchronisations cancels every job and keeps them stopped
  (an explicit run is refused, a restart keeps the stop);
* deleting the copy leaves an OAI-PMH ``deleted`` header for each
  identifier served, and for it alone: the canary leaves no trace;
* revoking every partner key refuses the key everywhere, the
  administration key still works;
* unpublishing turns every public surface into ``503 unpublished``
  (search, record, facets, suggestions, collections, schema, CSV,
  JSON-LD, OAI-PMH, manifest), kept across a restart, and it is not a
  suspension (nothing to resume).
"""

from __future__ import annotations

import http.client
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.config.models import AppConfig
from app.connectors.contracts import ChangeBatch, Generation
from app.runtime_paths import DEFAULT_MIRROR_DB_RELATIVE, DEFAULT_STATE_DB_RELATIVE
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.store.writer import MirrorWriter
from app.sync.projection import canonical, fingerprint, projection_spec
from app.sync.task import index_spec
from tests._config import write_active_config
from tests._uvicorn import UVICORN_ADMIN_KEY, running_app

ROOT = Path(__file__).resolve().parents[2]
SERVED = ("ark:/12148/btv1b8490076p", "FRAD075_3Fi_12")
CANARY = "canary-never-served-7f3a9c"
REPOSITORY = "archives.example.org"

CONFIG: dict[str, Any] = {
    "backend": {"type": "mirror"},
    "publication": {
        "status": "public",
        "anonymous_capabilities": ["search", "csv", "oai"],
        "scope": {
            "collections": [
                {"id": "main", "label": "Main", "published": True},
                {"id": "reserve", "label": "Reserve", "published": False},
            ],
            "visibility": {
                "strategy": "verified_public_surface",
                "evidence": "retirement test records, public by construction",
            },
        },
    },
    "oai": {
        "enabled": True,
        "repository_name": "Archives de test",
        "repository_identifier": REPOSITORY,
        "admin_email": "oai@example.org",
    },
}


def _populate(home: Path) -> None:
    """The configuration, one file source and its generation: 2 served, 1 never served."""
    config = AppConfig.model_validate(CONFIG)
    write_active_config(home, config)
    state = SQLiteStore(home / DEFAULT_STATE_DB_RELATIVE)
    state.initialize()
    source = f"source-{state.add_import_source(label='file', kind='csv_file').id}"
    state.close()
    mirror = MirrorStore(home / DEFAULT_MIRROR_DB_RELATIVE)
    number = mirror.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(config),
        projection=canonical(projection_spec(config)),
        visibility_checked_at=None,
    )
    mirror.sync_serving(True, ["main"])
    writer = MirrorWriter(mirror, index_spec(config))
    docs = [
        {
            "source_record_id": "1",
            "collections": ["main"],
            "record": {"id": SERVED[0], "type": "map", "title": "Carte de Cassini"},
        },
        {
            "source_record_id": "2",
            "collections": ["main"],
            "record": {"id": SERVED[1], "type": "photograph", "title": "Carte du Pont Neuf"},
        },
        {
            "source_record_id": "3",
            "collections": ["reserve"],
            "record": {"id": CANARY, "type": "map", "title": "Carte réservée"},
        },
    ]
    generation = Generation(source, number)
    writer.apply(generation, ChangeBatch(upserts=tuple(docs)))
    writer.activate(generation)
    mirror.close()


def _call(
    port: int, method: str, path: str, *, key: str | None = None, body: Any = None
) -> tuple[int, str]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    headers = {"content-type": "application/json"}
    if key is not None:
        headers["x-api-key"] = key
    try:
        conn.request(
            method, path, body=json.dumps(body) if body is not None else None, headers=headers
        )
        response = conn.getresponse()
        return response.status, response.read().decode("utf-8", "replace")
    finally:
        conn.close()


def _admin(port: int, method: str, path: str, body: Any = None) -> Any:
    status, text = _call(port, method, path, key=UVICORN_ADMIN_KEY, body=body)
    assert status < 300, (method, path, status, text)
    return json.loads(text) if text else None


def _code(text: str) -> str | None:
    try:
        return str(json.loads(text)["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return None


OAI_LIST = "/v1/oai?verb=ListIdentifiers&metadataPrefix=oai_dc"
# Every public surface that answers about the publication (TST-22).
SURFACES = (
    "/v1/search?q=carte",
    "/v1/search?q=carte&format=csv",
    "/v1/search?q=carte&format=jsonld",
    f"/v1/records/{SERVED[1]}",
    "/v1/facets?facet=type",
    "/v1/suggest?q=car",
    "/v1/collections",
    "/v1/schema",
    f"/v1/manifest/{SERVED[1]}",
    "/v1/oai?verb=Identify",
    OAI_LIST,
)


@pytest.fixture()
def home(tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "silene-home"
    root.mkdir()
    _populate(root)
    yield root


def test_tst22_unpublish_revoke_stop_and_delete_on_a_real_server(home: Path) -> None:
    with running_app(None, home) as port:
        # Before: two records served, the canary nowhere.
        status, text = _call(port, "GET", "/v1/search?q=carte")
        assert status == 200, text
        assert json.loads(text)["total"] == 2 and CANARY not in text
        status, text = _call(port, "GET", OAI_LIST)
        assert status == 200 and 'status="deleted"' not in text
        partner = _admin(port, "POST", "/admin/v1/keys", {"key_id": "partner"})["key"]
        assert _call(port, "GET", "/v1/search?q=carte", key=partner)[0] == 200

        # The page and the API say where each action stands.
        state = _admin(port, "GET", "/admin/v1/retirement")
        assert state["publication"]["status"] == "public"
        assert state["keys"]["partner_active"] == 1
        assert state["mirror"] == {"mode": "mirror", "sources": 1, "records": 3}
        assert state["jobs"]["halted"] is None
        assert state["erase"]["available"] is False  # not the desktop launcher

        # Stop the synchronisations: no job, and none can start.
        stopped = _admin(port, "POST", "/admin/v1/retirement/stop-jobs")
        assert stopped["jobs"]["halted"] is not None and stopped["jobs"]["unfinished"] == 0
        harvested = _admin(
            port,
            "POST",
            "/admin/v1/imports",
            {"label": "oai", "kind": "oaipmh", "url": "http://127.0.0.1:9/oai"},
        )
        status, text = _call(
            port, "POST", f"/admin/v1/imports/{harvested['id']}/run", key=UVICORN_ADMIN_KEY
        )
        assert status == 409 and _code(text) == "jobs_halted", text
        # A backup still runs: it is how the operator exports.
        assert _call(port, "POST", "/admin/v1/backups", key=UVICORN_ADMIN_KEY, body={})[0] == 202

        # Delete the copy: a tombstone for each identifier served, none for the canary.
        deleted = _admin(port, "POST", "/admin/v1/retirement/delete-mirror")["deleted"]
        assert deleted == {"generations": 1, "records": 3, "tombstones": 2}
        # A list stops at the start of the current second (DP-9): the
        # deletions, dated now, are listed from the next one.
        deadline = time.monotonic() + 10
        while True:
            status, text = _call(port, "GET", OAI_LIST)
            if 'status="deleted"' in text or time.monotonic() > deadline:
                break
            time.sleep(0.2)
        assert status == 200, text
        assert text.count('status="deleted"') == 2
        for public_id in SERVED:
            assert public_id in text
        assert CANARY not in text
        canary = (
            f"/v1/oai?verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:{REPOSITORY}:{CANARY}"
        )
        status, text = _call(port, "GET", canary)
        assert "idDoesNotExist" in text and 'status="deleted"' not in text, text
        status, text = _call(port, "GET", "/v1/search?q=carte")
        assert status == 200 and json.loads(text)["total"] == 0

        # Revoke every partner key: refused everywhere; the admin key still works.
        revoked = _admin(port, "POST", "/admin/v1/retirement/revoke-keys")
        assert revoked["revoked"] == ["partner"] and revoked["keys"]["partner_active"] == 0
        for path in ("/v1/search?q=carte", "/v1/collections", OAI_LIST, "/v1/auth/whoami"):
            status, text = _call(port, "GET", path, key=partner)
            assert status == 401, (path, status, text)
        assert _admin(port, "GET", "/admin/v1/keys/admin")["status"] == "active"

        # Unpublish: every public surface answers 503 unpublished.
        published = _admin(port, "POST", "/admin/v1/retirement/unpublish")["publication"]
        assert published["status"] == "unpublished" and published["resume_status"] is None
        for path in SURFACES:
            status, text = _call(port, "GET", path)
            assert status == 503 and _code(text) == "unpublished", (path, status, text)
        # Not a suspension: there is nothing to resume.
        status, text = _call(port, "POST", "/admin/v1/publication/resume", key=UVICORN_ADMIN_KEY)
        assert status == 409, text
        revisions = _admin(port, "GET", "/admin/v1/config/revisions")
        assert "unpublish" in json.dumps(revisions)

    # A restart keeps everything as it was left.
    with running_app(None, home) as port:
        state = _admin(port, "GET", "/admin/v1/retirement")
        assert state["publication"]["status"] == "unpublished"
        assert state["jobs"]["halted"] is not None and state["jobs"]["unfinished"] == 0
        assert state["mirror"]["records"] == 0
        for path in SURFACES:
            status, text = _call(port, "GET", path)
            assert status == 503 and _code(text) == "unpublished", (path, status, text)
        resumed = _admin(port, "POST", "/admin/v1/retirement/resume-jobs")
        assert resumed["resumed"] is True and resumed["jobs"]["halted"] is None


def test_the_page_is_served_by_the_real_server(home: Path) -> None:
    with running_app(None, home) as port:
        status, _ = _call(port, "GET", "/admin/ui/retire")
        assert status in {303, 307}  # a login first
        exported = _call(port, "GET", "/admin/v1/retirement/export-config", key=UVICORN_ADMIN_KEY)
        assert exported[0] == 200 and "bootstrap_admin_key" not in exported[1]


def _cli(home: Path, *args: str) -> dict[str, Any]:
    """``silene <args> --json`` on ``home``, as the uninstaller and the operator run it."""
    env = {
        **{k: v for k, v in os.environ.items() if not k.startswith("SILENE_")},
        "SILENE_HOME": str(home),
        "SILENE_ENV": "development",
    }
    result = subprocess.run(
        [sys.executable, "-m", "app.cli", *args, "--json"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    payload: dict[str, Any] = json.loads(result.stdout.strip().splitlines()[-1])
    return payload


def test_export_purge_reinstall_restore_leaves_the_publication_suspended(
    home: Path, tmp_path: Path
) -> None:
    """The uninstaller's export, then ``--purge``, a new install and the restore (§13.4)."""
    with running_app(None, home) as port:
        _admin(port, "POST", "/admin/v1/keys", {"key_id": "partner-kept", "role": "public"})
        created = _cli(home, "backup", "create", "--label", "uninstall")
    export = tmp_path / "export"
    export.mkdir()
    archive = export / created["name"]
    shutil.copy(home / "backups" / created["name"], archive)
    shutil.rmtree(home)  # --purge

    fresh = tmp_path / "reinstalled"
    with running_app(AppConfig(), fresh) as port:
        assert _call(port, "GET", "/admin/v1/keys/partner-kept", key=UVICORN_ADMIN_KEY)[0] == 404
    restored = _cli(fresh, "backup", "restore", str(archive))
    assert restored["status"] == "restored"
    with running_app(None, fresh) as port:
        publication = _admin(port, "GET", "/admin/v1/publication")
        assert publication["status"] == "suspended"
        assert publication["resume_status"] == "public"
        assert _admin(port, "GET", "/admin/v1/keys/partner-kept")["key_id"] == "partner-kept"
        status, text = _call(port, "GET", "/v1/search?q=carte")
        assert status == 503, text
        assert _admin(port, "POST", "/admin/v1/publication/resume")["status"] == "public"
        status, text = _call(port, "GET", "/v1/search?q=carte")
        assert status == 200 and SERVED[0] in text, text


# ---------------------------------------------------------------------------
# The services, in process (executor, scheduler, publication, keys, export)
# ---------------------------------------------------------------------------


class _Task:
    """A job that records what the executor asked of it."""

    def __init__(self, calls: list[str], on: str | None = None, hook: Any = None) -> None:
        self.calls, self.on, self.hook = calls, on, hook

    def _step(self, name: str, ctx: Any) -> None:
        self.calls.append(name)
        if name == self.on and self.hook is not None:
            self.hook()
            ctx.check()

    def run(self, ctx: Any) -> None:
        self._step("run", ctx)

    def validate(self, ctx: Any) -> None:
        self._step("validate", ctx)

    def activate(self, ctx: Any) -> None:
        self.calls.append("activate")

    def abandon(self, ctx: Any) -> None:
        self.calls.append("abandon")


def _executor(calls: list[str], **task: Any) -> Any:
    from app.dependencies import container
    from app.jobs.executor import JobExecutor, JobRepository

    def factory(_job: Any) -> _Task:
        return _Task(calls, **task)

    return JobExecutor(
        JobRepository(container.store),
        start_thread=False,
        factories={"mirror_sync": factory, "backup": factory},
        haltable={"mirror_sync"},
    )


def test_stopping_cancels_waiting_jobs_and_refuses_new_synchronisations() -> None:
    from app.errors import AppError

    calls: list[str] = []
    executor = _executor(calls)
    queued = executor.submit("mirror_sync", "source-1")
    backup = executor.submit("backup", "backups")
    outcome = executor.stop_all("admin")
    assert outcome == {"cancelled": [queued.id, backup.id], "stopping": []}
    assert executor.repository.get(queued.id).state == "cancelled"
    assert executor.halted is not None and executor.halted["key_id"] == "admin"
    with pytest.raises(AppError) as refused:
        executor.submit("mirror_sync", "source-1")
    assert refused.value.code == "jobs_halted" and refused.value.status_code == 409
    # A backup is not a synchronisation: the export still works.
    assert executor.submit("backup", "backups").state == "queued"
    # Kept in the state database: a new executor (a restart) is still stopped.
    from app.jobs.executor import JobExecutor

    assert JobExecutor(executor.repository, start_thread=False).halted is not None
    assert executor.resume_all() is True and executor.resume_all() is False
    assert executor.submit("mirror_sync", "source-1").state == "queued"


@pytest.mark.parametrize("step", ["run", "validate"])
def test_a_job_under_way_is_cancelled_before_anything_becomes_visible(step: str) -> None:
    calls: list[str] = []
    holder: dict[str, Any] = {}
    executor = _executor(calls, on=step, hook=lambda: holder.update(out=executor.stop_all()))
    job = executor.submit("mirror_sync", "source-1")
    assert executor.run_next() is True
    assert holder["out"]["stopping"] == [job.id]
    assert executor.repository.get(job.id).state == "cancelled"
    assert "activate" not in calls and calls[-1] == "abandon"


def test_the_scheduler_keeps_the_store_safe_but_runs_no_source_while_stopped() -> None:
    from app.scheduler import Scheduler

    maintained: list[int] = []
    submitted: list[int] = []

    class _Store:
        def list_due_import_sources(self, *, now: str) -> list[Any]:  # pragma: no cover
            raise AssertionError("a stopped scheduler looked for due sources")

    scheduler = Scheduler(
        store=_Store(),  # type: ignore[arg-type]
        submit=lambda source: submitted.append(source.id) or 1,
        maintain=lambda: maintained.append(1),
        is_halted=lambda: True,
    )
    assert scheduler.run_pending() == []
    assert maintained == [1] and submitted == []


def test_unpublish_is_not_a_suspension(client: Any, admin_headers: dict[str, str]) -> None:
    from app.dependencies import container

    assert client.post("/admin/v1/publication/suspend", headers=admin_headers).status_code == 200
    response = client.post("/admin/v1/retirement/unpublish", headers=admin_headers)
    assert response.status_code == 200, response.text
    publication = response.json()["publication"]
    assert publication["status"] == "unpublished" and publication["resume_status"] is None
    assert container.config_manager.config.publication.suspension_reason is None
    resumed = client.post("/admin/v1/publication/resume", headers=admin_headers)
    assert resumed.status_code == 409
    assert client.get("/v1/search?q=x").json()["error"]["code"] == "unpublished"
    # Idempotent: no new revision for nothing.
    revision = container.config_manager.revision
    again = client.post("/admin/v1/retirement/unpublish", headers=admin_headers)
    assert again.status_code == 200 and container.config_manager.revision == revision


def test_revoking_every_partner_key_keeps_the_administration_keys(
    client: Any, admin_headers: dict[str, str]
) -> None:
    from app.dependencies import container

    keys = {}
    for label, role in (("p1", "public"), ("p2", "public"), ("second-admin", "admin")):
        created = client.post(
            "/admin/v1/keys", headers=admin_headers, json={"key_id": label, "role": role}
        )
        keys[label] = created.json()["key"]
    client.patch("/admin/v1/keys/p2", headers=admin_headers, json={"action": "suspend"})
    epoch = container.publication_epoch
    response = client.post("/admin/v1/retirement/revoke-keys", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert response.json()["revoked"] == ["p1", "p2"]
    assert container.publication_epoch == epoch + 1
    for label in ("p1", "p2"):
        refused = client.get("/v1/search?q=x", headers={"x-api-key": keys[label]})
        assert refused.status_code == 401
    still = client.get("/admin/v1/retirement", headers={"x-api-key": keys["second-admin"]})
    assert still.status_code == 200 and still.json()["keys"]["admin"] == 2


def test_the_export_holds_no_secret(client: Any, admin_headers: dict[str, str]) -> None:
    from app.dependencies import container

    canary = "canary-backend-password-91c2"
    container.config.backend.auth.mode = "basic"
    container.config.backend.auth.username = "reader"
    container.config.backend.auth.password = canary
    response = client.get("/admin/v1/retirement/export-config", headers=admin_headers)
    assert response.status_code == 200
    assert canary not in response.text and "test-admin-key" not in response.text
    assert "reader" in response.text


def test_deleting_the_copy_needs_a_copy(client: Any, admin_headers: dict[str, str]) -> None:
    response = client.post("/admin/v1/retirement/delete-mirror", headers=admin_headers)
    assert response.status_code == 409 and response.json()["error"]["code"] == "no_mirror"


def test_erasing_is_refused_outside_the_desktop_app(
    client: Any, admin_headers: dict[str, str]
) -> None:
    state = client.get("/admin/v1/retirement", headers=admin_headers).json()
    assert state["erase"] == {"available": False, "reason": "not_desktop"}
    assert state["installation"] == "other"
    response = client.post(
        "/admin/v1/retirement/erase", headers=admin_headers, json={"confirm": "ERASE"}
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "erase_unavailable"


def test_the_retirement_api_needs_the_admin_key(client: Any) -> None:
    for method, path in (
        ("GET", "/admin/v1/retirement"),
        ("POST", "/admin/v1/retirement/unpublish"),
        ("POST", "/admin/v1/retirement/revoke-keys"),
        ("POST", "/admin/v1/retirement/stop-jobs"),
        ("POST", "/admin/v1/retirement/delete-mirror"),
        ("GET", "/admin/v1/retirement/export-config"),
        ("POST", "/admin/v1/retirement/erase"),
    ):
        assert client.request(method, path).status_code == 401, path


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["fr", "en"])
def test_the_page_explains_and_offers_each_step(
    client: Any, admin_ui_session: str, lang: str
) -> None:
    from app.i18n import translator

    t = translator(lang)
    page = client.get(f"/admin/ui/retire?lang={lang}")
    assert page.status_code == 200
    text = page.text
    for panel in (
        "retire-impact",
        "retire-unpublish",
        "retire-keys",
        "retire-jobs",
        "retire-copy",
        "retire-export",
        "retire-data",
        "retire-erase",
    ):
        assert f'id="{panel}"' in text, panel
    assert t("retire.impact.third_parties").replace("'", "&#39;") in text
    assert t("retire.data.secrets").replace("'", "&#39;") in text
    # Not the desktop app: the commands, never the button.
    assert "uninstall.sh --purge --backup-to" in text and "silene backup create" in text
    assert 'action="/admin/ui/retire/erase"' not in text
    assert 'href="/admin/ui/retire" aria-current="page"' in text


def test_each_action_of_the_page_asks_first(client: Any, admin_ui_session: str) -> None:
    from app.dependencies import container

    asked = client.post("/admin/ui/retire/unpublish", data={"csrf_token": admin_ui_session})
    assert asked.status_code == 200 and 'id="retire-confirm"' in asked.text
    assert container.config_manager.config.publication.status != "unpublished"
    done = client.post(
        "/admin/ui/retire/unpublish", data={"csrf_token": admin_ui_session, "confirm": "yes"}
    )
    assert done.status_code == 200 and 'id="page-error"' not in done.text
    assert container.config_manager.config.publication.status == "unpublished"
    stopped = client.post(
        "/admin/ui/retire/stop-jobs", data={"csrf_token": admin_ui_session, "confirm": "yes"}
    )
    assert stopped.status_code == 200 and container.jobs.halted is not None
    resumed = client.post("/admin/ui/retire/resume-jobs", data={"csrf_token": admin_ui_session})
    assert resumed.status_code == 200 and container.jobs.halted is None


def test_the_page_refuses_without_its_token_or_an_unknown_action(
    client: Any, admin_ui_session: str
) -> None:
    from app.dependencies import container

    refused = client.post("/admin/ui/retire/unpublish", data={"confirm": "yes"})
    assert refused.status_code == 403
    assert container.config_manager.config.publication.status != "unpublished"
    unknown = client.post("/admin/ui/retire/format-disk", data={"csrf_token": admin_ui_session})
    assert unknown.status_code == 404
    erase = client.post(
        "/admin/ui/retire/erase?lang=fr",
        data={"csrf_token": admin_ui_session, "confirmation": "EFFACER"},
    )
    assert erase.status_code == 409 and 'id="page-error"' in erase.text


def test_the_page_downloads_the_settings_without_secrets(
    client: Any, admin_ui_session: str
) -> None:
    response = client.get("/admin/ui/retire/export-config")
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    assert "test-admin-key" not in response.text
