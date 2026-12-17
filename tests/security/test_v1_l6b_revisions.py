"""Lot L6-b: configuration revisions, rollback and seed (OPS-01, OPS-02, TST-17).

Decisions I-31 and I-32:

* a revision is written whole or not at all: a real process killed
  (SIGKILL) before each write step leaves the old revision or the new
  one, complete, with the secrets it cites, never a mix (TST-17);
* a rollback is revision n+1 with the content of k, config and secrets
  together, under the active service state; a widening is refused
  without a confirmation bound to the pair (active, target);
* the seed (``SILENE_CONFIG_SEED``) only creates revision 1; a later
  change is reported, and applied by an explicit import only;
* a request keeps the revision it started under; a job records the
  revision it was submitted under and stops when a revision makes it
  incompatible.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.config.revisions import (
    KEEP_REVISIONS,
    RevisionNote,
    RevisionStore,
    RevisionStoreError,
)
from app.dependencies import container
from app.errors import AppError
from app.publication import history, widening
from app.publication.service import apply_config, resume, suspend
from tests._publication import PUBLIC_SURFACE, published

REPO = Path(__file__).resolve().parents[2]
SEED_HEADER = "# seed\n"


def _note(reason: str = "test", origin: str = "change") -> RevisionNote:
    return RevisionNote(reason=reason, origin=origin)  # type: ignore[arg-type]


def _auth(username: str) -> dict[str, Any]:
    return {"backend": {"auth": {"mode": "basic", "username": username}}}


# ---------------------------------------------------------------------------
# TST-17: a real process killed before each write step
# ---------------------------------------------------------------------------

# The child commits one revision and is killed (SIGKILL, no clean-up of
# any kind) before its N-th write primitive or named step.
_CHILD = r"""
import os, signal, sys
from pathlib import Path

from app.config import revisions
from app.config.revisions import RevisionNote, RevisionStore

home, kill_at, scenario, keep = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
calls = 0


def stop(what):
    global calls
    calls += 1
    if calls == kill_at:
        sys.stdout.write(what + "\n")
        sys.stdout.flush()
        os.kill(os.getpid(), signal.SIGKILL)


class Os:
    def __getattr__(self, name):
        real = getattr(os, name)
        if name == "open":
            def opened(path, flags, *args):
                if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                    stop("open " + str(path))
                return real(path, flags, *args)
            return opened
        if name in ("write", "fsync", "replace", "rename", "mkdir", "unlink", "rmdir"):
            def step(*args, **kwargs):
                stop(name)
                return real(*args, **kwargs)
            return step
        return real


revisions.os = Os()
remove = revisions._remove_path


def removing(path):
    stop("remove " + path.name)
    remove(path)


revisions._remove_path = removing
revisions._checkpoint = lambda name: stop("checkpoint " + name)
store = RevisionStore(home, keep=keep)
expected = None if scenario == "first" else 1
data = {"backend": {"auth": {"mode": "basic", "username": "new"}}, "default_language": "fr"}
store.commit(data, {"password_file": "new-secret"}, expected=expected,
             note=RevisionNote(reason="crash test"))
print("done")
"""


def _expected_state(store: RevisionStore, number: int | None) -> tuple[str, str] | None:
    """(username, secret) of the active revision, everything checked whole."""
    if number is None:
        return None
    body, info = store.read(number)  # the manifest's digest matches the file
    data = yaml.safe_load(body)
    auth = data["backend"]["auth"]
    name = auth["password_file"]
    assert info.revision == number and name in info.secrets
    return auth["username"], store.secret_path(name).read_text()


def _assert_whole(home: Path, allowed: dict[int | None, tuple[str, str] | None]) -> int | None:
    store = RevisionStore(home)
    # What a restart reads, before anything is cleaned: a whole revision.
    active = store.active_number()
    assert active in allowed, active
    assert _expected_state(store, active) == allowed[active]
    if active is not None:
        with pytest.MonkeyPatch.context() as mp:
            mp.setenv("SILENE_HOME", str(home))  # secrets resolve under the home
            loaded = ConfigManager(home).config.backend.auth
            assert (loaded.username, loaded.resolve_password()) == allowed[active]
    # The start removes what the interrupted write left; nothing else.
    store.recover()
    assert store.active_number() == active
    assert _expected_state(store, active) == allowed[active]
    leftovers = [
        p.name
        for d in (home / "config", home / "secrets")
        if d.exists()
        for p in d.iterdir()
        if p.name.startswith(".stage-") or p.name.endswith(".tmp")
    ]
    assert leftovers == []
    assert all(n <= (active or 0) for n in store.numbers())
    cited = store.cited_secrets(store.numbers())
    managed = (
        {p.name for p in (home / "secrets").iterdir()} if (home / "secrets").exists() else set()
    )
    assert managed == cited
    # And the store takes the next revision.
    store.commit(
        {"backend": {"auth": {"mode": "basic", "username": "after"}}},
        {"password_file": "after"},
        expected=active,
        note=_note("after the crash"),
    )
    return active


def _run_child(home: Path, kill_at: int, scenario: str, keep: int) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    done = subprocess.run(
        [sys.executable, "-c", _CHILD, str(home), str(kill_at), scenario, str(keep)],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return done.returncode, done.stdout.strip() + done.stderr[-2000:]


@pytest.mark.parametrize(
    ("scenario", "keep"),
    [("first", KEEP_REVISIONS), ("next", KEEP_REVISIONS), ("next", 1)],
    ids=["revision-1", "revision-2", "revision-2-pruning-1"],
)
def test_tst17_a_kill_at_each_write_step_leaves_a_whole_revision(
    tmp_path: Path, scenario: str, keep: int
) -> None:
    base = tmp_path / "base"
    base.mkdir()
    allowed: dict[int | None, tuple[str, str] | None]
    if scenario == "first":
        allowed = {None: None, 1: ("new", "new-secret")}
    else:
        RevisionStore(base).commit(
            {"backend": {"auth": {"mode": "basic", "username": "old"}}},
            {"password_file": "old-secret"},
            expected=None,
            note=_note("before"),
        )
        allowed = {1: ("old", "old-secret"), 2: ("new", "new-secret")}

    def attempt(kill_at: int) -> tuple[int, int, str, Path]:
        home = tmp_path / f"kill-{kill_at}"
        shutil.copytree(base, home, symlinks=True)
        code, out = _run_child(home, kill_at, scenario, keep)
        return kill_at, code, out, home

    steps: list[str] = []
    outcomes: dict[int | None, int] = {}
    finished = False
    batch = 8
    first = 1
    with concurrent.futures.ThreadPoolExecutor(max_workers=batch) as pool:
        while not finished:
            assert first < 400, "the write never completed"
            for kill_at, code, out, home in pool.map(attempt, range(first, first + batch)):
                if code == 0:
                    assert out.splitlines()[0] == "done", out
                    finished = True
                    active = _assert_whole(home, allowed)
                    assert active == max(n for n in allowed if n is not None)
                    break
                assert code == -signal.SIGKILL, out
                steps.append(out.splitlines()[0])
                active = _assert_whole(home, allowed)
                outcomes[active] = outcomes.get(active, 0) + 1
            first += batch
    named = {s.removeprefix("checkpoint ") for s in steps if s.startswith("checkpoint")}
    assert named == {"secrets", "config", "manifest", "revision", "pointer"}
    # Killed before the pointer: the old one; after it: the new one.
    assert set(outcomes) == set(allowed)
    assert any(s.startswith("replace") for s in steps) and any(s == "rename" for s in steps)
    if keep == 1:
        assert any(s.startswith("remove ") for s in steps)  # the pruning was cut too


def test_a_failed_write_changes_nothing_in_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import revisions

    store = RevisionStore(tmp_path)
    store.commit(_auth("old"), {"password_file": "old"}, expected=None, note=_note())
    before = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*"))
    for step in ("secrets", "config", "manifest", "revision"):

        def fail(name: str, at: str = step) -> None:
            if name == at:
                raise OSError(28, "No space left on device")

        monkeypatch.setattr(revisions, "_checkpoint", fail)
        with pytest.raises(OSError):
            store.commit(_auth("new"), {"password_file": "new"}, expected=1, note=_note())
        assert sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")) == before
        assert store.active_number() == 1


# ---------------------------------------------------------------------------
# The store: immutable revisions, private files, no links, retention
# ---------------------------------------------------------------------------


def test_revisions_are_private_and_never_overwritten(tmp_path: Path) -> None:
    store = RevisionStore(tmp_path)
    one = store.commit(_auth("a"), {"password_file": "s1"}, expected=None, note=_note())
    two = store.commit(_auth("b"), {"password_file": "s2"}, expected=1, note=_note())
    assert (one.revision, two.revision) == (1, 2)
    assert one.secrets == ("backend_password.1",) and two.secrets == ("backend_password.2",)
    assert (tmp_path / "secrets" / "backend_password.1").read_text() == "s1"
    for path in tmp_path.rglob("*"):
        mode = stat.S_IMODE(path.stat().st_mode)
        if path.name in {".lock", ".serving.lock"}:
            continue
        assert mode == (0o700 if path.is_dir() else 0o600), path
    manifest = json.loads((tmp_path / "config" / "revisions" / "1" / "manifest.json").read_text())
    assert {"created_at", "key_id", "reason", "sha256", "publication_revision"} <= set(manifest)
    # A stale writer is refused: a revision is written on the active one only.
    with pytest.raises(AppError) as err:
        store.commit(_auth("c"), {}, expected=1, note=_note())
    assert err.value.code == "conflict"


def test_a_tampered_or_linked_store_is_refused(tmp_path: Path) -> None:
    store = RevisionStore(tmp_path)
    store.commit(_auth("a"), {}, expected=None, note=_note())
    config = store.config_path(1)
    config.write_text(config.read_text() + "\n# edited by hand\n")
    with pytest.raises(RevisionStoreError):
        store.read(1)

    other = tmp_path / "elsewhere"
    store2 = RevisionStore(tmp_path / "h2")
    store2.commit(_auth("a"), {}, expected=None, note=_note())
    shutil.move(str(store2.config_path(1)), str(other))
    os.symlink(other, store2.config_path(1))
    with pytest.raises(RevisionStoreError):
        store2.read(1)

    store3 = RevisionStore(tmp_path / "h3")
    store3.commit(_auth("a"), {}, expected=None, note=_note())
    store3.pointer_path.unlink()
    with pytest.raises(RevisionStoreError):
        store3.pointer()  # revisions without a pointer: never guessed


def test_twenty_revisions_are_kept_and_uncited_secrets_go(tmp_path: Path) -> None:
    store = RevisionStore(tmp_path)
    store.commit(_auth("a"), {"password_file": "first"}, expected=None, note=_note())
    citing = {"backend": {"auth": {"mode": "basic", "password_file": "backend_password.1"}}}
    for n in range(2, KEEP_REVISIONS + 2):
        store.commit(citing, {}, expected=n - 1, note=_note())
        if n <= KEEP_REVISIONS:
            # Still cited by revision 1, still kept.
            assert (tmp_path / "secrets" / "backend_password.1").exists()
    assert store.numbers() == list(range(2, KEEP_REVISIONS + 2))
    # Every later revision cites the same file: it is kept while cited.
    assert (tmp_path / "secrets" / "backend_password.1").exists()
    store.commit(
        {"backend": {"auth": {"mode": "none"}}}, {}, expected=KEEP_REVISIONS + 1, note=_note()
    )
    for n in range(KEEP_REVISIONS + 3, 2 * KEEP_REVISIONS + 3):
        store.commit({"backend": {"auth": {"mode": "none"}}}, {}, expected=n - 1, note=_note())
    assert not (tmp_path / "secrets" / "backend_password.1").exists()
    assert len(store.numbers()) == KEEP_REVISIONS


def test_start_removes_orphans_of_an_interrupted_write(tmp_path: Path) -> None:
    store = RevisionStore(tmp_path)
    store.commit(_auth("a"), {"password_file": "s"}, expected=None, note=_note())
    (tmp_path / "config" / ".stage-abc").mkdir()
    (tmp_path / "config" / "revisions" / "2").mkdir()
    (tmp_path / "secrets" / "backend_password.2").write_text("orphan")
    (tmp_path / "secrets" / "vault_password").write_text("operator")
    removed = store.recover()
    assert sorted(removed) == [
        "config/.stage-abc",
        "config/revisions/2",
        "secrets/backend_password.2",
    ]
    assert (tmp_path / "secrets" / "vault_password").read_text() == "operator"


# ---------------------------------------------------------------------------
# Widening (I-32): every field classified
# ---------------------------------------------------------------------------

# Reviewed: these change nothing of what is exposed, nor to whom.
NEUTRAL_REVIEWED = frozenset(
    {
        "backend.timeout_seconds",
        "backend.max_retries",
        "backend.retry_backoff_seconds",
        "backend.retry_backoff_cap_seconds",
        "backend.retry_deadline_seconds",
        # Reviewed with decision I-53 (lot L8-l): the load sent to the
        # source, which publishes nothing.
        "backend.max_concurrent_requests",
        "backend.circuit_breaker.failure_threshold",
        "backend.circuit_breaker.open_seconds",
        # Reviewed with decision I-60 (lot L8-p): the declared perimeter of
        # the source, which addresses Silene may connect to; it publishes
        # nothing.
        "backend.address_scope",
        "storage.usage_events_retention_days",
        "storage.purge_interval_seconds",
        "mirror.overlap_seconds",
        "mirror.page_size",
        "maintenance.release_check",
        "default_language",
        "publication.revision",
        "publication.suspension_reason",
        "auth.bootstrap_admin_key",
        "backend.auth.password",
        "backend.auth.token",
    }
)

# Reviewed: where Silene keeps its own data (decision I-39). A rollback or
# an import keeps the active value; a field naming a database, directory or
# store Silene owns joins this list, never NEUTRAL_REVIEWED.
INSTALLATION_REVIEWED = frozenset({"storage.sqlite_path"})

# Reviewed: no axis of their own, so any change counts as wider (axis
# ``other``). A new field of AppConfig fails this test until classified.
# The installation fields are among them: carried before the comparison,
# a path that forgot the carry would still never be silent (I-39).
WIDER_BY_DEFAULT = frozenset(
    {
        "storage.sqlite_path",
        "schema_profile",
        "security_profile",
        "profiles",
        "auth.admin_cookie_secure",
        "auth.admin_cookie_samesite",
        "auth.admin_session_ttl_hours",
        "auth.admin_session_idle_timeout_minutes",
        "auth.public_401_lockout_threshold",
        "auth.public_401_lockout_window_seconds",
        "network.public_base_url",
        "network.trusted_proxies",
        "network.allowed_hosts",
        "cors.mode",
        "cors.allow_origins",
        "cors.allow_methods",
        "cors.allow_headers",
        "cache.public_max_age_seconds",
        "cache.enabled",
        "rate_limit.public_max_requests",
        "rate_limit.public_window_seconds",
        "rate_limit.admin_login_max_requests",
        "rate_limit.admin_login_window_seconds",
        # Decision I-61 (lot L8-q): reviewed like the other public limits.
        "rate_limit.public_max_inflight",
        "mirror.max_records",
        "mirror.visibility_max_age_hours",
        "publication.level_override",
        "query_fields.fields",
        "query_fields.date_start",
        "query_fields.date_end",
        "query_fields.date_sort",
        "query_fields.tiebreaker",
        "mapping",
    }
)


def test_every_config_field_is_classified() -> None:
    paths = widening.leaf_paths(AppConfig)
    assert len(paths) == len(set(paths))
    assert widening.NEUTRAL_FIELDS == NEUTRAL_REVIEWED
    assert NEUTRAL_REVIEWED <= set(paths)  # no stale entry
    assert widening.INSTALLATION_FIELDS == INSTALLATION_REVIEWED
    assert INSTALLATION_REVIEWED <= set(paths)
    assert not INSTALLATION_REVIEWED & NEUTRAL_REVIEWED
    kinds = {path: widening.classify_path(path) for path in paths}
    assert {p for p, k in kinds.items() if k == "other"} == WIDER_BY_DEFAULT
    for axis, prefixes in widening.AXIS_FIELDS.items():
        for prefix in prefixes:
            assert any(kinds[p] == axis and p.startswith(prefix) for p in paths), prefix


# ---------------------------------------------------------------------------
# Rollback through the admin API
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _index_serves_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    """The index serves every field, after each reload too: not what is tested here."""
    from app import dependencies
    from app.publication import service
    from tests._fakes import PermissiveCapsAdapter

    container.adapter = PermissiveCapsAdapter()
    monkeypatch.setattr(dependencies, "build_adapter", lambda _cfg: PermissiveCapsAdapter())
    monkeypatch.setattr(service, "verify_backend", lambda _cfg, previous: [])


def _first(config: AppConfig) -> None:
    """Make ``config`` revision 1 (what ``silene init`` or the first start does)."""
    apply_config(config, base=container.config, note=_note("first", "init"))
    assert container.config_revision == 1


def _change(config: AppConfig) -> int:
    apply_config(config, base=container.config, note=_note())
    revision = container.config_revision
    assert revision is not None
    return revision


def _live(**publication: Any) -> AppConfig:
    cfg = published(**publication)
    cfg.auth.admin_cookie_secure = False
    cfg.auth.admin_cookie_samesite = "lax"
    cfg.auth.bootstrap_admin_key = container.config.auth.bootstrap_admin_key
    cfg.storage.sqlite_path = container.config.storage.sqlite_path
    return cfg


def _rollback(client: TestClient, headers: dict[str, str], target: int, **body: Any) -> Any:
    return client.post(f"/admin/v1/config/revisions/{target}/rollback", json=body, headers=headers)


def test_rollback_restores_config_and_secrets_together(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    first = _live()
    first.backend.auth.mode = "basic"
    first.backend.auth.username = "reader"
    first.backend.auth.password = "first-password"
    _first(first)
    second = container.config.model_copy(deep=True)
    second.backend.auth.password = "second-password"
    second.backend.auth.password_file = None
    second.backend.timeout_seconds = 3.0
    assert _change(second) == 2
    assert container.config.backend.auth.resolve_password() == "second-password"

    refused = _rollback(client, admin_headers, 1)
    assert refused.status_code == 409  # another credential: the source axis
    detail = refused.json()["error"]["details"]
    assert detail["confirm"] == "2:1"
    assert [a["axis"] for a in detail["axes"]] == ["source"]

    done = _rollback(client, admin_headers, 1, confirm={"active": 2, "target": "1"})
    assert done.status_code == 200, done.text
    assert done.json()["revision"]["revision"] == 3
    assert done.json()["revision"]["rollback_of"] == 1
    assert container.config_revision == 3
    live = container.config.backend.auth
    assert live.password_file == "backend_password.1"
    assert live.resolve_password() == "first-password"
    assert container.config.backend.timeout_seconds == first.backend.timeout_seconds
    # A restart loads the same pair.
    again = ConfigManager(container.config_manager.home)
    assert again.revision == 3
    assert again.config.backend.auth.resolve_password() == "first-password"

    listed = client.get("/admin/v1/config/revisions", headers=admin_headers).json()
    assert listed["active"] == 3 and [r["revision"] for r in listed["revisions"]] == [3, 2, 1]
    shown = client.get("/admin/v1/config/revisions/2", headers=admin_headers).json()
    assert "second-password" not in json.dumps(shown)
    assert client.get("/admin/v1/config/revisions/9", headers=admin_headers).status_code == 404
    assert _rollback(client, admin_headers, 3).status_code == 400  # the active one
    assert client.get("/admin/v1/config/revisions").status_code == 401


# ---------------------------------------------------------------------------
# The state database is the installation's, never the revision's (I-39)
# ---------------------------------------------------------------------------


def _search_with(client: TestClient, key: str) -> int:
    return client.get("/v1/search?q=x", headers={"x-api-key": key}).status_code


def _moved_database(tmp_path: Path) -> Path:
    """The operator moves the state database (expert form): a copy, then the path."""
    import sqlite3

    moved = tmp_path / "moved" / "state.sqlite3"
    moved.parent.mkdir()
    source = sqlite3.connect(container.store.db_path)
    target = sqlite3.connect(moved)
    try:
        source.backup(target)
    finally:
        source.close()
        target.close()
    change = container.config.model_copy(deep=True)
    change.storage.sqlite_path = str(moved)
    _change(change)
    assert container.store.db_path == moved
    return moved


def test_a_rollback_keeps_the_state_database_and_its_revocations(
    client: TestClient,
    admin_headers: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Revision 1 names a database where a revoked partner key is still valid."""
    monkeypatch.delenv("SILENE_STATE_DB_PATH")  # the configuration says where
    _first(_live())
    first_path = container.config.storage.sqlite_path
    created = client.post("/admin/v1/keys", headers=admin_headers, json={"key_id": "partner"})
    key = created.json()["key"]
    assert _search_with(client, key) == 200
    moved = _moved_database(tmp_path)
    assert container.config_revision == 2
    revoked = client.post("/admin/v1/retirement/revoke-keys", headers=admin_headers)
    assert revoked.status_code == 200 and revoked.json()["revoked"] == ["partner"]
    stopped = client.post("/admin/v1/retirement/stop-jobs", headers=admin_headers)
    assert stopped.status_code == 200, stopped.text
    assert _search_with(client, key) == 401

    with caplog.at_level("WARNING", logger="silene.config.history"):
        done = _rollback(client, admin_headers, 1)  # no confirmation asked
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["comparison"]["widens"] is False
    assert body["installation_kept"] == [
        {"path": "storage.sqlite_path", "kept": str(moved), "named": first_path}
    ]
    (warning,) = [w for w in body["warnings"] if "state database" in w]
    assert str(moved) in warning and first_path in warning and "I-39" in warning
    assert "config_state_path_kept" in caplog.text
    assert container.store.db_path == moved
    assert _search_with(client, key) == 401  # still revoked
    assert container.jobs.halted is not None  # the stop of the synchronisations holds
    stored = container.config_manager.store.load_data(3)
    assert stored["storage"]["sqlite_path"] == str(moved)


def test_the_history_page_says_the_database_stays(
    client: TestClient,
    admin_ui_session: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SILENE_STATE_DB_PATH")
    _first(_live())
    moved = _moved_database(tmp_path)
    page = client.post(
        "/admin/ui/config/history/1/rollback?lang=en", data={"csrf_token": admin_ui_session}
    )
    assert page.status_code == 200, page.text
    assert "The state database stays at" in page.text and str(moved) in page.text
    assert container.store.db_path == moved


def _widen_source(data: dict[str, Any]) -> None:
    data["backend"]["url"] = "http://other-index:9200"


def _widen_access(data: dict[str, Any]) -> None:
    data["publication"]["status"] = "public"


def _widen_scope(data: dict[str, Any]) -> None:
    data["publication"]["scope"]["collections"].append(
        {"id": "maps", "label": "Maps", "predicate": {"field": "type", "values": ["map"]}}
    )


def _widen_fields(data: dict[str, Any]) -> None:
    data["publication"]["fields"]["creators"]["facet"] = True


def _widen_anonymous(data: dict[str, Any]) -> None:
    data["publication"]["anonymous_capabilities"] = ["search", "csv"]


def _widen_oai(data: dict[str, Any]) -> None:
    data["oai"] = {
        "enabled": True,
        "datestamp_field": "modified",
        "repository_identifier": "repo.example.org",
        "admin_email": "oai@example.org",
        "direct_completeness_acknowledged": True,
    }
    data["publication"]["anonymous_capabilities"] = ["search", "oai"]


def _widen_other(data: dict[str, Any]) -> None:
    data["cors"] = {"mode": "allowlist", "allow_origins": ["https://example.org"]}


WIDENINGS = {
    "source": _widen_source,
    "access_mode": _widen_access,
    "scope": _widen_scope,
    "fields": _widen_fields,
    "anonymous_capabilities": _widen_anonymous,
    "oai": _widen_oai,
    "other": _widen_other,
}


def _narrow_data() -> dict[str, Any]:
    data = _live().model_dump(mode="json")
    data["publication"]["status"] = "partners"
    data["publication"]["scope"]["collections"] = [
        {"id": "books", "label": "Books", "predicate": {"field": "type", "values": ["book"]}}
    ]
    return data


def _narrow_base() -> AppConfig:
    return AppConfig.model_validate(_narrow_data())


def _wider(axis: str) -> AppConfig:
    data = _narrow_data()
    WIDENINGS[axis](data)
    return AppConfig.model_validate(data)


@pytest.mark.parametrize("axis", sorted(WIDENINGS))
def test_each_widening_axis_is_refused_without_confirmation(
    axis: str, client: TestClient, admin_headers: dict[str, str]
) -> None:
    _first(_wider(axis))
    assert _change(_narrow_base()) == 2
    before = container.config

    refused = _rollback(client, admin_headers, 1)
    assert refused.status_code == 409, refused.text
    error = refused.json()["error"]
    assert error["code"] == "rollback_widens", error
    assert axis in [a["axis"] for a in error["details"]["axes"]]
    assert container.config is before and container.config_revision == 2

    # A confirmation of another pair is not this one.
    stale = _rollback(client, admin_headers, 1, confirm={"active": 1, "target": "1"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "conflict"

    done = _rollback(client, admin_headers, 1, confirm={"active": 2, "target": "1"})
    assert done.status_code == 200, done.text
    assert axis in done.json()["comparison"]["wider_axes"]


def test_a_narrower_or_neutral_rollback_needs_no_confirmation(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _first(_narrow_base())
    wider = _wider("fields")
    wider.backend.timeout_seconds = 9.0
    assert _change(wider) == 2
    done = _rollback(client, admin_headers, 1)
    assert done.status_code == 200, done.text
    assert done.json()["comparison"]["widens"] is False
    assert container.config.publication.fields["creators"].facet is False

    neutral = container.config.model_copy(deep=True)
    neutral.backend.timeout_seconds = 4.0
    assert _change(neutral) == 4
    assert _rollback(client, admin_headers, 3).status_code == 200


def test_a_confirmation_is_bound_to_the_active_revision(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    wide = _wider("fields")
    _first(wide)
    _change(_narrow_base())
    refused = _rollback(client, admin_headers, 1).json()["error"]["details"]
    assert refused["confirm"] == "2:1"
    # Meanwhile another change lands: the confirmation no longer holds.
    other = container.config.model_copy(deep=True)
    other.backend.timeout_seconds = 7.0
    _change(other)
    late = _rollback(client, admin_headers, 1, confirm={"active": 2, "target": "1"})
    assert late.status_code == 409 and late.json()["error"]["code"] == "conflict"
    assert container.config_revision == 3


def test_a_revision_written_by_another_process_is_a_conflict(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _first(_narrow_base())
    _change(_live(status="partners"))
    store = container.config_manager.store
    store.commit(store.load_data(2), {}, expected=2, note=_note("another process"))
    response = _rollback(client, admin_headers, 1)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "conflict"


def test_publication_revision_only_moves_forward(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    wide = _wider("fields")
    _first(wide)
    r1 = container.config.publication.revision
    _change(_narrow_base())
    r2 = container.config.publication.revision
    assert r2 > r1
    _rollback(client, admin_headers, 1, confirm={"active": 2, "target": "1"})
    r3 = container.config.publication.revision
    assert r3 > r2
    stored = container.config_manager.store.info(3)
    assert stored.publication_revision == r3


# ---------------------------------------------------------------------------
# The active service state is kept (I-32)
# ---------------------------------------------------------------------------


def test_a_suspended_publication_stays_suspended(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _first(_live(status="public"))
    _change(_live(status="partners"))
    suspend("incident 42", base=container.config)
    assert container.config_revision == 3
    done = _rollback(client, admin_headers, 1, confirm={"active": 3, "target": "1"})
    assert done.status_code == 200, done.text
    pub = container.config.publication
    assert pub.status == "suspended"
    assert pub.suspension_reason == "incident 42"
    assert pub.resume_status == "public"  # the mode of revision 1, for later
    resume()
    assert container.config.publication.status == "public"


def test_an_unpublished_instance_stays_unpublished(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    _first(_live(status="public"))
    unpublished = _live()
    unpublished.publication.status = "unpublished"
    _change(unpublished)
    done = _rollback(client, admin_headers, 1)
    assert done.status_code == 200, done.text  # nothing served: not wider
    assert container.config.publication.status == "unpublished"


def test_a_revision_the_active_state_cannot_serve_is_refused(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    undeclared = _live()
    undeclared.publication.status = "unpublished"
    undeclared.publication.scope.visibility.strategy = "undeclared"
    undeclared.publication.scope.visibility.evidence = None
    _first(undeclared)
    _change(_live(status="public"))
    response = _rollback(client, admin_headers, 1)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "target_unservable"
    assert container.config_revision == 2


# ---------------------------------------------------------------------------
# DP-12: a request keeps its revision; OPS-02: a job records it
# ---------------------------------------------------------------------------


def test_a_pinned_request_keeps_its_revision_across_a_rollback() -> None:
    _first(_live(status="public"))
    _change(_live(status="partners"))
    token = container.pin()
    try:
        assert container.config_revision == 2
        history.rollback(1, confirm=history.Confirmation(active=2, target="1"))
        # The request that started under revision 2 still reads revision 2.
        assert container.config_revision == 2
        assert container.config.publication.status == "partners"
    finally:
        container.unpin(token)
    assert container.config_revision == 3
    assert container.config.publication.status == "public"


def test_a_job_records_the_revision_it_was_submitted_under(tmp_path: Path) -> None:
    from app.jobs.executor import JobExecutor, JobRepository
    from app.storage.sqlite_store import SQLiteStore

    store = SQLiteStore(tmp_path / "jobs.sqlite3")
    store.initialize()
    revision = {"n": 4}
    executor = JobExecutor(
        JobRepository(store), start_thread=False, config_revision=lambda: revision["n"]
    )
    executor.register("sync", lambda job: None)  # type: ignore[arg-type,return-value]
    job = executor.submit("sync", "s")
    revision["n"] = 5
    assert executor.repository.get(job.id).config_revision == 4
    assert executor.repository.get(job.id).as_dict()["config_revision"] == 4
    store.close()

    _first(_live())
    assert container.jobs.submit("mirror_sync", "source-1").config_revision == 1


def test_a_job_caught_by_an_incompatible_revision_stops(tmp_path: Path) -> None:
    import httpx

    from app.storage.sqlite_store import SQLiteStore
    from app.store.mirror import MirrorStore
    from tests.security.test_v1_l3_sync import (
        Harness,
        Repository,
        _config,
        _list_records,
        _record,
    )

    state = SQLiteStore(tmp_path / "state-sync.sqlite3")
    state.initialize()
    mirror = MirrorStore(tmp_path / "mirror.sqlite3")
    repo = Repository(
        {
            None: _list_records([_record("oai:1", "Un")], token="p2"),
            "p2": _list_records([_record("oai:2", "Deux")], token=""),
        }
    )
    h = Harness(state, mirror, _config(), repo)
    original = repo.handler

    def change_on_second_page(request: httpx.Request) -> httpx.Response:
        if dict(request.url.params).get("resumptionToken") == "p2":
            # A rollback to a revision that reads an engine, not the mirror.
            h.config = published({"backend": {"type": "elasticsearch"}})
        return original(request)

    repo.handler = change_on_second_page  # type: ignore[method-assign]
    job = h.oai("full")
    assert job.state == "failed"
    assert job.error_code == "config_changed"
    assert mirror.active_generation("source-1") is None  # never continued
    state.close()
    mirror.close()


# ---------------------------------------------------------------------------
# The seed (I-31)
# ---------------------------------------------------------------------------


@pytest.fixture
def fresh_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """An empty SILENE_HOME a "restart" reads from disk."""
    home = tmp_path / "fresh"
    home.mkdir()
    monkeypatch.setenv("SILENE_HOME", str(home))
    monkeypatch.delenv("SILENE_CONFIG_SEED", raising=False)
    yield home


def _restart(monkeypatch: pytest.MonkeyPatch, home: Path) -> ConfigManager:
    """What a start does: read the disk, then :func:`history.startup`."""
    manager = ConfigManager(home)
    monkeypatch.setattr(
        container,
        "_state",
        replace(
            container._state,
            config_manager=manager,
            config=manager.config,
            config_revision=manager.revision,
        ),
    )
    history.startup()
    return container.config_manager


def _seed(tmp_path: Path, data: dict[str, Any], *, sqlite: Path) -> Path:
    seed = tmp_path / "seed" / "silene.yaml"
    seed.parent.mkdir(exist_ok=True)
    body = {**data, "storage": {"sqlite_path": str(sqlite)}}
    seed.write_text(SEED_HEADER + yaml.safe_dump(body))
    return seed


def test_the_seed_creates_revision_1_then_is_only_reported(
    tmp_path: Path,
    fresh_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sqlite = tmp_path / "state.sqlite3"
    seed = _seed(tmp_path, {"publication": PUBLIC_SURFACE}, sqlite=sqlite)
    monkeypatch.setenv("SILENE_CONFIG_SEED", str(seed))
    manager = _restart(monkeypatch, fresh_home)
    assert manager.revision == 1
    assert manager.store.info(1).origin == "seed"
    assert manager.config.publication.status == "public"
    assert history.history_state()["seed"]["changed"] is False  # type: ignore[index]

    # Suspended in the console, then the seed changes and Silene restarts.
    suspend("incident", base=container.config)
    seed.write_text(SEED_HEADER + yaml.safe_dump({"storage": {"sqlite_path": str(sqlite)}}))
    with caplog.at_level("WARNING", logger="silene.config.history"):
        manager = _restart(monkeypatch, fresh_home)
    assert "config_seed_changed" in caplog.text
    assert manager.revision == 2
    assert manager.config.publication.status == "suspended"  # never undone by a restart
    state = history.history_state()
    assert state["seed"]["changed"] is True  # type: ignore[index]

    # An explicit import applies it, under the active service state.
    result = history.import_file(reason="seed reviewed")
    assert result["revision"]["origin"] == "import"  # type: ignore[index]
    assert container.config_revision == 3
    assert container.config.publication.status == "suspended"
    assert history.history_state()["seed"]["changed"] is False  # type: ignore[index]


def test_an_import_that_widens_needs_the_pair(
    tmp_path: Path,
    fresh_home: Path,
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sqlite = tmp_path / "state.sqlite3"
    seed = _seed(tmp_path, {"publication": {**PUBLIC_SURFACE, "status": "partners"}}, sqlite=sqlite)
    monkeypatch.setenv("SILENE_CONFIG_SEED", str(seed))
    _restart(monkeypatch, fresh_home)
    seed.write_text(
        SEED_HEADER
        + yaml.safe_dump({"publication": PUBLIC_SURFACE, "storage": {"sqlite_path": str(sqlite)}})
    )
    refused = client.post("/admin/v1/config/import", json={}, headers=admin_headers)
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["code"] == "import_widens"
    sha = error["details"]["target"]
    assert error["details"]["confirm"] == f"1:{sha}"
    assert container.config_revision == 1
    done = client.post(
        "/admin/v1/config/import",
        json={"confirm": {"active": 1, "target": sha}},
        headers=admin_headers,
    )
    assert done.status_code == 200, done.text
    assert container.config.publication.status == "public"
    # The API takes no path: only the declared seed is imported.
    extra = client.post(
        "/admin/v1/config/import", json={"path": "/etc/passwd"}, headers=admin_headers
    )
    assert extra.status_code == 422


def test_import_without_a_seed_is_refused(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SILENE_CONFIG_SEED", raising=False)
    _first(_live())
    response = client.post("/admin/v1/config/import", json={}, headers=admin_headers)
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "seed_not_declared"


def test_a_seed_behind_a_link_is_read(
    tmp_path: Path, fresh_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A Kubernetes ConfigMap is a chain of links (..data/silene.yaml).
    real = _seed(tmp_path, {"default_language": "fr"}, sqlite=tmp_path / "s.sqlite3")
    link = tmp_path / "configmap" / "silene.yaml"
    link.parent.mkdir()
    os.symlink(real, link)
    monkeypatch.setenv("SILENE_CONFIG_SEED", str(link))
    manager = _restart(monkeypatch, fresh_home)
    assert manager.revision == 1 and manager.config.default_language == "fr"
    # The seed is imported unpublished: a fresh seed never publishes unchecked.
    assert manager.config.publication.status == "unpublished"


def test_the_legacy_file_becomes_revision_1_and_is_set_aside(
    tmp_path: Path, fresh_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy = fresh_home / "config" / "silene.yaml"
    legacy.parent.mkdir()
    body = {
        "storage": {"sqlite_path": str(tmp_path / "state.sqlite3")},
        "publication": {**PUBLIC_SURFACE, "status": "partners"},
    }
    legacy.write_text(yaml.safe_dump(body))
    manager = _restart(monkeypatch, fresh_home)
    assert manager.revision == 1
    assert manager.store.info(1).origin == "legacy"
    assert manager.config.publication.status == "partners"  # as it was served
    assert not legacy.exists()
    assert (fresh_home / "config" / "silene.yaml.imported").exists()
    # Restarted again: the same revision, nothing imported twice.
    assert _restart(monkeypatch, fresh_home).revision == 1


def test_the_renamed_variable_refuses_the_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SILENE_CONFIG_PATH", str(tmp_path / "silene.yaml"))
    with pytest.raises(AppError) as err:
        ConfigManager(tmp_path)
    assert err.value.code == "config_path_renamed"
    assert "SILENE_CONFIG_SEED" in err.value.message


# ---------------------------------------------------------------------------
# The History page
# ---------------------------------------------------------------------------


def test_the_history_page_rolls_back_after_a_confirmation(
    client: TestClient, admin_ui_session: str
) -> None:
    wide = _wider("fields")
    _first(wide)
    _change(_narrow_base())
    page = client.get("/admin/ui/config/history")
    assert page.status_code == 200
    assert 'action="/admin/ui/config/history/1/rollback"' in page.text

    asked = client.post(
        "/admin/ui/config/history/1/rollback",
        data={"csrf_token": admin_ui_session, "reason": "back"},
    )
    assert asked.status_code == 409
    assert 'name="confirm_active" value="2"' in asked.text, asked.text[-3000:]
    assert container.config_revision == 2

    done = client.post(
        "/admin/ui/config/history/1/rollback",
        data={
            "csrf_token": admin_ui_session,
            "confirm_active": "2",
            "confirm_target": "1",
            "reason": "back",
        },
    )
    assert done.status_code == 200, done.text
    assert container.config_revision == 3
    assert container.config_manager.store.info(3).reason == "back"
    # Without the CSRF token, nothing.
    refused = client.post("/admin/ui/config/history/1/rollback", data={})
    assert refused.status_code in {400, 403}
    assert container.config_revision == 3


# ---------------------------------------------------------------------------
# silene config (a real process)
# ---------------------------------------------------------------------------


def _silene(home: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    environ = {k: v for k, v in os.environ.items() if not k.startswith("SILENE_")}
    environ.update(SILENE_HOME=str(home), **env)
    return subprocess.run(
        [sys.executable, "-m", "app", *args],
        cwd=REPO,
        env=environ,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_the_cli_lists_rolls_back_and_imports(tmp_path: Path) -> None:
    home = tmp_path / "cli-home"
    seed = tmp_path / "seed.yaml"
    seed.write_text(yaml.safe_dump({"default_language": "fr"}))
    env = {"SILENE_CONFIG_SEED": str(seed)}
    init = _silene(home, "init", **env)
    assert init.returncode == 0, init.stderr
    status = json.loads(_silene(home, "config", "status", "--json", **env).stdout)
    assert status["active"] == 1 and status["seed"]["changed"] is False

    seed.write_text(yaml.safe_dump({"default_language": "en", "cors": {"mode": "allowlist"}}))
    status = json.loads(_silene(home, "config", "status", "--json", **env).stdout)
    assert status["seed"]["changed"] is True

    refused = _silene(home, "config", "import", "--json", **env)
    assert refused.returncode == 3, refused.stdout + refused.stderr
    details = json.loads(refused.stdout)["details"]
    assert [a["axis"] for a in details["axes"]] == ["other"]
    applied = _silene(
        home, "config", "import", "--json", "--confirm-widening", details["confirm"], **env
    )
    assert applied.returncode == 0, applied.stdout + applied.stderr

    # cors has no axis of its own: any change of it counts as wider.
    back = _silene(home, "config", "rollback", "1", "--reason", "undo", **env)
    assert back.returncode == 3 and "--confirm-widening 2:1" in back.stderr
    back = _silene(
        home,
        "config",
        "rollback",
        "1",
        "--json",
        "--reason",
        "undo",
        "--confirm-widening",
        "2:1",
        **env,
    )
    assert back.returncode == 0, back.stdout + back.stderr
    listed = json.loads(_silene(home, "config", "revisions", "--json", **env).stdout)
    assert listed["active"] == 3
    assert [r["origin"] for r in listed["revisions"]] == ["rollback", "import", "seed"]
    assert listed["revisions"][0]["reason"] == "undo"

    old = _silene(home, "start", SILENE_CONFIG_PATH=str(seed))
    assert old.returncode == 2 and "SILENE_CONFIG_SEED" in old.stderr


def test_the_cli_commands_in_process(capsys: pytest.CaptureFixture[str]) -> None:
    from app import cli

    def run(*argv: str) -> int:
        args = cli.build_parser().parse_args(list(argv))
        return int(args.func(args))

    assert run("config", "revisions") == 0
    assert "No configuration revision yet" in capsys.readouterr().out
    wide = _wider("fields")
    _first(wide)
    _change(_narrow_base())
    assert run("config", "revisions") == 0
    listing = capsys.readouterr().out.splitlines()
    assert listing[0].startswith("*    2") and "change" in listing[0]
    assert run("config", "status") == 0
    assert json.loads(capsys.readouterr().out)["active"] == 2

    assert run("config", "rollback", "1") == 3
    err = capsys.readouterr().err
    assert "Wider on: fields" in err and "--confirm-widening 2:1" in err
    assert run("config", "rollback", "1", "--confirm-widening", "nonsense") == 4
    capsys.readouterr()
    assert run("config", "rollback", "1", "--confirm-widening", "2:1", "--json") == 0
    assert json.loads(capsys.readouterr().out)["revision"]["revision"] == 3
    assert run("config", "import", "--json") == 4  # no seed declared
    assert json.loads(capsys.readouterr().out)["code"] == "seed_not_declared"


def test_an_import_never_moves_the_state_database(tmp_path: Path) -> None:
    """``silene config import`` of a file naming another path, or the same one written
    otherwise (relative against absolute): the database stays, the warning says so."""
    home = tmp_path / "import-home"
    assert _silene(home, "init").returncode == 0
    active = json.loads(_silene(home, "print-paths").stdout)["state_db_path"]
    assert Path(active).is_absolute()

    elsewhere = tmp_path / "elsewhere.sqlite3"
    for number, named in ((2, str(elsewhere)), (3, "data/silene_state.sqlite3")):
        file = tmp_path / f"import-{number}.yaml"
        file.write_text(yaml.safe_dump({"storage": {"sqlite_path": named}}))
        done = _silene(home, "config", "import", str(file), "--json")
        assert done.returncode == 0, done.stdout + done.stderr  # nothing to confirm
        result = json.loads(done.stdout)
        assert result["revision"]["revision"] == number
        assert result["installation_kept"] == [
            {"path": "storage.sqlite_path", "kept": active, "named": named}
        ]
        assert any("state database stays at" in w for w in result["warnings"])
        stored = yaml.safe_load(
            (home / "config" / "revisions" / str(number) / "silene.yaml").read_text()
        )
        assert stored["storage"]["sqlite_path"] == active
        assert json.loads(_silene(home, "print-paths").stdout)["state_db_path"] == active
    assert not elsewhere.exists()


def test_a_rollback_after_a_restore_keeps_the_restored_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The archive's revisions name the other home's path; a rollback to one keeps ours."""
    from app.update import backup

    for name in ("SILENE_STATE_DB_PATH", "SILENE_MIRROR_DB_PATH"):
        monkeypatch.delenv(name, raising=False)
    other = tmp_path / "other"
    monkeypatch.setenv("SILENE_HOME", str(other))
    store = RevisionStore(other)
    other_db = str(other / "data" / "silene_state.sqlite3")
    for language in ("fr", "en"):
        store.commit(
            {"default_language": language, "storage": {"sqlite_path": other_db}},
            {},
            expected=store.active_number(),
            note=_note(language),
        )
    layout = backup.Layout.of(other)
    layout.state_db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(layout.state_db)
    conn.execute("CREATE TABLE mark (v TEXT)")
    conn.execute("INSERT INTO mark VALUES ('restored')")
    conn.commit()
    conn.close()
    archive = backup.create(layout, label="other", kind="manual")

    home = tmp_path / "here"
    assert _silene(home, "backup", "restore", str(archive), "--json").returncode == 0
    ours = json.loads(_silene(home, "print-paths").stdout)["state_db_path"]
    assert ours != other_db and Path(ours).parent.parent == home
    back = _silene(home, "config", "rollback", "1", "--json")
    assert back.returncode == 0, back.stdout + back.stderr
    result = json.loads(back.stdout)
    assert result["installation_kept"][0]["named"] == other_db
    assert json.loads(_silene(home, "print-paths").stdout)["state_db_path"] == ours
    conn = sqlite3.connect(ours)
    try:
        assert conn.execute("SELECT v FROM mark").fetchone()[0] == "restored"
    finally:
        conn.close()


def test_the_cli_refuses_to_write_while_a_server_runs(tmp_path: Path) -> None:
    from app.config.revisions import ServingLock

    home = tmp_path / "cli-home"
    assert _silene(home, "init").returncode == 0
    assert _silene(home, "init", "--force").returncode == 0
    lock = ServingLock(home / "config")
    assert lock.acquire(shared=True)
    try:
        refused = _silene(home, "config", "rollback", "1", "--json")
        assert refused.returncode == 4
        assert json.loads(refused.stdout)["code"] == "config_service_running"
    finally:
        lock.release()


# ---------------------------------------------------------------------------
# Deployment: the data directory is writable, the seed is not in it
# ---------------------------------------------------------------------------


def test_k8s_keeps_the_whole_home_on_a_volume_and_the_seed_outside() -> None:
    docs = [
        d for d in yaml.safe_load_all((REPO / "deploy" / "k8s" / "silene.yaml").read_text()) if d
    ]
    deployment = next(d for d in docs if d["kind"] == "Deployment")
    pod = deployment["spec"]["template"]["spec"]
    container_spec = pod["containers"][0]
    env = {e["name"]: e.get("value") for e in container_spec["env"]}
    assert "SILENE_CONFIG_PATH" not in env
    assert env["SILENE_HOME"] == "/var/lib/silene"
    assert env["SILENE_CONFIG_SEED"] == "/etc/silene/seed/silene.yaml"
    mounts = {m["mountPath"]: m for m in container_spec["volumeMounts"]}
    volumes = {v["name"]: v for v in pod["volumes"]}
    home = mounts["/var/lib/silene"]
    assert "persistentVolumeClaim" in volumes[home["name"]]
    assert not home.get("readOnly") and not home.get("subPath")
    seed = mounts["/etc/silene/seed"]
    assert seed["readOnly"] is True and "configMap" in volumes[seed["name"]]
    assert container_spec["securityContext"]["readOnlyRootFilesystem"] is True
    # Nothing else is mounted inside the home (it would shadow the revisions).
    assert [p for p in mounts if p.startswith("/var/lib/silene/")] == []


def test_compose_keeps_the_home_on_a_volume_and_the_seed_read_only() -> None:
    compose = yaml.safe_load((REPO / "docker-compose.yml").read_text())
    service = compose["services"]["silene"]
    environment = service["environment"]
    joined = "\n".join(environment) if isinstance(environment, list) else json.dumps(environment)
    assert "SILENE_CONFIG_PATH" not in joined
    assert "SILENE_CONFIG_SEED=/etc/silene/seed.yaml" in joined
    volumes = service["volumes"]
    assert any(str(v).endswith(":/var/lib/silene") for v in volumes)
    assert any(str(v).endswith(":/etc/silene/seed.yaml:ro") for v in volumes)


def test_the_old_variable_is_named_only_to_refuse_it() -> None:
    allowed = {
        "app/config/seed.py",
        "tests/unit/test_cli.py",
        "tests/unit/test_persistence.py",
        "tests/security/test_v1_l6b_revisions.py",
        "docs/decisions-v1.md",
        "docs/plan-v1.md",
        "docs/specs/silene-v1.md",
        "docs/audit/conformite-v1.md",
        "CHANGELOG.md",
        "INSTALL.md",
        "README.md",
    }
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True
    ).stdout.split()
    offenders = []
    for name in tracked:
        path = REPO / name
        if name in allowed or not path.is_file() or path.suffix in {".png", ".ico", ".icns"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if "SILENE_CONFIG_PATH" in text:
            offenders.append(name)
    assert offenders == []
