"""Regression tests for the 2026-12 audit (docs/remediation-plan.md).

One section per plan ID. Each test reproduces the failure the audit
demonstrated, so a regression reopens the exact hole that was closed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.dependencies import container
from tests._publication import approve, authorized, open_scope, published

# ---------------------------------------------------------------------------
# Shared helpers (P0.2)
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _private_config_file(tmp_path, monkeypatch):
    """Keep Container.reload() writes out of the worker-shared config file."""
    monkeypatch.setattr(container.config_manager, "path", tmp_path / "silene.yaml")


def create_key(
    client: TestClient,
    admin_headers: dict[str, str],
    key_id: str,
    role: str | None = None,
    capabilities: list[str] | None = None,
) -> str:
    """Mint a key through the admin API and return its raw secret."""
    body: dict[str, Any] = {"key_id": key_id}
    if role is not None:
        body["role"] = role
    if capabilities is not None:
        body["capabilities"] = capabilities
    response = client.post("/admin/v1/keys", json=body, headers=admin_headers)
    assert response.status_code == 201, response.text
    return str(response.json()["key"])


def mock_es_adapter(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    base_url: str = "http://es-internal.corp.local:9200",
    index: str = "records",
) -> ElasticsearchAdapter:
    """Real ElasticsearchAdapter wired to an in-process transport."""
    return ElasticsearchAdapter(
        base_url,
        index,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )


# ---------------------------------------------------------------------------
# C1 — key roles: a consumer key is never an admin credential
# ---------------------------------------------------------------------------


def test_c1_new_keys_default_to_public_role(client, admin_headers):
    create_key(client, admin_headers, "partner")
    listed = client.get("/admin/v1/keys", headers=admin_headers).json()["keys"]
    roles = {k["key_id"]: k["role"] for k in listed}
    assert roles == {"admin": "admin", "partner": "public"}


def test_c1_public_key_is_refused_on_admin_api(client, admin_headers):
    pub = {"x-api-key": create_key(client, admin_headers, "partner")}
    assert client.get("/admin/v1/config", headers=pub).status_code == 403
    assert client.post("/admin/v1/keys", json={"key_id": "x"}, headers=pub).status_code == 403
    rotate = client.patch("/admin/v1/keys/admin", json={"action": "rotate"}, headers=pub)
    assert rotate.status_code == 403
    # The operator's admin key still works afterwards.
    assert client.get("/admin/v1/config", headers=admin_headers).status_code == 200


def test_c1_public_key_cannot_open_admin_ui_session(client, admin_headers):
    secret = create_key(client, admin_headers, "partner")
    response = client.post("/admin/login", data={"api_key": secret}, follow_redirects=False)
    assert response.status_code != 303
    assert not client.cookies.get("silene_admin_session")


def test_c1_public_key_cannot_read_readyz_or_metrics(client, admin_headers, monkeypatch):
    pub = {"x-api-key": create_key(client, admin_headers, "partner")}
    monkeypatch.setenv("SILENE_METRICS_TOKEN", "scrape-token")
    assert client.get("/metrics", headers=pub).status_code == 401
    assert client.get("/metrics", headers=admin_headers).status_code == 200


def test_c1_public_key_still_works_on_public_api(client, admin_headers):
    container.config_manager.config.publication.status = "partners"
    pub = {"x-api-key": create_key(client, admin_headers, "partner")}
    assert client.get("/v1/search", params={"q": "x"}, headers=pub).status_code == 200


def test_c1_admin_can_mint_an_explicit_admin_key(client, admin_headers):
    secret = create_key(client, admin_headers, "ops-2", role="admin")
    assert client.get("/admin/v1/config", headers={"x-api-key": secret}).status_code == 200


def test_c1_migration_demotes_existing_non_bootstrap_keys(tmp_path):
    import sqlite3

    from app.storage.migrations import MIGRATIONS
    from app.storage.sqlite_store import SQLiteStore

    store = SQLiteStore(tmp_path / "legacy.sqlite3")
    conn = sqlite3.connect(store.db_path)
    conn.row_factory = sqlite3.Row
    # Build a v10 database (pre-role) with an admin and a partner key.
    from app.storage import migrations as mig

    mig._ensure_schema_version_table(conn)
    for m in MIGRATIONS:
        if m.version <= 10:
            m.apply(conn)
            conn.execute(
                "INSERT INTO schema_version(version, name, applied_at) VALUES (?, ?, 'x')",
                (m.version, m.name),
            )
    for key_id in ("admin", "partner"):
        conn.execute(
            "INSERT INTO api_keys(key_id, key_hash, prefix, status, created_at) "
            "VALUES (?, ?, 'p', 'active', 'now')",
            (key_id, f"hash-{key_id}"),
        )
    conn.commit()
    conn.close()

    store.initialize()
    roles = {k.key_id: k.role for k in store.list_api_keys()}
    assert roles == {"admin": "admin", "partner": "public"}


# ---------------------------------------------------------------------------
# C2 — identifiers never reach a backend path (lot L1: every lookup is a
# scoped search, the identifier travels whole in the body)
# ---------------------------------------------------------------------------


def _recording_adapter(seen: list[str]) -> ElasticsearchAdapter:
    """Records the identifiers looked up; any path but ``_search`` fails."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        assert path == "/public_idx/_search", path
        clause = json.loads(request.content)["query"]["bool"]["filter"][0]
        seen.append(clause["term"]["id"] if "term" in clause else clause["ids"]["values"][0])
        return httpx.Response(200, json={"hits": {"hits": []}})

    return mock_es_adapter(handler, base_url="http://es:9200", index="public_idx")


def test_c2_record_id_only_travels_in_a_search_body():
    seen: list[str] = []
    adapter = _recording_adapter(seen)
    ids = ("../../hr_private/_doc/1", "abc?_source_includes=secret", "..", "a/b", "a#b")
    for rid in ids:
        assert adapter.get_record(rid, open_scope()) is None
    # ``term`` on the id field, then ``ids``: the identifier is never split.
    assert seen == [rid for rid in ids for _ in range(2)]


def test_c2_public_routes_do_not_escape_the_index(client):
    seen: list[str] = []
    container.adapter = _recording_adapter(seen)
    for rid in ("..%3Fpretty", "%2E%2E", "x%3F_source_includes%3Dsecret"):
        assert client.get(f"/v1/records/{rid}").status_code == 404
        assert client.get(f"/v1/manifest/{rid}").status_code == 404
    assert {"..?pretty", "..", "x?_source_includes=secret"} <= set(seen)


def test_p4_1_slash_bearing_ids_reach_the_adapter_whole(client):
    """ARK/Handle ids hold ``/``: they must route, then stay whole."""
    seen: list[str] = []
    container.adapter = _recording_adapter(seen)
    assert client.get("/v1/records/ark:/12148/btv1b").status_code == 404
    assert client.get("/v1/manifest/a/b/c").status_code == 404
    assert client.get("/v1/records/../../hr_private/_doc/1").status_code in {400, 404}
    assert seen[:4] == ["ark:/12148/btv1b", "ark:/12148/btv1b", "a/b/c", "a/b/c"]


def test_p4_1_metrics_label_hides_the_convertor(client, admin_headers):
    container.config_manager.config.publication.status = "public"
    container.adapter = _recording_adapter([])
    client.get("/v1/records/x/y")
    body = client.get("/metrics", headers=admin_headers).text
    assert 'endpoint="/v1/records/{record_id}"' in body
    assert ":recordid" not in body


def test_c2_oai_getrecord_cannot_reach_another_index(client):
    seen: list[str] = []
    container.adapter = _recording_adapter(seen)
    container.config_manager.config.publication.status = "public"
    container.config_manager.config.oai.enabled = True
    container.config_manager.config.publication.anonymous_capabilities = ["search", "oai"]
    container.config_manager.config.oai.datestamp_field = "modified"
    response = client.get(
        "/v1/oai",
        params={
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": "oai:silene.invalid:../../hr_private/_doc/1",
        },
    )
    assert "idDoesNotExist" in response.text
    assert seen == ["../../hr_private/_doc/1", "../../hr_private/_doc/1"]


def test_c2_record_id_policy_rejects_control_chars_and_oversize(client):
    container.config_manager.config.publication.status = "public"
    assert client.get("/v1/records/a%0Ab").status_code == 400
    assert client.get("/v1/records/" + "x" * 513).status_code == 400


# ---------------------------------------------------------------------------
# C3 — OAI-PMH is opt-in and obeys the public auth mode + rate limit
# ---------------------------------------------------------------------------

_OAI_LIST = {"verb": "ListRecords", "metadataPrefix": "oai_dc"}


def test_c3_oai_is_disabled_by_default(client):
    assert container.config_manager.config.oai.enabled is False
    response = client.get("/v1/oai", params=_OAI_LIST)
    assert response.status_code == 404
    assert "<record>" not in response.text


def test_c3_oai_requires_a_key_in_api_key_required_mode(client, admin_headers):
    container.config_manager.config.oai.enabled = True
    container.config_manager.config.publication.anonymous_capabilities = ["search", "oai"]
    container.config_manager.config.oai.datestamp_field = "modified"
    container.config_manager.config.publication.status = "partners"
    assert client.get("/v1/oai", params=_OAI_LIST).status_code == 401
    # A partner key harvests only with the ``oai`` capability (lot L1).
    searcher = {"x-api-key": create_key(client, admin_headers, "searcher")}
    assert client.get("/v1/oai", params=_OAI_LIST, headers=searcher).status_code == 403
    pub = {"x-api-key": create_key(client, admin_headers, "harvester", capabilities=["oai"])}
    ok = client.get("/v1/oai", params=_OAI_LIST, headers=pub)
    assert ok.status_code == 200 and "<record>" in ok.text


def test_c3_oai_is_rate_limited(client):
    from app.rate_limit.limiter import InMemoryRateLimiter

    container.config_manager.config.oai.enabled = True

    container.config_manager.config.publication.anonymous_capabilities = ["search", "oai"]

    container.config_manager.config.oai.datestamp_field = "modified"
    container.config_manager.config.publication.status = "public"
    container.rate_limiter = InMemoryRateLimiter(max_requests=2, window_seconds=60)
    codes = [client.get("/v1/oai", params=_OAI_LIST).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


# ---------------------------------------------------------------------------
# Discovery D-1 — every shipped configuration must load
# ---------------------------------------------------------------------------


def test_d1_shipped_example_configs_validate():
    from pathlib import Path

    import yaml

    from app.config.models import AppConfig

    root = Path(__file__).resolve().parents[2]
    docs = [
        yaml.safe_load((root / "examples" / "config.yaml").read_text()),
        yaml.safe_load((root / "examples" / "config.docker.yaml").read_text()),
    ]
    for manifest in yaml.safe_load_all((root / "deploy" / "k8s" / "silene.yaml").read_text()):
        if manifest and manifest.get("kind") == "ConfigMap":
            for value in manifest.get("data", {}).values():
                docs.append(yaml.safe_load(value))
    assert len(docs) >= 3
    for data in docs:
        AppConfig.model_validate(data)


def test_d1_bare_yaml_off_is_read_as_cors_off():
    from app.config.models import CorsConfig

    assert CorsConfig.model_validate({"mode": False}).mode == "off"


# ---------------------------------------------------------------------------
# C4 — stored backend credentials never follow a new backend origin
# ---------------------------------------------------------------------------


def _with_basic_auth(url: str = "http://es-prod.internal:9200", **auth: Any) -> None:
    cfg = container.config_manager.config
    cfg.backend.url = url
    payload = {"mode": "basic", "username": "elastic", "password": "ProdPassw0rd"}
    payload.update(auth)
    from app.config.models import BackendAuthConfig

    cfg.backend.auth = BackendAuthConfig.model_validate(payload)


def _config_payload(**backend_overrides: Any) -> dict[str, Any]:
    data = container.config_manager.config.model_dump(mode="python")
    data["backend"].update(backend_overrides)
    return data


def test_c4_api_rejects_new_origin_with_carried_over_credentials(client, admin_headers):
    _with_basic_auth()
    masked = client.get("/admin/v1/config", headers=admin_headers).json()
    assert masked["backend"]["auth"]["password"] == "***"
    masked["backend"]["url"] = "http://attacker.example:9200"
    response = client.put("/admin/v1/config", json=masked, headers=admin_headers)
    assert response.status_code == 400
    assert "re-enter the backend credentials" in response.json()["error"]["message"]
    live = container.config_manager.config
    assert live.backend.url == "http://es-prod.internal:9200"
    assert live.backend.auth.password == "ProdPassw0rd"


def test_c4_env_reference_cannot_be_redirected(client, admin_headers):
    _with_basic_auth(password=None, password_env="SILENE_BACKEND_PASSWORD")
    payload = _config_payload(url="https://attacker.example")
    response = client.put("/admin/v1/config", json=payload, headers=admin_headers)
    assert response.status_code == 400


def test_c4_new_origin_with_fresh_inline_credentials_is_accepted(client, admin_headers):
    _with_basic_auth()
    payload = _config_payload(url="http://es-new.internal:9200")
    payload["backend"]["auth"]["password"] = "NewClusterPassword"
    response = client.put("/admin/v1/config", json=payload, headers=admin_headers)
    assert response.status_code == 200
    assert container.config_manager.config.backend.url == "http://es-new.internal:9200"


def test_c4_masked_round_trip_on_same_origin_keeps_the_real_secret(client, admin_headers):
    _with_basic_auth()
    masked = client.get("/admin/v1/config", headers=admin_headers).json()
    masked["backend"]["index"] = "records_v2"
    assert client.put("/admin/v1/config", json=masked, headers=admin_headers).status_code == 200
    assert container.config_manager.config.backend.auth.password == "ProdPassw0rd"
    assert container.config_manager.config.backend.index == "records_v2"


def test_c4_admin_ui_form_cannot_move_credentials(client, admin_ui_session):
    _with_basic_auth()
    cfg = container.config_manager.config
    response = client.post(
        "/admin/ui/config",
        data={
            "csrf_token": admin_ui_session,
            "backend_url": "http://attacker.example:9200",
            "backend_index": cfg.backend.index,
            "security_profile": cfg.security_profile,
            "sqlite_path": cfg.storage.sqlite_path,
        },
    )
    assert response.status_code == 400
    assert "re-enter the backend credentials" in response.text
    assert container.config_manager.config.backend.url == "http://es-prod.internal:9200"


# ---------------------------------------------------------------------------
# P2.1 — behind a trusted proxy, the 401 lockout keys on the real client
# ---------------------------------------------------------------------------

_PROXY_SCRIPT = """
import os, sys
sys.path.insert(0, os.environ["REPO_ROOT"])
from fastapi.testclient import TestClient
from app.main import app
from app.dependencies import container
from tests._fakes import FakeAdapter
container.adapter = FakeAdapter()
c = TestClient(app)
for _ in range(3):
    assert c.get("/v1/search?q=x", headers={"x-api-key": "bad",
                 "x-forwarded-for": "6.6.6.6"}).status_code == 401
attacker = c.get("/v1/search?q=x", headers={"x-api-key": "bad", "x-forwarded-for": "6.6.6.6"})
partner = container.api_keys.create("partner").key
innocent = c.get("/v1/search?q=x", headers={"x-api-key": partner,
                 "x-forwarded-for": "1.2.3.4"})
print(attacker.status_code, innocent.status_code)
"""


def test_p21_lockout_uses_forwarded_client_ip(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    config = tmp_path / "silene.yaml"
    config.write_text(
        "proxy:\n  trusted_proxies: ['testclient']\n"
        "auth:\n  public_401_lockout_threshold: 3\n"
        "publication:\n  status: partners\n  scope:\n    visibility:\n"
        "      strategy: verified_public_surface\n      evidence: synthetic test index\n"
    )
    env = {
        **os.environ,
        "SILENE_HOME": str(tmp_path / "home"),
        "SILENE_CONFIG_PATH": str(config),
        "SILENE_BOOTSTRAP_ADMIN_KEY": "proxy-test-admin-key-0123456789",
        "SILENE_SCHEDULER": "off",
        "REPO_ROOT": str(Path(__file__).resolve().parents[2]),
    }
    result = subprocess.run(
        [sys.executable, "-c", _PROXY_SCRIPT],
        env=env,
        # The state DB path is still CWD-relative (plan P3.12): isolate it.
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    attacker, innocent = result.stdout.strip().splitlines()[-1].split()
    assert attacker == "429"  # the attacker's own IP is locked out
    assert innocent == "200"  # ...but nobody else behind the proxy is


# ---------------------------------------------------------------------------
# P2.2 — public errors never describe the backend; dates are validated
# ---------------------------------------------------------------------------


def _es_answering(status: int, body: Any = None) -> ElasticsearchAdapter:
    return mock_es_adapter(
        lambda request: httpx.Response(status, json=body or {"error": "boom"}),
        index="secret_index_v3",
    )


def test_p22_invalid_date_is_a_400_and_never_reaches_backend(client):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"hits": {"hits": []}})

    container.adapter = mock_es_adapter(handler)
    approve(container.config_manager.config, "date", filter=True)
    response = client.get("/v1/search", params={"q": "x", "date_from": "not-a-date"})
    assert response.status_code == 400
    assert response.json()["error"]["details"]["parameter"] == "date_from"
    assert calls == []
    assert client.get("/v1/search", params={"q": "x", "date_to": "2024-13-01"}).status_code == 400
    swapped = client.get("/v1/search", params={"q": "x", "date_from": "1900", "date_to": "1800"})
    assert swapped.status_code == 400
    ok = client.get("/v1/search", params={"q": "x", "date_from": "1800", "date_to": "1900-06"})
    assert ok.status_code == 200


def test_p22_backend_4xx_is_502_without_backend_details(client):
    container.adapter = _es_answering(400)
    container.config_manager.config.publication.status = "public"
    response = client.get("/v1/search", params={"q": "x"})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "backend_rejected_request"
    assert "es-internal" not in response.text and "secret_index_v3" not in response.text


def test_p22_backend_5xx_is_503_without_details(client):
    container.adapter = _es_answering(500)
    container.config_manager.config.publication.status = "public"
    response = client.get("/v1/search", params={"q": "x"})
    assert response.status_code == 503
    assert response.json()["error"]["details"] == {}
    assert "es-internal" not in response.text and "secret_index_v3" not in response.text


def test_p22_non_json_backend_body_is_502_not_500(client):
    container.adapter = mock_es_adapter(lambda r: httpx.Response(200, text="<html>proxy</html>"))
    container.config_manager.config.publication.status = "public"
    response = client.get("/v1/search", params={"q": "x"})
    assert response.status_code == 502


def test_p22_admin_surfaces_keep_5xx_details(client, admin_headers):
    container.adapter = _es_answering(500)
    response = client.post("/admin/v1/setup/detect", headers=admin_headers)
    assert response.status_code == 503
    assert response.json()["error"]["details"] == {"status_code": 500}


# ---------------------------------------------------------------------------
# P2.3 — one messy document never turns a search into a 500
# ---------------------------------------------------------------------------


class _DocsAdapter:
    def __init__(self, docs: list[dict[str, Any]]) -> None:
        self.docs = docs

    def search(self, query: Any) -> dict[str, Any]:
        hits = [{"_source": d, "sort": [1, "a"]} for d in self.docs]
        return {"hits": {"total": {"value": len(hits)}, "hits": hits}}

    def extract_facets(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {}

    def get_record(self, record_id: str, scope: Any) -> dict[str, Any] | None:
        return self.docs[0] if self.docs else None


def test_p23_multivalued_and_numeric_values_are_coerced(client):
    from app.config.models import FieldMapping

    cfg = container.config_manager.config
    cfg.publication.status = "public"
    cfg.mapping["subjects"] = FieldMapping(source="subject", mode="direct")
    cfg.mapping["collection"] = FieldMapping(source="fonds", mode="direct")
    approve(cfg, "subjects", "collection")
    container.adapter = _DocsAdapter(
        [
            {"id": 42, "type": ["book", "print"], "title": ["Titre", "Title"]},
            {"id": "b", "type": "map", "subject": "Cartes", "fonds": "Fonds Dupont"},
        ]
    )
    response = client.get("/v1/search", params={"q": "x"})
    assert response.status_code == 200, response.text
    first, second = response.json()["results"]
    assert first["id"] == "42" and first["type"] == "book"
    assert first["title"] == "Titre; Title"
    assert second["subjects"] == ["Cartes"]
    assert second["collection"]["label"] == "Fonds Dupont"
    assert client.get("/v1/records/42").status_code == 200


def test_p23_unrecoverable_record_is_an_explicit_502(client):
    container.config_manager.config.publication.status = "public"
    container.adapter = _DocsAdapter([{"type": "book", "title": "no id"}])
    response = client.get("/v1/search", params={"q": "x"})
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "bad_gateway"


def test_p23_coercion_unit_cases():
    from app.mappers.coercion import coerce_for_model
    from app.schemas.record import Record

    dropped: list[str] = []
    out = coerce_for_model(
        Record,
        {"id": [7, 8], "creators": "Solo", "media": {"url": "x"}, "date": "vers 1880"},
        dropped,
    )
    assert out["id"] == "7"
    assert out["creators"] == ["Solo"]
    assert out["media"] == [{"url": "x"}]
    assert out["date"] == {"display": "vers 1880"}
    assert dropped == []
    dropped = []
    out = coerce_for_model(Record, {"title": {"nested": "object"}}, dropped)
    assert "title" not in out and dropped == ["title"]


# ---------------------------------------------------------------------------
# P2.4 — a setup OTP is redeemable exactly once, even under concurrency
# ---------------------------------------------------------------------------


def test_p24_setup_otp_single_use_under_concurrency(tmp_path):
    import threading

    from app.storage.sqlite_store import SQLiteStore

    for _trial in range(10):
        store = SQLiteStore(tmp_path / f"otp-{_trial}.sqlite3")
        store.initialize()
        token = store.create_setup_otp("admin")
        barrier = threading.Barrier(16)
        results: list[str | None] = []
        lock = threading.Lock()

        def redeem(store: SQLiteStore = store, token: str = token, barrier=barrier) -> None:
            barrier.wait()
            value = store.consume_setup_otp(token)
            with lock:
                results.append(value)

        threads = [threading.Thread(target=redeem) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results.count("admin") == 1, results


# ---------------------------------------------------------------------------
# P2.5 — reload is build -> persist -> swap; wizard publish merges
# ---------------------------------------------------------------------------


def test_p25_failed_reload_changes_nothing(tmp_path):
    manager = container.config_manager
    manager.save(manager.config)  # materialize the YAML in the private path
    yaml_before = manager.path.read_text()
    adapter_before = container.adapter
    candidate = manager.config.model_copy(deep=True)
    candidate.publication.status = "partners"
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("file, not a directory")
    candidate.storage.sqlite_path = str(blocker / "state.sqlite3")

    with pytest.raises(OSError):
        container.reload(candidate)

    assert manager.path.read_text() == yaml_before
    assert container.config_manager.config.publication.status == "public"
    assert container.adapter is adapter_before


def test_p25_config_save_is_atomic_and_private(tmp_path):
    import stat

    manager = container.config_manager
    manager.save(manager.config)
    assert stat.S_IMODE(manager.path.stat().st_mode) == 0o600
    assert [p.name for p in manager.path.parent.iterdir() if p.name.startswith(".")] == []


def test_p25_wizard_publish_keeps_settings_it_does_not_own():
    from app.admin_ui.setup_service import SetupDraft, draft_to_config
    from app.config.models import AppConfig

    live = AppConfig()
    live.default_language = "fr"
    live.auth.public_401_lockout_threshold = 5
    live.auth.admin_session_idle_timeout_minutes = 60
    live.backend.timeout_seconds = 3.0
    live.storage.usage_events_retention_days = 7
    live.oai.enabled = True
    live.publication.anonymous_capabilities = ["search", "oai"]
    live.oai.datestamp_field = "modified"
    live.oai.repository_identifier = "repo.example.org"
    live.oai.admin_email = "oai@example.org"
    live.auth.bootstrap_admin_key = "kept-bootstrap-key-0123456789"

    draft = SetupDraft()
    draft.visibility = {"strategy": "verified_public_surface", "evidence": "synthetic test index"}
    draft.backend = {"type": "elasticsearch", "url": "http://es:9200", "auth": {"mode": "none"}}
    draft.source = {"index": "records_v2"}
    published = draft_to_config(draft, preserve=live)

    assert published.default_language == "fr"
    assert published.auth.public_401_lockout_threshold == 5
    assert published.auth.admin_session_idle_timeout_minutes == 60
    assert published.backend.timeout_seconds == 3.0
    assert published.storage.usage_events_retention_days == 7
    assert published.oai.enabled is True
    assert published.auth.bootstrap_admin_key == "kept-bootstrap-key-0123456789"
    assert published.backend.index == "records_v2"


def test_p25_wizard_without_backend_answer_keeps_live_credentials():
    from app.admin_ui.setup_service import SetupDraft, draft_to_config
    from app.config.models import AppConfig, BackendAuthConfig

    live = AppConfig()
    live.backend.auth = BackendAuthConfig(
        mode="basic", username="u", password_env="SILENE_BACKEND_PW"
    )
    draft = SetupDraft()
    draft.visibility = {"strategy": "verified_public_surface", "evidence": "synthetic test index"}
    published = draft_to_config(draft, preserve=live)
    assert published.backend.auth.mode == "basic"
    assert published.backend.auth.password_env == "SILENE_BACKEND_PW"


# ---------------------------------------------------------------------------
# P2.6 — the wizard never persists the first key's secret; stale drafts expire
# ---------------------------------------------------------------------------


def _seed_keys_step_draft() -> None:
    container.store.save_setup_draft(
        "admin",
        {
            "backend": {"type": "elasticsearch", "url": "http://x", "auth": {"mode": "none"}},
            "source": {"index": "records"},
            "security_profile": "prudent",
            "publication_status": "public",
            "visibility": {
                "strategy": "verified_public_surface",
                "evidence": "synthetic test index, public records only",
            },
        },
        "keys",
    )


def test_p26_first_key_secret_not_persisted_nor_rerendered(
    client: TestClient, admin_ui_session: str
) -> None:
    import sqlite3

    _seed_keys_step_draft()
    resp = client.post(
        "/admin/ui/setup/keys",
        data={"csrf_token": admin_ui_session, "action": "create", "key_id": "partner_p26"},
    )
    assert resp.status_code == 200
    # Secret shown exactly once, on the creation response.
    marker = "<code>"
    assert marker in resp.text
    shown = resp.text.split(marker, 1)[1].split("</code>", 1)[0]
    assert len(shown) >= 20

    # Not in the persisted draft, in any column.
    db_path = container.store.db_path
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT payload FROM setup_drafts").fetchall()
    assert rows
    assert all(shown not in row[0] for row in rows)

    # Not re-rendered when the step is reloaded.
    again = client.get("/admin/ui/setup/keys")
    assert again.status_code == 200
    assert shown not in again.text
    assert "partner_p26" in again.text


def test_p26_expired_setup_drafts_are_purged() -> None:
    import sqlite3

    container.store.save_setup_draft("admin", {"source": {"index": "old"}}, "backend")
    with sqlite3.connect(container.store.db_path) as conn:
        conn.execute(
            "UPDATE setup_drafts SET updated_at = ? WHERE key_id = 'admin'",
            ("2000-01-01T00:00:00+00:00",),
        )
    assert container.store.load_setup_draft("admin") is None
    container.store.save_setup_draft("admin", {"source": {"index": "fresh"}}, "backend")
    assert container.store.purge_expired_setup_drafts() == 0
    assert container.store.load_setup_draft("admin") is not None


# ---------------------------------------------------------------------------
# P2.7 — UI "Run now" runs off the event loop and goes through container.ingest
# ---------------------------------------------------------------------------


def test_p27_ui_run_now_uses_threadpool_and_container_ingest(
    imports_enabled: None,
    client: TestClient,
    admin_ui_session: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import app.importers as importers

    seen: dict[str, Any] = {}

    def fake_run_import(source: Any, *, bulk_index: Any) -> Any:
        try:
            asyncio.get_running_loop()
            seen["on_loop"] = True
        except RuntimeError:
            seen["on_loop"] = False
        bulk_index([{"id": "p27", "type": "object", "title": "x"}])
        return importers.ImportDispatchResult(1, 0, None)

    monkeypatch.setattr(importers, "run_import", fake_run_import)
    src = container.store.add_import_source(
        label="p27", kind="oaipmh", url="https://oai.example.org/oai"
    )
    resp = client.post(f"/admin/ui/imports/{src.id}/run", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 200, resp.text
    assert seen["on_loop"] is False
    assert [d["id"] for d in container.adapter.stored] == ["p27"]


# ---------------------------------------------------------------------------
# P2.8 — backend writes are disabled by default (D1)
# ---------------------------------------------------------------------------


class _WriteSpy:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, docs: list[dict[str, Any]]) -> tuple[int, int]:
        self.calls += 1
        return len(docs), 0


def test_p28_default_config_disables_imports() -> None:
    from app.config.models import AppConfig

    assert AppConfig().imports.enabled is False


def test_p28_no_write_path_reaches_bulk_index_by_default(
    client: TestClient,
    admin_headers: dict[str, str],
    admin_ui_session: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import datetime, timedelta, timezone

    from app.errors import AppError
    from app.scheduler import Scheduler

    spy = _WriteSpy()
    monkeypatch.setattr(container.adapter, "bulk_index", spy)
    src = container.store.add_import_source(
        label="p28",
        kind="oaipmh",
        url="https://oai.example.org/oai",
        schedule="hourly",
        next_run_at="2000-01-01T00:00:00+00:00",
    )

    # Container helper.
    with pytest.raises(AppError) as excinfo:
        container.ingest([{"id": "x"}])
    assert excinfo.value.code == "imports_disabled"

    # Admin API.
    resp = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "imports_disabled"

    # Admin UI.
    resp = client.post(f"/admin/ui/imports/{src.id}/run", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 409

    # Scheduler: due source is left alone.
    sched = Scheduler(
        store=container.store,
        bulk_index=container.ingest,
        is_enabled=container.imports_enabled,
    )
    later = datetime.now(timezone.utc) + timedelta(days=1)
    assert sched.run_pending(now=later) == []

    assert spy.calls == 0
    assert container.store.list_import_runs(src.id) == []


def test_p28_lifespan_does_not_start_scheduler_when_disabled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.scheduler as scheduler_mod
    from app.main import app as fastapi_app

    started: list[bool] = []
    monkeypatch.setattr(scheduler_mod.Scheduler, "start", lambda self: started.append(True))
    monkeypatch.setenv("SILENE_SCHEDULER", "on")
    with TestClient(fastapi_app):
        pass
    assert started == []

    container.config_manager.config.imports.enabled = True
    with TestClient(fastapi_app):
        pass
    assert started == [True]


# ---------------------------------------------------------------------------
# P3.1 — public query names are translated through config; q never hits `*`
# ---------------------------------------------------------------------------


def _p31_config(**query_fields: Any) -> Any:
    from app.config.models import AppConfig

    return AppConfig.model_validate({"query_fields": query_fields})


def test_p31_translation_uses_query_fields() -> None:
    from app.adapters.factory import build_adapter
    from app.schemas.query import NormalizedQuery

    # Searched fields are the sources of the fields approved for search
    # (lot L1); filters, facets and sorts read declared translations or
    # the mapped source.
    cfg = published(
        {
            "mapping": {
                "id": {"source": "id", "mode": "direct", "criticality": "required"},
                "type": {"source": "type", "mode": "direct", "criticality": "required"},
                "title": {"source": "title", "mode": "direct"},
                "description": {"source": "body", "mode": "direct"},
                "subjects": {"source": "subj", "mode": "direct"},
                "date": {"source": "period.from", "mode": "direct"},
            },
            "query_fields": {
                "fields": {"type": "doc_type.keyword", "title": "title.keyword"},
                "date_start": "period.from",
                "date_end": "period.to",
                "date_sort": "period.from",
            },
        },
        fields={
            "id": {"display": True},
            "type": {"display": True, "filter": True},
            "title": {"display": True, "search": True, "sort": True},
            "description": {"display": True, "search": True},
            "subjects": {"display": True, "facet": True},
            "date": {"display": True, "filter": True, "sort": True},
        },
    )
    adapter = build_adapter(cfg)
    assert isinstance(adapter, ElasticsearchAdapter)
    body = adapter.translate_query(
        authorized(
            NormalizedQuery(
                q="chat",
                filters={"type": ["map"]},
                facets=["subject"],
                sort="title_asc",
                date_from="1900",
                date_to="1950",
            ),
            cfg,
        )
    )
    sqs = body["query"]["bool"]["must"][0]["simple_query_string"]
    assert sqs["fields"] == ["title", "body"]
    filters = body["query"]["bool"]["filter"]
    assert {"terms": {"doc_type.keyword": ["map"]}} in filters
    assert {"range": {"period.from": {"lte": "1950"}}} in filters
    assert {"range": {"period.to": {"gte": "1900"}}} in filters
    assert body["aggs"] == {"subject": {"terms": {"field": "subj", "size": 20}}}
    assert body["sort"][0] == {"title.keyword": "asc"}
    date_body = adapter.translate_query(authorized(NormalizedQuery(sort="date_desc"), cfg))
    assert date_body["sort"][0] == {"period.from": "desc"}


def test_p31_default_search_fields_come_from_mapping_never_star() -> None:
    from app.adapters.factory import build_adapter
    from app.config.models import AppConfig
    from app.schemas.query import NormalizedQuery

    adapter = build_adapter(AppConfig())
    assert isinstance(adapter, ElasticsearchAdapter)
    sqs = adapter.translate_query(authorized(NormalizedQuery(q="x")))["query"]["bool"]["must"][0][
        "simple_query_string"
    ]
    # Only the fields approved for search are queried (SEC-03).
    assert sqs["fields"] == ["title", "description", "creator_csv"]
    assert "*" not in sqs["fields"]


@pytest.mark.parametrize(
    "query_fields",
    [
        {"fields": {"not_a_public_field": "x"}},
        {"fields": {"type": "bad field"}},
        {"search_fields": ["*"]},
        {"date_sort": "_script"},
    ],
)
def test_p31_invalid_query_fields_rejected_at_load(query_fields: dict[str, Any]) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _p31_config(**query_fields)


# ---------------------------------------------------------------------------
# P3.2 — /v1/suggest goes through QueryPolicyEngine
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        "q=" + "a" * 101,
        "q=ab&sort=title_asc",
        "q=ab&q=cd",
        "q=ab&limit=2&limit=3",
        "q=ab%01",
        "q=ab&limit=26",
        "q=ab&limit=0",
        "q=ab&limit=x",
    ],
)
def test_p32_suggest_rejects_invalid_parameters(client: TestClient, params: str) -> None:
    resp = client.get(f"/v1/suggest?{params}")
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"]["code"] == "invalid_parameter"


def test_p32_suggest_limit_bounded_by_profile(client: TestClient) -> None:
    container.policy.profile.page_size_max = 5
    assert client.get("/v1/suggest?q=ab&limit=5").status_code == 200
    assert client.get("/v1/suggest?q=ab&limit=6").status_code == 400


def test_p32_suggest_still_requires_q(client: TestClient) -> None:
    resp = client.get("/v1/suggest")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "missing_parameter"


# ---------------------------------------------------------------------------
# P3.3 — HTTP cache correctness
# ---------------------------------------------------------------------------


def test_p33_if_none_match_star_never_yields_304_for_missing_record(client: TestClient) -> None:
    resp = client.get("/v1/records/missing", headers={"If-None-Match": "*"})
    assert resp.status_code == 404


def test_p33_record_etag_depends_on_negotiated_format(client: TestClient) -> None:
    plain = client.get("/v1/records/r1")
    assert plain.status_code == 200
    assert plain.headers["Vary"] == "Accept"
    etag = plain.headers["ETag"]
    # Same ETag, but asking for JSON-LD must not get a 304 for the JSON body.
    ld = client.get(
        "/v1/records/r1",
        headers={"If-None-Match": etag, "Accept": "application/ld+json"},
    )
    assert ld.status_code == 200
    assert ld.headers["ETag"] != etag
    assert ld.headers["Vary"] == "Accept"
    # And the matching representation still revalidates.
    again = client.get("/v1/records/r1", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.headers["Vary"] == "Accept"


def test_p33_unicode_record_id_does_not_break_etag(client: TestClient) -> None:
    resp = client.get("/v1/records/caf%C3%A9-%E2%80%9Cx%E2%80%9D")
    assert resp.status_code == 200
    resp.headers["ETag"].encode("ascii")


def test_p33_mapping_change_invalidates_etags(client: TestClient) -> None:
    # Superseded by R2.11: the ETag hashes the rendered body, so any change
    # that alters the representation (here, the mapping) rotates it.
    from app.config.models import FieldMapping
    from app.mappers.schema_mapper import SchemaMapper

    etag = client.get("/v1/search?q=x").headers["ETag"]
    assert client.get("/v1/search?q=x", headers={"If-None-Match": etag}).status_code == 304
    cfg = container.config_manager.config
    cfg.mapping["title"] = FieldMapping(constant="Renamed", mode="constant")
    container.mapper = SchemaMapper(cfg)
    after = client.get("/v1/search?q=x", headers={"If-None-Match": etag})
    assert after.status_code == 200
    assert after.headers["ETag"] != etag


# ---------------------------------------------------------------------------
# P3.4 — no backend fingerprint or index name on public surfaces
# ---------------------------------------------------------------------------


def test_p34_landing_hides_backend_version_and_caches_probe(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def detect() -> dict[str, Any]:
        calls.append(1)
        return {"flavor": "elasticsearch", "version": "8.13.4", "build_hash": "deadbeefcafe"}

    monkeypatch.setattr(container.adapter, "detect", detect)
    for _ in range(5):
        body = client.get("/").text
        assert "8.13.4" not in body
        assert "deadbeefcafe" not in body
    assert len(calls) == 1


def test_p34_collections_uses_configured_label_not_index(client: TestClient) -> None:
    from app.publication.models import CollectionScope

    scope = container.config_manager.config.publication.scope
    scope.collections = [CollectionScope(id="fonds", label="Fonds X")]
    body = client.get("/v1/collections").json()
    assert body == {"collections": [{"id": "fonds", "label": "Fonds X"}]}
    assert container.config_manager.config.backend.index not in str(body)


# ---------------------------------------------------------------------------
# P3.5 — bounded metrics labels, evicting limiters, counters survive reload
# ---------------------------------------------------------------------------


def test_p35_unmatched_routes_share_one_metrics_label(client: TestClient) -> None:
    from app.metrics import request_count

    for i in range(3):
        client.get(f"/does-not-exist/{i}")
    client.request("PROPFIND", "/v1/search")
    samples = [
        s.labels
        for metric in request_count.collect()
        for s in metric.samples
        if s.name.endswith("_total")
    ]
    endpoints = {labels["endpoint"] for labels in samples}
    assert not any(e.startswith("/does-not-exist") for e in endpoints)
    assert "unmatched" in endpoints
    assert "PROPFIND" not in {labels["method"] for labels in samples}


def test_p35_rate_limiter_evicts_stale_subjects(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.rate_limit.limiter as limiter_mod

    clock = [1000.0]
    monkeypatch.setattr(limiter_mod.time, "monotonic", lambda: clock[0])
    limiter = limiter_mod.InMemoryRateLimiter(max_requests=5, window_seconds=10)
    for i in range(1000):
        limiter.allow(f"ip:{i}")
    assert len(limiter.buckets) == 1000
    clock[0] += 11
    limiter.allow("ip:new")
    assert list(limiter.buckets) == ["ip:new"]


def test_p35_lockout_evicts_stale_subjects(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.rate_limit.lockout as lockout_mod

    clock = [1000.0]
    monkeypatch.setattr(lockout_mod.time, "monotonic", lambda: clock[0])
    lockout = lockout_mod.PublicAuthLockout(threshold=3, window_seconds=10)
    for i in range(500):
        lockout.record_failure(f"10.0.{i // 256}.{i % 256}")
    clock[0] += 11
    lockout.record_failure("203.0.113.9")
    assert list(lockout._events) == ["203.0.113.9"]


def test_p35_reload_keeps_rate_limit_and_lockout_counters() -> None:
    container.rate_limiter.allow("ip:198.51.100.7")
    container.login_rate_limiter.allow("ip:198.51.100.7")
    for _ in range(3):
        container.public_lockout.record_failure("198.51.100.7")
    container.reload(container.config_manager.config.model_copy(deep=True))
    assert "ip:198.51.100.7" in container.rate_limiter.buckets  # type: ignore[attr-defined]
    assert "ip:198.51.100.7" in container.login_rate_limiter.buckets  # type: ignore[attr-defined]
    assert len(container.public_lockout._events["198.51.100.7"]) == 3


# ---------------------------------------------------------------------------
# P3.6 — no URL credentials in logs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("http://elastic:s3cr3t@es:9200/x", "http://***@es:9200/x"),
        ("redis://:pw@cache:6379/0", "redis://***@cache:6379/0"),
        ("GET https://u:p@h/a and https://v:q@k/b", "GET https://***@h/a and https://***@k/b"),
        ("http://es:9200/_search?q=a@b", "http://es:9200/_search?q=a@b"),
    ],
)
def test_p36_redact_url(raw: str, expected: str) -> None:
    from app.logging import redact_url

    assert redact_url(raw) == expected


def test_p36_logging_pipeline_redacts_and_silences_httpx() -> None:
    import logging

    import structlog

    from app.logging import configure, redact_secrets_processor

    configure()
    assert redact_secrets_processor in structlog.get_config()["processors"]
    formatters = [
        h.formatter
        for h in logging.getLogger().handlers
        if isinstance(h.formatter, structlog.stdlib.ProcessorFormatter)
    ]
    if not formatters:
        pytest.skip("root logging handler replaced by the test harness")
    formatter = formatters[0]
    record = logging.LogRecord(
        "silene.test", logging.WARNING, __file__, 1, "backend %s down", ("http://u:pw@es",), None
    )
    rendered = formatter.format(record)
    assert "pw" not in rendered
    assert "***@es" in rendered
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING
    event = redact_secrets_processor(
        None, "info", {"event": "x", "url": "http://a:b@h", "nested": {"u": ["http://c:d@h"]}}
    )
    assert event == {"event": "x", "url": "http://***@h", "nested": {"u": ["http://***@h"]}}


# ---------------------------------------------------------------------------
# P3.7 — one request id per request, everywhere
# ---------------------------------------------------------------------------


def _last_usage_request_id() -> str:
    import sqlite3

    with sqlite3.connect(container.store.db_path) as conn:
        row = conn.execute(
            "SELECT request_id FROM usage_events ORDER BY id DESC LIMIT 1"
        ).fetchone()
    assert row
    return str(row[0])


def test_p37_generated_request_id_is_consistent(client: TestClient) -> None:
    resp = client.get("/v1/records/missing")
    assert resp.status_code == 404
    rid = resp.headers["X-Request-ID"]
    assert resp.json()["error"]["request_id"] == rid
    assert _last_usage_request_id() == rid


def test_p37_valid_client_request_id_is_adopted(client: TestClient) -> None:
    resp = client.get("/v1/records/missing", headers={"X-Request-ID": "trace-42.a_b"})
    assert resp.headers["X-Request-ID"] == "trace-42.a_b"
    assert resp.json()["error"]["request_id"] == "trace-42.a_b"
    assert _last_usage_request_id() == "trace-42.a_b"


def test_p37_invalid_client_request_id_is_not_echoed(client: TestClient) -> None:
    bad = "x" * 65
    resp = client.get("/v1/search?q=x", headers={"X-Request-ID": bad})
    assert resp.headers["X-Request-ID"] != bad
    assert _last_usage_request_id() == resp.headers["X-Request-ID"]


def test_p37_lockout_and_validation_bodies_carry_the_same_id(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    for _ in range(container.public_lockout.threshold):
        container.public_lockout.record_failure("testclient")
    locked = client.get("/v1/search?q=x", headers={"X-Request-ID": "<script>"})
    assert locked.status_code == 429
    assert locked.json()["error"]["request_id"] == locked.headers["X-Request-ID"]
    assert locked.json()["error"]["request_id"] != "<script>"

    invalid = client.post("/admin/v1/keys", headers=admin_headers, json={"key_id": 12})
    assert invalid.status_code == 422
    assert invalid.json()["error"]["request_id"] == invalid.headers["X-Request-ID"]


def test_p37_unhandled_error_is_json_with_request_id(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import app as fastapi_app

    def boom(_: Any) -> Any:
        raise RuntimeError("kaboom")

    monkeypatch.setattr(container.adapter, "search", boom)
    with TestClient(fastapi_app, raise_server_exceptions=False) as c:
        resp = c.get("/v1/search?q=x", headers={"X-Request-ID": "trace-500"})
    assert resp.status_code == 500
    assert resp.json()["error"] == {
        "code": "internal_error",
        "message": "Internal server error",
        "details": {},
        "request_id": "trace-500",
    }
    assert resp.headers["X-Request-ID"] == "trace-500"
    assert "kaboom" not in resp.text


# ---------------------------------------------------------------------------
# P3.8 — OAI-PMH XML conformance
# ---------------------------------------------------------------------------

_OAI = "{http://www.openarchives.org/OAI/2.0/}"


@pytest.fixture
def oai_on() -> None:
    container.config_manager.config.oai.enabled = True
    container.config_manager.config.publication.anonymous_capabilities = ["search", "oai"]
    container.config_manager.config.oai.datestamp_field = "modified"
    container.config_manager.config.oai.repository_identifier = "repo.example.org"


def _oai(client: TestClient, query: str) -> Any:
    import xml.etree.ElementTree as ET

    resp = client.get(f"/v1/oai?{query}")
    assert resp.status_code == 200, resp.text
    return ET.fromstring(resp.text)  # must always be well-formed


def _oai_error(root: Any) -> str | None:
    err = root.find(f"{_OAI}error")
    return None if err is None else err.get("code")


def test_p38_attribute_values_are_escaped(client: TestClient, oai_on: None) -> None:
    root = _oai(client, "verb=GetRecord&metadataPrefix=oai_dc&identifier=a%22b%3Cc")
    request = root.find(f"{_OAI}request")
    assert request.get("identifier") == 'a"b<c'


def test_p38_illegal_xml_characters_are_stripped(
    client: TestClient, oai_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        container.adapter,
        "get_record",
        lambda rid, _scope: {
            "id": rid,
            "type": "object",
            "title": "bad\x01ti\x0btle￾",
            "modified": "2024-01-01T00:00:00Z",
        },
    )
    root = _oai(client, "verb=GetRecord&metadataPrefix=oai_dc&identifier=oai:repo.example.org:x1")
    titles = [t.text for t in root.iter("{http://purl.org/dc/elements/1.1/}title")]
    assert titles == ["badtitle"]


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("verb=ListRecords&metadataPrefix=oai_dc&from=2020-13-01", "badArgument"),
        ("verb=ListRecords&metadataPrefix=oai_dc&until=yesterday", "badArgument"),
        (
            "verb=ListRecords&metadataPrefix=oai_dc&from=2020-01-01&until=2020-02-01T00:00:00Z",
            "badArgument",
        ),
        ("verb=ListRecords&metadataPrefix=oai_dc&from=2021-01-01&until=2020-01-01", "badArgument"),
        ("verb=ListRecords&metadataPrefix=oai_dc&set=books", "noSetHierarchy"),
        ("verb=ListRecords&metadataPrefix=oai_dc&bogus=1", "badArgument"),
        ("verb=ListRecords&metadataPrefix=oai_dc&metadataPrefix=oai_dc", "badArgument"),
        ("verb=Identify&verb=Identify", "badVerb"),
        ("verb=Identify&identifier=x", "badArgument"),
        ("verb=ListRecords&metadataPrefix=oai_dc&resumptionToken=abc", "badArgument"),
    ],
)
def test_p38_argument_validation(client: TestClient, oai_on: None, query: str, code: str) -> None:
    root = _oai(client, query)
    assert _oai_error(root) == code
    if code in {"badArgument", "badVerb"}:
        # §3.6: the request element must not echo the illegal arguments.
        assert root.find(f"{_OAI}request").attrib == {}


def test_p38_final_page_carries_empty_resumption_token(
    client: TestClient, oai_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    page_size = min(100, container.policy.profile.page_size_max)
    container.adapter.oai_docs = [
        {"id": f"r{i:04d}", "type": "object", "modified": "2024-01-01T00:00:00Z"}
        for i in range(page_size + 3)
    ]
    first = _oai(client, "verb=ListIdentifiers&metadataPrefix=oai_dc")
    token_el = first.find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
    assert token_el is not None and token_el.text
    last = _oai(client, f"verb=ListIdentifiers&resumptionToken={token_el.text}")
    final = last.find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
    assert final is not None
    assert (final.text or "") == ""


def test_p38_forged_tokens_yield_bad_resumption_token(
    client: TestClient, oai_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    import json

    from app.errors import AppError

    def b64(payload: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")

    forged = b64({"c": "!!!", "m": "oai_dc"})
    assert _oai_error(_oai(client, f"verb=ListRecords&resumptionToken={forged}")) == (
        "badResumptionToken"
    )

    def backend_rejects(**_: Any) -> Any:
        raise AppError("backend_rejected_request", "bad search_after", status_code=502)

    monkeypatch.setattr(container.adapter, "harvest_page", backend_rejects)
    bound = {"b": "2024-01-01T00:00:00Z", "o": 0}
    plausible = b64({"c": [{"script": 1}], "m": "oai_dc", **bound})
    assert _oai_error(_oai(client, f"verb=ListRecords&resumptionToken={plausible}")) == (
        "badResumptionToken"
    )
    shaped = b64({"c": ["zz"], "m": "oai_dc", **bound})
    assert _oai_error(_oai(client, f"verb=ListRecords&resumptionToken={shaped}")) == (
        "badResumptionToken"
    )


def test_p38_datestamps_are_utc_and_filterable(
    client: TestClient, oai_on: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config.models import FieldMapping
    from app.mappers.schema_mapper import SchemaMapper

    cfg = container.config_manager.config
    cfg.mapping["timestamps.updated_at"] = FieldMapping(source="modified")
    container.mapper = SchemaMapper(cfg)
    container.adapter.oai_docs = [
        {"id": f"r{i}", "type": "object", "modified": "2024-05-01T01:30:00+02:00"} for i in range(2)
    ]
    root = _oai(client, "verb=ListIdentifiers&metadataPrefix=oai_dc")
    stamps = {d.text for d in root.iter(f"{_OAI}datestamp")}
    assert stamps == {"2024-04-30T23:30:00Z"}

    inside = _oai(client, "verb=ListIdentifiers&metadataPrefix=oai_dc&from=2024-04-30")
    assert len(list(inside.iter(f"{_OAI}header"))) == 2
    outside = _oai(client, "verb=ListIdentifiers&metadataPrefix=oai_dc&from=2024-05-01")
    assert _oai_error(outside) == "noRecordsMatch"


# ---------------------------------------------------------------------------
# P3.9 — OAI harvester guard rails
# ---------------------------------------------------------------------------


def _harvest(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> list[Any]:
    from app.importers import oaipmh

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        return list(oaipmh.iter_records("https://oai.example.org/oai", client=client, **kwargs))
    finally:
        client.close()


def test_p39_repeated_resumption_token_aborts_immediately() -> None:
    from app.errors import AppError
    from tests.security.test_sprint22_oaipmh import _dc_record_xml, _list_records_xml

    calls = {"n": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        page = _list_records_xml([_dc_record_xml(f"id{calls['n']}")], resumption_token="same")
        return httpx.Response(200, content=page.encode())

    with pytest.raises(AppError, match="repeated a resumption token"):
        _harvest(handler)
    assert calls["n"] == 2


def test_p39_oversized_response_is_refused() -> None:
    from app.errors import AppError

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<x>" + b"a" * 5000 + b"</x>")

    with pytest.raises(AppError, match="exceeds 1024 bytes"):
        _harvest(handler, max_response_bytes=1024)


def test_p39_global_deadline_stops_the_harvest(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.errors import AppError
    from app.importers import oaipmh
    from tests.security.test_sprint22_oaipmh import _dc_record_xml, _list_records_xml

    clock = [0.0]
    monkeypatch.setattr(oaipmh.time, "monotonic", lambda: clock[0])
    calls = {"n": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        clock[0] += 40.0
        page = _list_records_xml(
            [_dc_record_xml(f"id{calls['n']}")], resumption_token=f"t{calls['n']}"
        )
        return httpx.Response(200, content=page.encode())

    with pytest.raises(AppError, match="exceeded 100 s"):
        _harvest(handler, max_seconds=100.0)
    assert calls["n"] == 3


def test_p39_no_records_match_is_an_empty_harvest() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        body = (
            '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
            "<responseDate>2026-01-01T00:00:00Z</responseDate><request>x</request>"
            '<error code="noRecordsMatch">none</error></OAI-PMH>'
        )
        return httpx.Response(200, content=body.encode())

    assert _harvest(handler) == []


# ---------------------------------------------------------------------------
# P3.10 — CSV importer: multi-line cells, explicit encoding
# ---------------------------------------------------------------------------


def test_p310_quoted_multiline_cells_stay_in_one_record() -> None:
    from app.importers.csv_importer import parse_csv_bytes

    data = b'id,title,description\r\n1,"A","line one\nline two"\r\n2,"B","x"\r\n'
    docs = list(parse_csv_bytes(data))
    assert [d["id"] for d in docs] == ["1", "2"]
    assert docs[0]["description"] == "line one\nline two"


def test_p310_non_utf8_file_fails_with_a_clear_error() -> None:
    from app.errors import AppError
    from app.importers.csv_importer import parse_csv_bytes

    data = "id,title\n1,Musée\n".encode("cp1252")
    with pytest.raises(AppError) as excinfo:
        list(parse_csv_bytes(data))
    assert "not valid utf-8" in excinfo.value.message
    assert "cp1252" in excinfo.value.message


def test_p310_declared_encoding_is_honoured(tmp_path: Any) -> None:
    from types import SimpleNamespace

    from app.importers import run_import

    path = tmp_path / "export.csv"
    path.write_bytes("id;title\n1;Musée d'Orsay\n".encode("cp1252"))
    stored: list[dict[str, Any]] = []

    def bulk(docs: list[dict[str, Any]]) -> tuple[int, int]:
        stored.extend(docs)
        return len(docs), 0

    source = SimpleNamespace(
        kind="csv_file", url=str(path), metadata_prefix="cp1252", set_spec=None
    )
    result = run_import(source, bulk_index=bulk)
    assert result.error is None
    assert stored[0]["title"] == "Musée d'Orsay"

    source.metadata_prefix = "oai_dc"  # not an encoding → strict UTF-8
    result = run_import(source, bulk_index=bulk)
    assert result.error and "not valid utf-8" in result.error


# ---------------------------------------------------------------------------
# P3.11 — import contracts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("oaipmh", "oai_dc"),
        ("oaipmh_lido", "lido"),
        ("oaipmh_ead", "ead"),
        ("oaipmh_marcxml", "marc21"),
        ("marc_file", "marc21"),
        ("lido_file", None),
        ("csv_file", None),
    ],
)
def test_p311_rest_create_uses_the_kind_default_prefix(
    client: TestClient, admin_headers: dict[str, str], kind: str, expected: str | None
) -> None:
    resp = client.post(
        "/admin/v1/imports",
        headers=admin_headers,
        json={"label": f"src-{kind}", "kind": kind, "url": "https://oai.example.org/oai"},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["metadata_prefix"] == expected


@pytest.mark.parametrize(
    ("kind", "prefix"),
    [
        ("oaipmh_lido", "oai_dc"),
        ("oaipmh_marcxml", "marc22"),
        ("csv_file", "ebcdic"),
        ("lido_file", "lido"),
        ("oaipmh", "bad prefix"),
    ],
)
def test_p311_rest_create_rejects_inconsistent_prefix(
    client: TestClient, admin_headers: dict[str, str], kind: str, prefix: str
) -> None:
    resp = client.post(
        "/admin/v1/imports",
        headers=admin_headers,
        json={"label": "bad", "kind": kind, "url": "https://x/oai", "metadata_prefix": prefix},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_parameter"


def test_p311_rejected_documents_mark_the_run_partial_or_failed(
    imports_enabled: None,
    client: TestClient,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.importers as importers

    results = iter([importers.ImportDispatchResult(3, 2), importers.ImportDispatchResult(0, 4)])
    import app.admin_api.imports as imports_api

    monkeypatch.setattr(imports_api, "run_import", lambda src, bulk_index: next(results))
    src = container.store.add_import_source(label="p311", kind="oaipmh", url="https://x/oai")
    first = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers).json()
    second = client.post(f"/admin/v1/imports/{src.id}/run", headers=admin_headers).json()
    assert first["status"] == "partial"
    assert second["status"] == "failed"


def test_p311_bulk_never_sends_documents_without_id() -> None:
    sent: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        return httpx.Response(200, json={"errors": False, "items": [{"index": {"status": 201}}]})

    adapter = mock_es_adapter(handler)
    ingested, failed = adapter.bulk_index([{"id": "a", "t": 1}, {"t": 2}, {"id": "", "t": 3}])
    assert (ingested, failed) == (1, 2)
    assert len(sent) == 1
    lines = sent[0].decode().strip().split("\n")
    assert len(lines) == 2
    assert '"_id":"a"' in lines[0]

    assert adapter.bulk_index([{"t": 4}]) == (0, 1)
    assert len(sent) == 1


# ---------------------------------------------------------------------------
# P3.12 — state files under SILENE_HOME, private from creation
# ---------------------------------------------------------------------------


def test_p312_relative_sqlite_path_is_anchored_at_silene_home(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.runtime_paths import get_state_db_path

    monkeypatch.delenv("SILENE_STATE_DB_PATH", raising=False)
    monkeypatch.setenv("SILENE_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    assert get_state_db_path("data/x.sqlite3") == tmp_path / "home" / "data" / "x.sqlite3"
    assert get_state_db_path(str(tmp_path / "abs.sqlite3")) == tmp_path / "abs.sqlite3"


def test_p312_state_db_and_journals_are_0600(tmp_path: Any) -> None:
    import os
    import stat

    from app.storage.sqlite_store import SQLiteStore

    old_umask = os.umask(0o022)
    try:
        store = SQLiteStore(tmp_path / "state" / "silene.sqlite3")
        store.initialize()
        store.save_setup_draft("admin", {"a": 1}, "backend")
    finally:
        os.umask(old_umask)
    files = [p for p in (tmp_path / "state").iterdir() if p.name.startswith("silene.sqlite3")]
    assert any(p.name.endswith("-wal") for p in files)
    for p in files:
        assert stat.S_IMODE(p.stat().st_mode) == 0o600, p.name


def test_p312_key_sidecars_are_created_0600(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import stat

    from app import runtime_paths

    seen_modes: list[int] = []
    real_open = os.open

    def spy_open(path: Any, flags: int, mode: int = 0o777, *a: Any, **k: Any) -> int:
        seen_modes.append(mode)
        return real_open(path, flags, mode, *a, **k)

    monkeypatch.setattr(runtime_paths.os, "open", spy_open)
    monkeypatch.delenv("SILENE_CSRF_SIGNING_KEY", raising=False)
    monkeypatch.setenv("SILENE_CSRF_KEY_PATH", str(tmp_path / "csrf.key"))
    runtime_paths.resolve_csrf_signing_key()
    runtime_paths._write_sidecar_key(tmp_path / "boot.key", "secret")
    assert seen_modes == [0o600, 0o600]
    for name in ("csrf.key", "boot.key"):
        assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600


# ---------------------------------------------------------------------------
# P3.13 — wizard: empty exposure lists respected, real step guards
# ---------------------------------------------------------------------------


def test_p313_unchecking_every_facet_and_sort_is_respected() -> None:
    from app.admin_ui.setup_service import SetupDraft, draft_to_config
    from app.config.models import AppConfig

    unchecked = {"display": False, "search": False, "facet": False, "sort": False}
    draft = SetupDraft.from_json(
        {
            "visibility": {"strategy": "verified_public_surface", "evidence": "synthetic index"},
            "mapping": {"title": {"source": "title", "mode": "direct"}},
            "field_matrix": {"title": unchecked, "type": unchecked},
        }
    )
    cfg = draft_to_config(draft, preserve=AppConfig())
    assert cfg.allowed_facets == []
    assert cfg.allowed_sorts == ["relevance"]
    # Nothing ticked: only the structural fields are shown, nothing searched.
    assert sorted(cfg.publication.uses("display")) == ["id", "type"]
    assert cfg.effective_search_fields() == []


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/admin/ui/setup/exposure"),
        ("get", "/admin/ui/setup/keys"),
        ("get", "/admin/ui/setup/test"),
        ("get", "/admin/ui/setup/done"),
        ("post", "/admin/ui/setup/exposure"),
        ("post", "/admin/ui/setup/keys"),
        ("post", "/admin/ui/setup/test"),
        ("post", "/admin/ui/setup/publish"),
    ],
)
def test_p313_later_steps_unreachable_on_a_fresh_draft(
    client: TestClient, admin_ui_session: str, method: str, path: str
) -> None:
    before = container.config_manager.config.model_dump()
    if method == "get":
        resp = client.get(path, follow_redirects=False)
    else:
        resp = client.post(
            path,
            data={"csrf_token": admin_ui_session, "action": "create", "key_id": "x1"},
            follow_redirects=False,
        )
    assert resp.status_code == 303
    assert resp.headers["location"] == "/admin/ui/setup/backend"
    assert container.config_manager.config.model_dump() == before
    assert "x1" not in {k.key_id for k in container.store.list_api_keys()}


# ---------------------------------------------------------------------------
# D-5 — inline backend secrets survive a restart (0600 sidecar, never YAML)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["basic", "bearer"])
def test_d5_inline_secret_survives_restart(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import stat

    from app.config.manager import ConfigManager
    from app.config.models import AppConfig, BackendAuthConfig

    monkeypatch.setenv("SILENE_HOME", str(tmp_path / "home"))
    path = tmp_path / "silene.yaml"
    manager = ConfigManager(path)
    cfg = AppConfig()
    if mode == "basic":
        cfg.backend.auth = BackendAuthConfig(mode="basic", username="u", password="s3cr3t-pw")
    else:
        cfg.backend.auth = BackendAuthConfig(mode="bearer", token="s3cr3t-pw")
    manager.save(cfg)

    assert "s3cr3t-pw" not in path.read_text()
    secret_files = list((tmp_path / "home" / "secrets").iterdir())
    assert len(secret_files) == 1
    assert stat.S_IMODE(secret_files[0].stat().st_mode) == 0o600

    restarted = ConfigManager(path, require_existing=True)  # used to raise
    auth = restarted.config.backend.auth
    resolved = auth.resolve_password() if mode == "basic" else auth.resolve_token()
    assert resolved == "s3cr3t-pw"


@pytest.mark.parametrize("name", ["../etc/passwd", "/etc/passwd", ".hidden", "a/b"])
def test_d5_secret_file_must_be_a_bare_name(name: str) -> None:
    from pydantic import ValidationError

    from app.config.models import BackendAuthConfig

    with pytest.raises(ValidationError):
        BackendAuthConfig(mode="basic", username="u", password_file=name)


# ---------------------------------------------------------------------------
# D-3 — *_env may only name backend-credential variables
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["AWS_SECRET_ACCESS_KEY", "SILENE_CSRF_SIGNING_KEY", "PATH", "silene_backend_x", "A-B"]
)
def test_d3_arbitrary_env_names_are_refused(name: str) -> None:
    from pydantic import ValidationError

    from app.config.models import BackendAuthConfig

    with pytest.raises(ValidationError):
        BackendAuthConfig(mode="basic", username="u", password_env=name)
    with pytest.raises(ValidationError):
        BackendAuthConfig(mode="bearer", token_env=name)


def test_d3_prefix_and_startup_allowlist_are_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config.models import BackendAuthConfig

    assert BackendAuthConfig(mode="bearer", token_env="SILENE_BACKEND_TOKEN").token_env
    monkeypatch.setenv("SILENE_SECRET_ENV_ALLOWLIST", "ES_PASSWORD, OTHER")
    cfg = BackendAuthConfig(mode="basic", username="u", password_env="ES_PASSWORD")
    assert cfg.password_env == "ES_PASSWORD"


def test_d3_admin_api_rejects_foreign_env_name(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    payload = container.config_manager.config.model_dump(mode="json")
    payload["backend"]["auth"] = {"mode": "bearer", "token_env": "AWS_SECRET_ACCESS_KEY"}
    resp = client.put("/admin/v1/config", headers=admin_headers, json=payload)
    assert resp.status_code in {400, 422}
    assert container.config_manager.config.backend.auth.token_env is None
