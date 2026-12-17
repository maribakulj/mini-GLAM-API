from __future__ import annotations

import os
import tempfile

# Pin env vars before any app modules load so the container doesn't
# generate a sidecar file under the repo working tree.
os.environ.setdefault("SILENE_BOOTSTRAP_ADMIN_KEY", "test-admin-key-abcdefghijklmnop")
# One home per process: xdist workers inherit the controller's environment,
# and a shared home made workers race on the same config file.
if os.environ.get("PYTEST_XDIST_WORKER") or "SILENE_HOME" not in os.environ:
    os.environ["SILENE_HOME"] = tempfile.mkdtemp(prefix="silene-test-home-")

import pytest
from fastapi.testclient import TestClient

from app.auth.api_keys import ApiKeyManager
from app.config.revisions import RevisionStore
from app.dependencies import container
from app.mappers.schema_mapper import SchemaMapper
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.inflight import InflightLimiter
from app.rate_limit.limiter import InMemoryRateLimiter
from app.rate_limit.lockout import PublicAuthLockout
from app.storage.sqlite_store import SQLiteStore
from tests._fakes import FakeAdapter, PermissiveCapsAdapter
from tests._publication import published

# Env vars that a test may monkey-patch in isolation but that leak into
# the next test's container rebuild if not wiped. Listed explicitly so
# the autouse fixture has a complete teardown contract — adding a new
# env-var knob means adding it here too.
_LEAKY_ENV_VARS = (
    "SILENE_OTEL_ENDPOINT",
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "SILENE_METRICS_TOKEN",
    "SILENE_RATE_LIMIT_REDIS_URL",
    "SILENE_API_KEY_PEPPER",
    "SILENE_CSRF_SIGNING_KEY",
)


@pytest.fixture(autouse=True)
def reset_container(tmp_path, monkeypatch) -> None:
    # Scrub optional-feature env vars so a test that set one does not
    # contaminate the container rebuild performed by the next test.
    for var in _LEAKY_ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    # The container keeps one job executor for its life (a reload never
    # replaces it): each test starts from a fresh one, stopped first so the
    # previous test's job ends against its own state database.
    previous_jobs = container._jobs
    container._jobs = None
    if previous_jobs is not None:
        previous_jobs.stop(timeout=1.0)
    # Any configuration a test builds from scratch resolves its state
    # database to this test's own file: a reload must never reach a store
    # shared with other tests or xdist workers.
    monkeypatch.setenv("SILENE_STATE_DB_PATH", str(tmp_path / "state.sqlite3"))
    # Each test has its own home, so its configuration revisions (and the
    # secrets they cite, read under SILENE_HOME/secrets) are its own: a
    # reload writes a revision there, never in a store shared with other
    # tests (lot L6-b).
    home = tmp_path / "home"
    monkeypatch.setenv("SILENE_HOME", str(home))
    manager = container.config_manager
    monkeypatch.setattr(manager, "home", home)
    monkeypatch.setattr(manager, "store", RevisionStore(home))
    monkeypatch.setattr(manager, "revision", None)
    monkeypatch.setattr(manager, "pending", None)

    # Reset the tracing singleton. Pre-Sprint-10 this was only possible
    # via ``sys.modules.pop("app.tracing")``, which re-ran every module
    # side-effect and leaked state to later tests in the same worker.
    from app.tracing import reset_for_tests as reset_tracing

    reset_tracing()

    container.adapter = FakeAdapter()
    container.support_assessment = None
    # The desktop launcher's in-memory flag (decision I-28) never leaks
    # from a launcher test into the next one.
    monkeypatch.setattr(container, "_desktop_loopback_bind", None)
    # A configuration that serves records is checked against its index
    # before it applies (lot L1). A new backend is reached through
    # ``capability_check.build_adapter``: tests that are not about that
    # check get an index serving every field; R2.16 tests patch it again.
    from app.admin_ui import capability_check

    monkeypatch.setattr(capability_check, "build_adapter", lambda _cfg: PermissiveCapsAdapter())
    container.rate_limiter = InMemoryRateLimiter()
    # Decision I-61: no place of a previous test's requests is kept.
    container.public_inflight = InflightLimiter()
    container.login_rate_limiter = InMemoryRateLimiter(max_requests=1000, window_seconds=60)
    # Published by default: most tests exercise the public surfaces. The
    # unpublished fresh install has its own tests (INS-05).
    cfg = published()
    # TestClient talks http://, so secure cookies would never round-trip.
    cfg.auth.admin_cookie_secure = False
    cfg.auth.admin_cookie_samesite = "lax"
    # Deterministic admin key for tests without requiring a sidecar file.
    cfg.auth.bootstrap_admin_key = "test-admin-key-abcdefghijklmnop"
    # A reload rebuilds the store from this path: keep it the test's own
    # database so sessions and keys survive a configuration change.
    cfg.storage.sqlite_path = str(tmp_path / "state.sqlite3")
    container.config = cfg
    container.store = SQLiteStore(tmp_path / "state.sqlite3")
    container.store.initialize()
    container.api_keys = ApiKeyManager(container.store, cfg.auth.bootstrap_admin_key)
    container.mapper = SchemaMapper(cfg)
    container.policy = QueryPolicyEngine(cfg)
    # The 401 lockout lives outside the state snapshot: reset it too so a
    # test that locks "testclient" out cannot leak into the next one.
    container.public_lockout = PublicAuthLockout(
        threshold=cfg.auth.public_401_lockout_threshold,
        window_seconds=cfg.auth.public_401_lockout_window_seconds,
    )
    yield


@pytest.fixture()
def client() -> TestClient:
    from app.main import app

    return TestClient(app)


@pytest.fixture()
def admin_headers() -> dict[str, str]:
    return {"x-api-key": container.api_keys.default_admin_key}


@pytest.fixture()
def admin_ui_session(client: TestClient, admin_headers: dict[str, str]) -> str:
    """Log in through the admin UI and return the CSRF token for POSTs.

    All state-changing UI handlers require ``csrf_token`` (form field or
    ``X-CSRF-Token`` header). Tests that exercise those endpoints should
    submit the returned value.
    """
    from app.admin_ui.auth import _csrf_for_session

    response = client.post(
        "/admin/login",
        data={"api_key": admin_headers["x-api-key"]},
        follow_redirects=False,
    )
    assert response.status_code == 303
    session_token = client.cookies.get("silene_admin_session")
    assert session_token, "login should set the session cookie"
    return _csrf_for_session(session_token)
