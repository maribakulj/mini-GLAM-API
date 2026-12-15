"""Lot L6: fixes of the independent review (decisions I-7, I-10, I-31 to I-38).

* a restore never carries this installation's backend credentials (an
  ``*_env`` variable, a secret file) to another installation's backend:
  an archive from elsewhere, an uploaded one, or one naming another
  backend origin leaves the source's credentials "to re-enter" (OPS-01,
  audit C4);
* a collection unticked while the publication was closed (a restart, a
  suspension, an unpublication) leaves its tombstones when it opens
  again (I-7, I-37);
* "stop jobs" spares a backup under way (I-38);
* the serving lock is taken or the server refuses to start;
  ``silene init --force`` writes nothing while a server runs;
* screen 3 never changes a serving publication without a verification
  (INS-11); the go-live applies the configuration it checked;
* every revision says who and why;
* paths read back from the state database stay under ``SILENE_HOME/tmp``.
"""

from __future__ import annotations

import copy
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from app.config.models import AppConfig
from app.connectors.contracts import ChangeBatch, Generation
from app.store.mirror import MirrorStore
from app.store.writer import MirrorWriter
from app.sync.projection import canonical, fingerprint, projection_spec
from app.sync.task import index_spec
from tests.security import test_v1_l6f_wizard as wizard
from tests.security.test_v1_l6g_retrait import CONFIG as RETRAIT_CONFIG

# ---------------------------------------------------------------------------
# Finding 2: a collection unticked while closed leaves its tombstones (I-7)
# ---------------------------------------------------------------------------


def _two_collections(path: Path) -> None:
    """A store at ``path``: ``rec-a`` in collection a, ``rec-b`` in b, both served."""
    data = copy.deepcopy(RETRAIT_CONFIG)
    data["publication"]["scope"]["collections"] = [
        {"id": "a", "label": "A"},
        {"id": "b", "label": "B"},
    ]
    config = AppConfig.model_validate(data)
    store = MirrorStore(path)
    number = store.begin_generation(
        "source-1",
        policy_revision=1,
        fingerprint=fingerprint(config),
        projection=canonical(projection_spec(config)),
        visibility_checked_at=None,
    )
    store.sync_serving(True, ["a", "b"])
    writer = MirrorWriter(store, index_spec(config))
    generation = Generation("source-1", number)
    writer.apply(
        generation,
        ChangeBatch(
            upserts=(
                {
                    "source_record_id": "1",
                    "collections": ["a"],
                    "record": {"id": "rec-a", "type": "map", "title": "A"},
                },
                {
                    "source_record_id": "2",
                    "collections": ["b"],
                    "record": {"id": "rec-b", "type": "map", "title": "B"},
                },
            )
        ),
    )
    writer.activate(generation)
    served = {r[0] for r in store.reader().execute("SELECT public_id FROM served_ids")}
    assert served == {"rec-a", "rec-b"}
    store.close()


def _tombstones(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT public_id FROM tombstones ORDER BY public_id")]
    finally:
        conn.close()


@pytest.mark.parametrize("closed_by", ["restart", "suspension", "unpublication"])
def test_a_collection_unticked_while_closed_leaves_its_tombstones(
    tmp_path: Path, closed_by: str
) -> None:
    path = tmp_path / "mirror.sqlite3"
    _two_collections(path)
    store = MirrorStore(path)  # a new process: closed until told otherwise
    try:
        if closed_by != "restart":
            store.sync_serving(True, ["a", "b"])
            store.sync_serving(False, ["a", "b"])  # suspended, or unpublished
            store.sync_serving(False, ["a"])  # b unticked meanwhile
        store.sync_serving(True, ["a"])  # open again, without b
        assert _tombstones(path) == ["rec-b"]
        # Opened again, or told the same: one tombstone, never two.
        store.sync_serving(False, ["a"])
        store.sync_serving(True, ["a"])
    finally:
        store.close()
    again = MirrorStore(path)
    try:
        again.sync_serving(True, ["a"])
    finally:
        again.close()
    assert _tombstones(path) == ["rec-b"]


def test_a_collection_ticked_again_is_no_longer_deleted(tmp_path: Path) -> None:
    path = tmp_path / "mirror.sqlite3"
    _two_collections(path)
    store = MirrorStore(path)
    try:
        store.sync_serving(True, ["a"])
        assert _tombstones(path) == ["rec-b"]
        store.sync_serving(False, ["a"])
        store.sync_serving(True, ["a", "b"])
        assert _tombstones(path) == []
    finally:
        store.close()


# ---------------------------------------------------------------------------
# Finding 5: "stop jobs" spares a backup under way (I-38)
# ---------------------------------------------------------------------------


def test_stopping_the_jobs_keeps_a_queued_backup(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.dependencies import container
    from app.maintenance import retirement
    from tests.security.test_v1_l6g_retrait import _executor

    executor = _executor([])
    monkeypatch.setattr(container, "_jobs", executor)
    sync = executor.submit("mirror_sync", "source-1")
    backup = executor.submit("backup", "backups")
    outcome = retirement.stop_jobs(key_id="admin")
    assert outcome["cancelled"] == [sync.id]
    assert executor.repository.get(backup.id).state == "queued"
    assert executor.repository.get(sync.id).state == "cancelled"
    assert executor.halted is not None


# ---------------------------------------------------------------------------
# Finding 3: the serving lock, or no start; no init --force under a server
# ---------------------------------------------------------------------------


def test_the_server_refuses_to_start_without_its_serving_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import main
    from app.config.revisions import ServingLock
    from app.dependencies import container

    monkeypatch.setattr(main, "SERVING_LOCK_WAIT_SECONDS", 0.3)
    other = ServingLock(container.config_manager.store.config_dir)
    assert other.acquire(shared=False)  # e.g. Windows: another server of this home
    try:
        with pytest.raises(RuntimeError, match="serving lock"):
            main.hold_serving_lock()
    finally:
        other.release()
    held = main.hold_serving_lock()
    try:
        assert held.held
    finally:
        held.release()


def test_init_force_is_refused_while_a_server_runs(capsys: pytest.CaptureFixture[str]) -> None:
    from app import cli
    from app.config.revisions import ServingLock
    from app.dependencies import container

    def cli_main(argv: list[str]) -> int:
        args = cli.build_parser().parse_args(argv)
        return int(args.func(args))

    manager = container.config_manager
    if manager.revision is None:
        assert cli_main(["init"]) == 0
    before = manager.store.active_number()
    server = ServingLock(manager.store.config_dir)
    assert server.acquire(shared=True)
    try:
        assert cli_main(["init", "--force"]) == 2
        assert "config_service_running" in capsys.readouterr().err
        assert manager.store.active_number() == before
        # Without --force nothing is written: allowed.
        assert cli_main(["init"]) == 0
        assert manager.store.active_number() == before
    finally:
        server.release()
    assert cli_main(["init", "--force"]) == 0
    assert manager.store.active_number() == (before or 0) + 1


# ---------------------------------------------------------------------------
# Finding 1: a restore never sends this installation's credentials elsewhere
# ---------------------------------------------------------------------------

B_PASSWORD = "b-password-only-for-b.example-5e1c"
A_FILE_SECRET = "a-file-secret-3f9d"
B_FILE_SECRET = "b-file-secret-8a2b"


class _Recorder:
    """A backend stub on localhost that records what it is sent."""

    def __init__(self) -> None:
        import http.server
        import threading

        seen: list[dict[str, str]] = []
        self.seen = seen

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("content-length") or 0)
                if length:
                    self.rfile.read(length)
                seen.append({k.lower(): v for k, v in self.headers.items()})
                body = b'{"hits": {"hits": []}}'
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_HEAD = _answer

            def log_message(self, *_args: Any) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def secrets_seen(self) -> str:
        """Every header received, Basic credentials decoded."""
        import base64

        out = []
        for headers in self.seen:
            for name, value in headers.items():
                out.append(f"{name}: {value}")
                if value.startswith("Basic "):
                    out.append(base64.b64decode(value[6:]).decode("utf-8", "replace"))
        return "\n".join(out)


@pytest.fixture
def recorder() -> Any:
    stub = _Recorder()
    yield stub
    stub.close()


def _home(monkeypatch: pytest.MonkeyPatch, home: Path) -> Path:
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.delenv("SILENE_STATE_DB_PATH", raising=False)
    monkeypatch.delenv("SILENE_MIRROR_DB_PATH", raising=False)
    return home


def _basic(url: str, **auth: str) -> dict[str, Any]:
    return {"backend": {"url": url, "auth": {"mode": "basic", "username": "reader", **auth}}}


def _commit(home: Path, data: dict[str, Any], secrets: dict[str, str] | None = None) -> None:
    from app.config.revisions import RevisionNote, RevisionStore

    store = RevisionStore(home)
    store.commit(
        data,
        secrets or {},
        expected=store.active_number(),
        note=RevisionNote(reason="test", origin="change"),
    )


def _archive_of(
    monkeypatch: pytest.MonkeyPatch, home: Path, data: dict[str, Any], **kw: Any
) -> Path:
    from app.update import backup

    _home(monkeypatch, home)
    _commit(home, data, kw.get("secrets"))
    if "installation_id" in kw:
        identity = home / "data" / backup.INSTALLATION_FILE
        identity.parent.mkdir(parents=True, exist_ok=True)
        identity.write_text(kw["installation_id"], encoding="utf-8")
    layout = backup.Layout.of(home)
    layout.state_db.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(layout.state_db).close()
    return backup.create(layout, label="a", kind="manual")


def _restored_config(home: Path) -> AppConfig:
    from app.config.manager import ConfigManager

    return ConfigManager(home).config


def _ready(config: AppConfig) -> None:
    from app.adapters.factory import build_adapter

    adapter = build_adapter(config)
    try:
        adapter.ready()
    finally:
        close = getattr(adapter, "close", None)
        if callable(close):
            close()


def test_a_restore_from_another_installation_sends_nothing_of_this_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorder: _Recorder
) -> None:
    """A at the stub, password in SILENE_BACKEND_PASSWORD; B the same variable, its own."""
    from app.maintenance.credentials import missing_credentials
    from app.update import restore

    archive = _archive_of(
        monkeypatch, tmp_path / "a", _basic(recorder.url, password_env="SILENE_BACKEND_PASSWORD")
    )
    home_b = _home(monkeypatch, tmp_path / "b")
    _commit(home_b, _basic("https://b.example", password_env="SILENE_BACKEND_PASSWORD"))
    monkeypatch.setenv("SILENE_BACKEND_PASSWORD", B_PASSWORD)
    record = restore.prepare(archive, home_b)
    assert record["same_installation"] is False
    outcome = restore.apply_at_start(home_b)
    assert outcome is not None and outcome.status == "restored"

    config = _restored_config(home_b)
    assert config.backend.url == recorder.url
    auth = config.backend.auth
    assert auth.password_env is None and auth.resolve_password() is None
    missing = missing_credentials(config)
    assert [m["reason"] for m in missing] == ["file_missing"]
    _ready(config)  # what the dashboard does
    assert recorder.seen, "the stub was not called"
    assert B_PASSWORD not in recorder.secrets_seen()


def test_a_restore_naming_another_backend_leaves_credentials_to_re_enter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorder: _Recorder
) -> None:
    """The same installation, an archive of when it read another backend."""
    from app.maintenance.credentials import missing_credentials
    from app.update import restore

    home = tmp_path / "same"
    archive = _archive_of(
        monkeypatch, home, _basic(recorder.url, password_env="SILENE_BACKEND_PASSWORD")
    )
    _commit(home, _basic("https://b.example", password_env="SILENE_BACKEND_PASSWORD"))
    monkeypatch.setenv("SILENE_BACKEND_PASSWORD", B_PASSWORD)
    assert restore.prepare(archive, home)["same_installation"] is True
    assert restore.apply_at_start(home) is not None
    config = _restored_config(home)
    assert config.backend.auth.password_env is None
    assert missing_credentials(config)
    _ready(config)
    assert B_PASSWORD not in recorder.secrets_seen()


def test_a_restore_of_this_installation_and_backend_keeps_its_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.update import restore

    home = tmp_path / "own"
    data = _basic("https://a.example")
    archive = _archive_of(monkeypatch, home, data, secrets={"password_file": A_FILE_SECRET})
    later = _basic("https://a.example:443", password_file="backend_password.1")
    _commit(home, {**later, "default_language": "fr"})
    restore.prepare(archive, home)
    assert restore.apply_at_start(home) is not None
    assert _restored_config(home).backend.auth.resolve_password() == A_FILE_SECRET


def test_an_uploaded_archive_is_foreign_even_with_this_installation_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, recorder: _Recorder
) -> None:
    """An archive crafted elsewhere with B's installation id, its secret file name B's."""
    from app.maintenance import backups
    from app.maintenance.credentials import missing_credentials
    from app.update import backup, restore

    home_b = _home(monkeypatch, tmp_path / "b")
    _commit(home_b, _basic("https://b.example"), secrets={"password_file": B_FILE_SECRET})
    identity_b = backup.installation_id(home_b)
    assert identity_b is not None
    crafted = _archive_of(
        monkeypatch,
        tmp_path / "attacker",
        _basic(recorder.url),
        secrets={"password_file": "anything"},
        installation_id=identity_b,
    )
    assert backup.read_manifest(crafted)["installation_id"] == identity_b
    _home(monkeypatch, home_b)
    entry = backups.import_upload(lambda path: path.write_bytes(crafted.read_bytes()) or 1)
    assert entry["uploaded"] is True and entry["same_installation"] is False
    listed = {e["name"]: e for e in backups.list_backups()}
    assert listed[entry["name"]]["uploaded"] is True
    record = backups.prepare_restore(entry["name"])["pending"]
    assert record["same_installation"] is False and record["uploaded"] is True
    assert restore.apply_at_start(home_b) is not None

    config = _restored_config(home_b)
    assert config.backend.url == recorder.url
    assert config.backend.auth.resolve_password() is None
    assert missing_credentials(config)
    _ready(config)
    assert B_FILE_SECRET not in recorder.secrets_seen()
    # Deleted, it leaves no mark behind.
    backups.delete_backup(entry["name"])
    assert not backup.provenance_path(backups.backups_dir() / entry["name"]).exists()


def test_a_rollback_never_hands_an_env_credential_to_another_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a restore from elsewhere, its older revisions name ``*_env``: refused."""
    from app.config.revisions import RevisionNote
    from app.dependencies import container
    from app.errors import AppError
    from app.publication import history
    from app.publication.service import apply_config

    monkeypatch.setenv("SILENE_BACKEND_PASSWORD", B_PASSWORD)

    def change(**auth: Any) -> int:
        cfg = container.config.model_copy(deep=True)
        cfg.backend.url = "https://a.example"
        cfg.backend.auth = cfg.backend.auth.model_validate(
            {"mode": "basic", "username": "reader", **auth}
        )
        apply_config(cfg, base=container.config, note=RevisionNote(reason="t", origin="init"))
        revision = container.config_revision
        assert revision is not None
        return revision

    with_env = change(password_env="SILENE_BACKEND_PASSWORD")
    change(password="entered-again")  # the operator re-entered them, stored as a file
    with pytest.raises(AppError) as refused:
        history.rollback(
            with_env, confirm=history.Confirmation(container.config_revision or 0, str(with_env))
        )
    assert refused.value.code == "credentials_not_carried"
    assert refused.value.status_code == 409
    # The same variable for the same backend: it follows.
    again = change(password_env="SILENE_BACKEND_PASSWORD")
    timeout = container.config.model_copy(deep=True)
    timeout.backend.timeout_seconds = 3.0
    apply_config(timeout, base=container.config, note=RevisionNote(reason="t"))
    history.rollback(again)
    assert container.config.backend.auth.password_env == "SILENE_BACKEND_PASSWORD"


# ---------------------------------------------------------------------------
# Finding 6: screen 3 never changes a serving publication (INS-11)
# ---------------------------------------------------------------------------

# The assistant's steps and its recorded sources (lot L6-f).
sources = wizard.sources
Sources = wizard.Sources
_ready_to_verify = wizard._ready_to_verify
choose_records = wizard.choose_records
post = wizard.post
send_file = wizard.send_file
translate = wizard.translate


def _published_by_the_assistant(client: Any, csrf: str) -> int:
    from app.dependencies import container

    sid = _ready_to_verify(client, csrf)
    assert post(client, csrf, sid, "verification").status_code == 303
    assert post(client, csrf, sid, "service").status_code == 200
    assert container.config_manager.config.publication.status == "public"
    return sid


def test_screen_3_refuses_to_change_a_serving_publication(
    client: Any, admin_ui_session: str, sources: Sources
) -> None:
    from app.dependencies import container

    csrf = admin_ui_session
    sid = _published_by_the_assistant(client, csrf)
    live = container.config_manager.config
    shown = live.publication.model_dump(mode="json")["fields"]
    mapping = live.model_dump(mode="json")["mapping"]
    revisions = container.config_manager.store.numbers()

    # The file again (Silene kept none once copied), then one more field.
    assert send_file(client, csrf).status_code == 303
    refused = choose_records(client, csrf, sid, "title", "creators")
    assert refused.status_code == 409, refused.text
    assert translate("assistant.error.records_in_service") in refused.text
    after = container.config_manager.config
    assert after.publication.model_dump(mode="json")["fields"] == shown
    assert after.model_dump(mode="json")["mapping"] == mapping
    assert container.config_manager.store.numbers() == revisions
    # The choice in force: nothing to apply, nothing refused.
    same = choose_records(client, csrf, sid, "title")
    assert same.status_code == 303, same.text
    assert container.config_manager.store.numbers() == revisions


def test_the_go_live_applies_the_configuration_it_checked(
    client: Any, admin_ui_session: str, sources: Sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A change landing between the check and the build is a conflict, never applied."""
    from app.admin_ui.assistant import verification
    from app.config.revisions import RevisionNote
    from app.dependencies import container
    from app.publication.service import apply_config

    csrf = admin_ui_session
    sid = _ready_to_verify(client, csrf)
    assert post(client, csrf, sid, "verification").status_code == 303
    real = verification.draft_fingerprint
    landed: list[int] = []

    def fingerprint_then_change(*args: Any) -> str | None:
        result = real(*args)
        if not landed:
            changed = container.config_manager.config.model_copy(deep=True)
            changed.backend.timeout_seconds = 7.0
            apply_config(changed, note=RevisionNote(reason="meanwhile"))
            landed.append(1)
        return result

    monkeypatch.setattr(verification, "draft_fingerprint", fingerprint_then_change)
    response = post(client, csrf, sid, "service")
    assert response.status_code == 409, response.text
    assert container.config_manager.config.publication.status == "unpublished"


# ---------------------------------------------------------------------------
# Finding 7: every revision says who and why (OPS-01)
# ---------------------------------------------------------------------------


def test_every_operator_change_records_its_key_and_reason(
    client: Any, admin_ui_session: str, admin_headers: dict[str, str], sources: Sources
) -> None:
    from app.dependencies import container

    csrf = admin_ui_session
    admin = container.api_keys.get_identity(admin_headers["x-api-key"])
    assert admin is not None
    store = container.config_manager.store

    def revision_after(action: Any) -> None:
        before = store.active_number()
        response = action()
        assert response.status_code in {200, 303}, response.text
        number = store.active_number()
        assert number is not None and number != before, response.text
        info = store.info(number)
        assert info.key_id == admin.key_id, (info.reason, info.key_id)
        assert info.reason and info.reason != "configuration change", info.reason

    # The assistant: source, collections, shown fields, go-live.
    sid = _ready_to_verify(client, csrf)
    for info in store.history():
        if info.origin == "change":
            assert info.key_id == admin.key_id, info.reason
            assert info.reason != "configuration change"
    assert post(client, csrf, sid, "verification").status_code == 303
    revision_after(lambda: post(client, csrf, sid, "service"))
    # Suspend and resume, from the console then the API.
    for action in ("suspend", "resume"):
        revision_after(
            lambda action=action: client.post(
                f"/admin/ui/publication/{action}",
                data={"csrf_token": csrf},
                follow_redirects=False,
            )
        )
    for action in ("suspend", "resume"):
        revision_after(
            lambda action=action: client.post(
                f"/admin/v1/publication/{action}", headers=admin_headers
            )
        )

    # The configuration: the API, then the console's form.
    def put() -> Any:
        payload = container.config_manager.config.model_dump(mode="json")
        payload["backend"]["timeout_seconds"] = 4.0
        return client.put("/admin/v1/config", json=payload, headers=admin_headers)

    revision_after(put)
    cfg = container.config_manager.config
    profile = cfg.profiles[cfg.security_profile]
    revision_after(
        lambda: client.post(
            "/admin/ui/config",
            data={
                "csrf_token": csrf,
                "backend_url": cfg.backend.url,
                "backend_index": cfg.backend.index,
                "security_profile": cfg.security_profile,
                "sqlite_path": cfg.storage.sqlite_path,
                "default_language": "fr",
                "allow_empty_query": "false",
                "page_size_default": str(profile.page_size_default),
                "page_size_max": str(profile.page_size_max),
                "max_depth": str(profile.max_depth),
            },
        )
    )
    reasons = [info.reason for info in store.history()]
    assert any(r.startswith("assistant: collections published") for r in reasons)
    assert any(r.startswith("assistant: shown fields") for r in reasons)
    assert any(r.startswith("assistant: go-live") for r in reasons)
    assert any(r.startswith("assistant: ") and "source declared" in r for r in reasons)


def test_the_mapping_api_records_its_key_and_reason(
    monkeypatch: pytest.MonkeyPatch, client: Any, admin_headers: dict[str, str]
) -> None:
    from app.admin_api import mapping as mapping_api
    from app.dependencies import container

    seen: dict[str, Any] = {}

    def apply_mapping(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"applied": [], "not_displayed": [], "warnings": []}

    monkeypatch.setattr(mapping_api.service, "apply_mapping", apply_mapping)
    monkeypatch.setattr(
        mapping_api, "_pulled_source", lambda sid: type("S", (), {"id": sid, "kind": "oai_pmh"})()
    )
    monkeypatch.setattr(mapping_api, "pull_params", lambda _src: {})
    response = client.post(
        "/admin/v1/imports/3/proposal/apply",
        json={"fields": {"title": {"source": "title"}}},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    admin = container.api_keys.get_identity(admin_headers["x-api-key"])
    assert admin is not None
    assert seen["note"].key_id == admin.key_id
    assert seen["note"].reason == "mapping applied (source 3)"


# ---------------------------------------------------------------------------
# Finding 8: paths read back from the state database stay in SILENE_HOME/tmp
# ---------------------------------------------------------------------------


def _outside(tmp_path: Path) -> Path:
    victim = tmp_path / "elsewhere" / "precious.csv"
    victim.parent.mkdir(parents=True, exist_ok=True)
    victim.write_text("id,title\nx-1,Secret\n", encoding="utf-8")
    return victim


def _staged_here(name: str = "upload-0123") -> Path:
    from app.runtime_paths import staging_dir

    directory = staging_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("id,title\ncsv-1,Kept\n", encoding="utf-8")
    return path


def test_only_a_file_staged_in_the_home_is_trusted(tmp_path: Path) -> None:
    from app.errors import AppError
    from app.runtime_paths import staged_file, staging_dir

    inside = _staged_here()
    assert staged_file(str(inside)) == inside
    victim = _outside(tmp_path)
    link = staging_dir() / "upload-link"
    link.symlink_to(victim)
    for value in (
        str(victim),
        str(link),
        str(staging_dir() / ".." / "elsewhere.csv"),
        "upload-0123",  # relative
        "",
        None,
        42,
    ):
        with pytest.raises(AppError) as refused:
            staged_file(value)
        assert refused.value.code == "invalid_file", value


def test_a_restored_assistant_state_never_deletes_outside_the_home(tmp_path: Path) -> None:
    from app.admin_ui.assistant import source
    from app.admin_ui.assistant.state import StagedFile

    victim = _outside(tmp_path)
    source.forget_file(StagedFile(path=str(victim), format="csv", name="x", records=1))
    assert victim.exists()
    inside = _staged_here()
    source.forget_file(StagedFile(path=str(inside), format="csv", name="x", records=1))
    assert not inside.exists()


def _job(job_id: int, params: dict[str, Any]) -> Any:
    from app.jobs.executor import Job

    return Job(
        id=job_id,
        kind="mirror_sync",
        source_id="source-1",
        state="queued",
        params=params,
        generation=None,
        policy_revision=None,
        auto_activate=True,
        created_at="2026-12-15T00:00:00Z",
        started_at=None,
        ended_at=None,
        checkpoint=None,
        counters={},
        errors=[],
        error_code=None,
        partial=False,
    )


def test_a_restored_job_never_reads_or_deletes_outside_the_home(tmp_path: Path) -> None:
    from app.errors import AppError
    from app.jobs.executor import _discard_upload
    from app.sync.task import MirrorSyncTask

    victim = _outside(tmp_path)
    params = {"mode": "replace", "file_path": str(victim), "file_format": "csv", "uploaded": True}
    job = _job(1, params)
    task = MirrorSyncTask(job, store=None, config=lambda: AppConfig())  # type: ignore[arg-type]
    with pytest.raises(AppError) as refused:
        list(task._file_pages({}))
    assert refused.value.code == "invalid_file"
    task._discard_upload()
    _discard_upload(job)
    assert victim.exists()
    inside = _staged_here()
    _discard_upload(_job(2, {**params, "file_path": str(inside)}))
    assert not inside.exists()


# ---------------------------------------------------------------------------
# Finding 9: an upload read as a stream; the CSRF token before the file
# ---------------------------------------------------------------------------


def _samples() -> dict[str, tuple[bytes, dict[str, Any]]]:
    from tests.security import test_sprint24_lido as lido, test_sprint25_marc_csv as marc
    from tests.security.test_sprint26_ead import _ead_2002
    from tests.security.test_v1_l3_sync import DC_FILE

    csv_body = (
        '﻿id;title;creators\r\nc1;"Deux\r\nlignes";A|B\r\nc2;Été;C\r\n;sans identifiant;D\r\n'
    ).encode()
    return {
        "csv": (csv_body, {}),
        "csv-cp1252": ("id,title\nw1,Caf\xe9\n".encode("cp1252"), {"csv_encoding": "cp1252"}),
        "dc_xml": (DC_FILE, {}),
        "lido": (
            lido._lido_wrap([lido._lido_record("A"), lido._lido_record("B")]).encode(),
            {},
        ),
        "ead": (_ead_2002(), {}),
        "marc": (marc._marc21_book() + marc._marc21_book(), {"marc_flavor": "marc21"}),
        "marcxml": (
            marc._marcxml_collection(marc._marcxml_record("X") + marc._marcxml_record("Y")),
            {"marc_flavor": "marc21"},
        ),
    }


@pytest.mark.parametrize("name", sorted(_samples()))
def test_a_file_read_as_a_stream_gives_what_the_bytes_give(tmp_path: Path, name: str) -> None:
    from app.sync.files import iter_file, iter_path

    data, options = _samples()[name]
    kind = name.split("-")[0]
    path = tmp_path / "upload"
    path.write_bytes(data)
    expected = list(iter_file(kind, data, **options))
    assert expected, name
    assert list(iter_path(kind, path, **options)) == expected


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        ("csv", b"id,title\nok,fine\nbad,\xff\xfe\n"),
        ("dc_xml", b"<not really xml"),
        ("lido", b"<not really xml"),
        ("ead", b"<not really xml"),
        ("marcxml", b"<not really xml"),
        ("magic", b"x"),
    ],
)
def test_a_file_read_as_a_stream_is_refused_as_the_bytes_are(
    tmp_path: Path, kind: str, data: bytes
) -> None:
    from app.errors import AppError
    from app.sync.files import iter_file, iter_path

    path = tmp_path / "upload"
    path.write_bytes(data)
    with pytest.raises(AppError) as from_bytes:
        list(iter_file(kind, data))
    with pytest.raises(AppError) as from_path:
        list(iter_path(kind, path))
    assert from_path.value.code == from_bytes.value.code
    assert from_path.value.status_code == from_bytes.value.status_code
    assert from_path.value.details == from_bytes.value.details


def test_the_assistant_never_reads_an_upload_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.admin_ui.assistant import source

    path = tmp_path / "upload"
    path.write_text("id,title\na1,Premier\na2,Second\n", encoding="utf-8")

    def whole(self: Path) -> bytes:
        raise AssertionError(f"{self} read whole")

    monkeypatch.setattr(Path, "read_bytes", whole)
    assert source.read_file(path, "csv") == (2, ["Premier", "Second"])


def test_a_file_without_its_token_is_never_written(
    client: Any, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.admin_ui.assistant import upload
    from app.runtime_paths import staging_dir

    written: list[Path] = []
    real = upload.write_body

    async def recording(*args: Any, **kwargs: Any) -> Path:
        path = await real(*args, **kwargs)
        written.append(path)
        return path

    monkeypatch.setattr(upload, "write_body", recording)
    for token in ("not-the-token", None):
        data = {"format": "csv", "acknowledge": "yes"}
        if token is not None:
            data["csrf_token"] = token
        refused = client.post(
            "/admin/ui/setup/connect/file",
            data=data,
            files={"file": ("collection.csv", b"id,title\nx,y\n" * 1000, "text/csv")},
        )
        assert refused.status_code == 403, refused.text
    assert written == []
    assert not staging_dir().exists() or not list(staging_dir().iterdir())
