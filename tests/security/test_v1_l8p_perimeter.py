"""Lot L8-p: the egress perimeter is declared, never learned (decision I-60; SEC-11).

The class a source's host must have comes from what the administrator
typed or confirmed, never from the first DNS answer of a new client:

1. a qualified name, not confirmed, whose *first* resolution is internal
   is refused, with no connection and so no ``Authorization`` header,
   by every new client (start, revision, job, detection);
2. confirmed internal: only the internal addresses of an answer are
   tried; a public answer is refused (``public_not_expected``);
3. ``localhost``, a name without a dot, ``.internal``, ``.local``,
   ``.home.arpa`` and literal addresses are admitted without a question;
4. a public name that later resolves internal is refused (rebinding);
5. special addresses are refused even confirmed internal;
6. configuration: ``address_scope`` refused in a ``mirror`` block, with a
   public literal address, and a special literal address refused;
7. the ``import_sources`` migration; the synchronisation job and the
   OAI-PMH importer open their client within the source's perimeter;
8. the console asks once, before anything is sent; "yes" records
   ``address_scope: internal`` (the browser suite does it in a browser);
9. a call to ``source_client`` without ``perimeter`` does not pass mypy.
"""

from __future__ import annotations

import sqlite3
import subprocess
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpcore
import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.factory import build_adapter
from app.config.models import AppConfig, BackendAuthConfig
from app.connectors import detection
from app.connectors.errors import ConnectorError
from app.dependencies import container
from app.network import egress
from app.network.egress import (
    DestinationGuard,
    DestinationRefused,
    GuardedBackend,
    Perimeter,
    expected_class,
    preflight,
    source_client,
)
from app.storage.migrations import MIGRATIONS, migrate
from tests._publication import published

ROOT = Path(__file__).resolve().parents[2]
NAME = "catalogue.example.org"
SECRET = "perimeter-canary-password"

# ---------------------------------------------------------------------------
# Helpers: a simulated resolver, a recording network backend, a local server
# ---------------------------------------------------------------------------


class _Resolver:
    def __init__(self, table: dict[str, list[str]]) -> None:
        self.table = table
        self.asked: list[str] = []

    def __call__(self, host: str, port: int) -> list[str]:
        self.asked.append(host)
        if host not in self.table:
            raise OSError("no such name")
        return list(self.table[host])


class _Backend(httpcore.NetworkBackend):
    """Records the connections instead of opening them."""

    def __init__(self) -> None:
        self.connected: list[str] = []

    def connect_tcp(self, host: str, port: int, *args: Any, **kwargs: Any) -> Any:
        self.connected.append(host)
        return httpcore.MockStream([])


def _guarded(
    table: dict[str, list[str]], perimeter: Perimeter | None = None
) -> tuple[GuardedBackend, _Backend]:
    inner = _Backend()
    guard = DestinationGuard(perimeter or Perimeter(), _Resolver(table))
    return GuardedBackend(guard, inner), inner


class _Recorder(BaseHTTPRequestHandler):
    seen: list[dict[str, str]]

    def log_message(self, *_: Any) -> None:
        return

    def do_GET(self) -> None:
        type(self).seen.append(dict(self.headers))
        body = b'{"version": {"number": "8.15.3"}, "tagline": "You Know, for Search"}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_GET


@contextmanager
def _server() -> Iterator[tuple[int, list[dict[str, str]]]]:
    handler = type("Recorder", (_Recorder,), {"seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], handler.seen
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def name_to_loopback(monkeypatch: pytest.MonkeyPatch) -> _Resolver:
    """Every client built inside Silene resolves ``NAME`` to loopback."""
    resolver = _Resolver({NAME: ["127.0.0.1"], "localhost": ["127.0.0.1"]})
    monkeypatch.setattr(egress, "system_resolver", resolver)
    return resolver


def _basic() -> BackendAuthConfig:
    return BackendAuthConfig(
        mode="basic", username="reader", password_env="SILENE_BACKEND_L8P_SECRET"
    )


# ---------------------------------------------------------------------------
# 1. A qualified name whose first resolution is internal: refused
# ---------------------------------------------------------------------------


def test_the_first_resolution_of_a_new_guard_decides_nothing() -> None:
    for _ in range(3):  # a new guard each time: nothing was learned before
        backend, inner = _guarded({NAME: ["10.0.0.5"]})
        with pytest.raises(DestinationRefused) as refused:
            backend.connect_tcp(NAME, 9200)
        assert inner.connected == []
        assert refused.value.details == {
            "reason": "destination_refused",
            "why": "internal_not_confirmed",
            "address_class": "internal",
        }


def test_every_new_client_refuses_it_before_any_header(
    name_to_loopback: _Resolver, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SILENE_BACKEND_L8P_SECRET", SECRET)
    with _server() as (port, seen):
        url = f"http://{NAME}:{port}"
        # Start and a new revision: the factory builds a new adapter each time.
        for _ in range(2):
            config = AppConfig.model_validate({"backend": {"type": "elasticsearch", "url": url}})
            adapter = build_adapter(config)
            assert adapter.ready() is False
            adapter.client.close()  # type: ignore[attr-defined]
        # An adapter with credentials, as the console's probe builds it.
        adapter = ElasticsearchAdapter(url, "records", auth_config=_basic(), max_retries=0)
        with pytest.raises(ConnectorError) as raised:
            adapter.detect()
        assert raised.value.details["why"] == "internal_not_confirmed"
        # A synchronisation job, with a new client per page.
        task = _task(url, "auto")
        with task.client_factory() as client, pytest.raises(DestinationRefused):
            client.get(url)
        # Detection, which opens its own client: an explicit refusal.
        with pytest.raises(DestinationRefused):
            detection.detect(url)
    assert seen == []  # no request, so no Authorization header, ever arrived


# ---------------------------------------------------------------------------
# 2. Confirmed internal
# ---------------------------------------------------------------------------


def test_confirmed_internal_tries_only_the_internal_addresses() -> None:
    perimeter = Perimeter.of(f"https://{NAME}", "internal")
    backend, inner = _guarded({NAME: ["203.0.113.5", "10.0.0.5"]}, perimeter)
    backend.connect_tcp(NAME, 443)
    assert inner.connected == ["10.0.0.5"]


def test_confirmed_internal_refuses_a_public_answer_before_any_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    perimeter = Perimeter.of(f"https://{NAME}", "internal")
    backend, inner = _guarded({NAME: ["203.0.113.5"]}, perimeter)
    with pytest.raises(DestinationRefused) as refused:
        backend.connect_tcp(NAME, 443)
    assert inner.connected == []
    assert refused.value.details["why"] == "public_not_expected"
    # Through an adapter with credentials: nothing reaches a server.
    monkeypatch.setenv("SILENE_BACKEND_L8P_SECRET", SECRET)
    monkeypatch.setattr(egress, "system_resolver", _Resolver({NAME: ["203.0.113.5"]}))
    adapter = ElasticsearchAdapter(
        f"https://{NAME}", "records", auth_config=_basic(), address_scope="internal"
    )
    with pytest.raises(ConnectorError) as raised:
        adapter.detect()
    assert raised.value.details["why"] == "public_not_expected"
    assert SECRET not in f"{raised.value.message} {raised.value.details}"


def test_a_confirmed_name_reaches_the_server_with_its_name(
    name_to_loopback: _Resolver,
) -> None:
    with _server() as (port, seen):
        url = f"http://{NAME}:{port}"
        perimeter = Perimeter.of(url, "internal")
        with source_client(perimeter=perimeter, timeout=5) as client:
            assert client.get(url).status_code == 200
    assert seen[0]["Host"] == f"{NAME}:{port}"
    assert egress.address_class(client, NAME) == "internal"


# ---------------------------------------------------------------------------
# 3. Internal by their name, without a question
# ---------------------------------------------------------------------------

BY_NAME = ["localhost", "elasticsearch", "es.internal", "nas.local", "x.home.arpa"]


@pytest.mark.parametrize("host", [*BY_NAME, "10.0.0.5", "::1", "[::1]", "api.localhost"])
def test_internal_by_its_name_or_address(host: str) -> None:
    assert expected_class(host) == "internal"
    address = "::1" if "::1" in host else "10.0.0.5"
    backend, inner = _guarded({host.strip("[]"): [address]})
    backend.connect_tcp(host.strip("[]"), 80)
    assert inner.connected == [address]
    assert preflight(f"http://{host}/", resolver=_Resolver({host.strip("[]"): [address]})) == "ok"


@pytest.mark.parametrize(
    "host", [NAME, "catalogue.lan", "intranet.corp", "elasticsearch.", "es.internal.example.org"]
)
def test_any_other_name_is_public_until_confirmed(host: str) -> None:
    assert expected_class(host) == "public"
    assert expected_class(host, "internal") == "internal"
    answer = _Resolver({host: ["10.0.0.5"]})
    assert preflight(f"http://{host}/", resolver=answer) == "needs_confirmation"
    assert preflight(f"http://{host}/", "internal", resolver=answer) == "ok"


def test_preflight_sends_nothing(name_to_loopback: _Resolver) -> None:
    with _server() as (port, seen):
        assert preflight(f"http://{NAME}:{port}") == "needs_confirmation"
        assert preflight(f"http://{NAME}:{port}", "internal") == "ok"
    assert seen == []
    assert name_to_loopback.asked == [NAME, NAME]


def test_a_name_that_does_not_resolve_is_left_to_the_connection() -> None:
    assert preflight("http://nowhere.invalid/", resolver=_Resolver({})) == "ok"


# ---------------------------------------------------------------------------
# 4. Rebinding
# ---------------------------------------------------------------------------


def test_a_public_name_rebound_to_an_internal_address_is_refused() -> None:
    answers = [["93.184.216.34"], ["127.0.0.1"]]
    inner = _Backend()
    guard = DestinationGuard(Perimeter(), lambda host, port: answers.pop(0))
    backend = GuardedBackend(guard, inner)
    backend.connect_tcp(NAME, 443)
    with pytest.raises(DestinationRefused) as refused:
        backend.connect_tcp(NAME, 443)
    assert inner.connected == ["93.184.216.34"]
    assert refused.value.details["why"] == "internal_not_confirmed"


# ---------------------------------------------------------------------------
# 5. Special addresses, even confirmed internal
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("address", ["169.254.169.254", "fe80::1", "fd00:ec2::254"])
def test_special_addresses_are_refused_even_confirmed_internal(address: str) -> None:
    # As the answer for a confirmed name...
    perimeter = Perimeter.of(f"http://{NAME}", "internal")
    backend, inner = _guarded({NAME: [address, "10.0.0.5"]}, perimeter)
    with pytest.raises(DestinationRefused) as refused:
        backend.connect_tcp(NAME, 80)
    assert refused.value.details["why"] == "special_address"
    # ... and as a literal host, never even resolved.
    resolver = _Resolver({})
    literal = Perimeter.of(f"http://[{address}]" if ":" in address else f"http://{address}")
    guard = DestinationGuard(literal, resolver)
    with pytest.raises(DestinationRefused):
        GuardedBackend(guard, inner).connect_tcp(address, 80)
    assert inner.connected == [] and resolver.asked == []
    shown = f"[{address}]" if ":" in address else address
    assert preflight(f"http://{shown}/", "internal") == "refused"


# ---------------------------------------------------------------------------
# 6. Configuration
# ---------------------------------------------------------------------------


def test_the_scope_is_refused_in_a_mirror_block() -> None:
    with pytest.raises(ValidationError, match="address_scope"):
        AppConfig.model_validate({"backend": {"type": "mirror", "address_scope": "internal"}})
    assert AppConfig.model_validate({"backend": {"type": "mirror"}}).backend.address_scope == (
        "auto"
    )


def test_internal_with_a_public_literal_address_contradicts_itself() -> None:
    with pytest.raises(ValidationError, match="contradicts"):
        AppConfig.model_validate(
            {"backend": {"url": "http://203.0.113.5:9200", "address_scope": "internal"}}
        )
    for url in ("http://10.0.0.5:9200", f"http://{NAME}:9200"):
        backend = AppConfig.model_validate(
            {"backend": {"url": url, "address_scope": "internal"}}
        ).backend
        assert backend.address_scope == "internal"


@pytest.mark.parametrize("url", ["http://169.254.169.254", "http://[fe80::1]:9200"])
def test_a_special_literal_address_is_refused_by_the_configuration(url: str) -> None:
    with pytest.raises(ValidationError, match="reserved address"):
        AppConfig.model_validate({"backend": {"url": url}})


def test_only_auto_and_internal_exist() -> None:
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"backend": {"address_scope": "public"}})
    with pytest.raises(ValueError):
        Perimeter.of(f"http://{NAME}", "public")


def test_changing_the_scope_alone_keeps_the_credentials() -> None:
    from app.config.credential_binding import bind_backend_credentials

    live = published(
        {
            "backend": {
                "url": "https://es.example.org",
                "auth": {"mode": "basic", "username": "u", "password": "p"},
            }
        }
    )
    candidate = live.model_copy(deep=True)
    candidate.backend.address_scope = "internal"
    bound = bind_backend_credentials(live, candidate)
    assert bound.backend.auth.password == "p"


# ---------------------------------------------------------------------------
# 7. Import sources: migration, job and importer
# ---------------------------------------------------------------------------


def test_the_migration_adds_the_scope_to_existing_sources() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    with conn:
        conn.execute(
            "CREATE TABLE schema_version (version INTEGER PRIMARY KEY, name TEXT NOT NULL, "
            "applied_at TEXT NOT NULL)"
        )
        for migration in MIGRATIONS:
            if migration.version >= 20:
                continue
            migration.apply(conn)
            conn.execute(
                "INSERT INTO schema_version VALUES (?, ?, 'then')",
                (migration.version, migration.name),
            )
        conn.execute(
            "INSERT INTO import_sources(label, kind, url, schema_profile, created_at) "
            "VALUES ('old', 'oaipmh', 'http://oai.example.org', 'library', 'then')"
        )
    with conn:
        ran = migrate(conn)
    assert [m.version for m in ran] == [20]
    row = conn.execute("SELECT address_scope FROM import_sources").fetchone()
    assert row["address_scope"] == "auto"


def test_the_store_keeps_the_scope_of_a_source() -> None:
    src = container.store.add_import_source(
        label="intranet", kind="oaipmh", url=f"https://{NAME}/oai", address_scope="internal"
    )
    assert container.store.get_import_source(src.id).address_scope == "internal"  # type: ignore[union-attr]
    assert container.store.set_import_source_address_scope(src.id, "auto")
    assert container.store.get_import_source(src.id).address_scope == "auto"  # type: ignore[union-attr]
    with pytest.raises(ValueError):
        container.store.add_import_source(label="x", kind="oaipmh", url="u", address_scope="x")


def _task(url: str, scope: str) -> Any:
    from app.sync.task import MirrorSyncTask

    src = container.store.add_import_source(
        label="source", kind="oaipmh", url=url, address_scope=scope
    )
    job = SimpleNamespace(
        source_id=f"source-{src.id}",
        params={"mode": "full", "url": url, "address_scope": "auto"},
    )
    return MirrorSyncTask(job, store=None, config=lambda: container.config)  # type: ignore[arg-type]


def test_the_job_opens_its_client_within_the_sources_perimeter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.sync.task as task_module

    seen: list[Perimeter] = []

    def capture(*, perimeter: Perimeter, **_: Any) -> httpx.Client:
        seen.append(perimeter)
        return httpx.Client()

    monkeypatch.setattr(task_module, "source_client", capture)
    url = f"https://{NAME}/oai"
    task = _task(url, "internal")
    task.client_factory().close()
    # Read from the source as it stands, not from the job's parameters.
    assert seen == [Perimeter(frozenset({NAME}))]
    number = int(task.job.source_id.removeprefix("source-"))
    container.store.set_import_source_address_scope(number, "auto")
    task.client_factory().close()
    assert seen[-1] == Perimeter()


def test_the_oai_importer_opens_its_client_within_the_sources_perimeter(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.importers.oaipmh as oaipmh

    seen: list[Perimeter] = []

    def capture(*, perimeter: Perimeter, **_: Any) -> httpx.Client:
        seen.append(perimeter)
        return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))

    monkeypatch.setattr(oaipmh, "source_client", capture)
    monkeypatch.setattr(egress, "system_resolver", _Resolver({NAME: ["10.0.0.5"]}))
    body = {"label": "intranet", "kind": "oaipmh", "url": f"https://{NAME}/oai"}
    refused = client.post("/admin/v1/imports", json=body, headers=admin_headers)
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"] == {
        "field": "address_scope",
        "why": "internal_not_confirmed",
    }
    created = client.post(
        "/admin/v1/imports", json={**body, "address_scope": "internal"}, headers=admin_headers
    )
    assert created.status_code == 201, created.text
    assert created.json()["address_scope"] == "internal"
    client.post(f"/admin/v1/imports/{created.json()['id']}/identify", headers=admin_headers)
    assert seen == [Perimeter(frozenset({NAME}))]
    from app.admin_api.imports import pull_params

    src = container.store.get_import_source(created.json()["id"])
    assert pull_params(src)["address_scope"] == "internal"


def test_the_console_form_asks_for_the_box(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress, "system_resolver", _Resolver({NAME: ["10.0.0.5"]}))
    form = {
        "csrf_token": admin_ui_session,
        "label": "intranet",
        "kind": "oaipmh",
        "url": f"https://{NAME}/oai",
        "metadata_prefix": "oai_dc",
    }
    refused = client.post("/admin/ui/imports/add", data=form)
    assert refused.status_code == 400
    assert "Internal network server (intranet)" in refused.text
    assert container.store.list_import_sources() == []
    added = client.post("/admin/ui/imports/add", data={**form, "address_scope": "internal"})
    assert added.status_code == 200, added.text
    (src,) = container.store.list_import_sources()
    assert src.address_scope == "internal"


# ---------------------------------------------------------------------------
# 8. The console asks once, before anything is sent
# ---------------------------------------------------------------------------


def test_the_wizard_asks_before_any_request_then_records_the_answer(
    client: TestClient, admin_ui_session: str, name_to_loopback: _Resolver
) -> None:
    client.post("/admin/ui/setup/start", data={"csrf_token": admin_ui_session})
    with _server() as (port, seen):
        form = {
            "csrf_token": admin_ui_session,
            "backend_type": "elasticsearch",
            "backend_url": f"http://{NAME}:{port}",
            "auth_mode": "none",
            "action": "test",
        }
        asked = client.post("/admin/ui/setup/backend", data=form)
        assert asked.status_code == 200, asked.text
        assert 'id="perimeter-question"' in asked.text
        assert "Is it your server?" in asked.text
        assert seen == []  # nothing before the answer
        answered = client.post(
            "/admin/ui/setup/backend",
            data={**form, "action": "confirm_internal", "pending_action": "test"},
        )
        assert answered.status_code == 200, answered.text
        assert 'id="perimeter-question"' not in answered.text
        assert 'id="perimeter-confirmed"' in answered.text
        assert len(seen) >= 1  # the test ran once answered
        # Asked once: the same host keeps its answer.
        again = client.post(
            "/admin/ui/setup/backend", data={**form, "action": "next"}, follow_redirects=False
        )
        assert again.status_code == 303
    from app.admin_ui.setup_service import SetupDraftService, draft_to_config

    draft, _ = SetupDraftService(container.store).load("admin")
    assert draft.backend["address_scope"] == "internal"
    draft.visibility = {"strategy": "verified_public_surface", "evidence": "public records only"}
    assert draft_to_config(draft).backend.address_scope == "internal"
    # Another host starts again from ``auto``.
    client.post(
        "/admin/ui/setup/backend",
        data={**form, "backend_url": "http://localhost:9", "action": "next"},
    )
    draft, _ = SetupDraftService(container.store).load("admin")
    assert draft.backend["address_scope"] == "auto"


def test_the_assistant_asks_before_any_request(
    client: TestClient, admin_ui_session: str, name_to_loopback: _Resolver
) -> None:
    from tests.security.test_v1_l6f_wizard import _unpublished

    _unpublished()
    with _server() as (port, seen):
        address = f"http://{NAME}:{port}/oai"
        asked = client.post(
            "/admin/ui/setup/connect/detect",
            data={"csrf_token": admin_ui_session, "address": address},
        )
        assert asked.status_code == 200, asked.text
        assert 'id="assistant-perimeter"' in asked.text
        assert seen == []
        answered = client.post(
            "/admin/ui/setup/connect/detect",
            data={"csrf_token": admin_ui_session, "address": address, "address_scope": "internal"},
        )
        assert answered.status_code == 200
        assert 'id="assistant-perimeter"' not in answered.text
        assert seen  # detection ran once answered
    from app.admin_ui.assistant import state as states

    found = states.load().found
    assert found is not None and found.address_scope == "internal"
    assert 'id="assistant-local-network"' in answered.text


def test_the_dashboard_proposes_the_confirmation_then_records_it(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.dashboard import readings

    monkeypatch.setattr(egress, "system_resolver", _Resolver({NAME: ["10.0.0.5"]}))
    live = container.config_manager.config.model_copy(deep=True)
    live.backend.url = f"http://{NAME}:9200"
    container.config = live
    monkeypatch.setattr(container.adapter, "ready", lambda: False)
    check, _ = readings._backend_check(live, readings.datetime.now(readings.timezone.utc))
    assert check.detail == "internal_not_confirmed"
    page = client.get("/admin/ui")
    assert 'id="confirm-internal"' in page.text
    assert 'data-message="source.connection.internal_not_confirmed"' in page.text
    done = client.post(
        "/admin/ui/source/confirm-internal",
        data={"csrf_token": admin_ui_session},
        follow_redirects=False,
    )
    assert done.status_code == 303, done.text
    assert container.config_manager.config.backend.address_scope == "internal"
    pointer = container.config_manager.store.pointer()
    assert pointer is not None
    revision = container.config_manager.store.load_data(pointer.revision)
    assert revision["backend"]["address_scope"] == "internal"


def test_the_start_logs_an_unconfirmed_internal_name(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.adapters import source_load

    events: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(source_load.logger, "warning", lambda e, **kw: events.append((e, kw)))
    monkeypatch.setattr(egress, "system_resolver", _Resolver({NAME: ["10.0.0.5"]}))
    config = AppConfig.model_validate({"backend": {"url": f"http://{NAME}:9200"}})
    assert source_load.log_source_perimeter(config) == "needs_confirmation"
    assert events == [("source_internal_not_confirmed", {"host": NAME})]
    confirmed = AppConfig.model_validate(
        {"backend": {"url": f"http://{NAME}:9200", "address_scope": "internal"}}
    )
    assert source_load.log_source_perimeter(confirmed) == "ok"


# ---------------------------------------------------------------------------
# 9. The perimeter cannot be forgotten
# ---------------------------------------------------------------------------


def test_a_client_without_its_perimeter_does_not_type_check(tmp_path: Path) -> None:
    snippet = tmp_path / "forgets_the_perimeter.py"
    snippet.write_text(
        "from app.network.egress import source_client\n\nclient = source_client(timeout=5.0)\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--cache-dir",
            str(tmp_path / "mypy-cache"),
            "--follow-imports=silent",
            "--no-error-summary",
            str(snippet),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert 'Missing named argument "perimeter" for "source_client"' in result.stdout
