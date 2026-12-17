"""Regression tests for lot L0-bis of docs/plan-v1.md.

Each test reproduces a defect the V1 conformity audit
(docs/audit/conformite-v1.md) demonstrated, so a regression reopens the
exact hole that was closed.
"""

from __future__ import annotations

import csv
import json
import stat
from io import StringIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.opensearch.adapter import OpenSearchAdapter
from app.config.models import FieldMapping, MappingMode
from app.dependencies import container
from app.errors import AppError
from app.mappers.schema_mapper import SchemaMapper, _parse_date, _safe_public_url
from app.schemas.query import NormalizedQuery
from tests._fakes import FakeAdapter
from tests._publication import approve

# ---------------------------------------------------------------------------
# 1. CSV export neutralises spreadsheet formulas
# ---------------------------------------------------------------------------


class _FormulaAdapter(FakeAdapter):
    def search(self, query: Any) -> Any:
        page = super().search(query)
        page.documents[0]["title"] = '=HYPERLINK("http://evil","x")'
        return page


def test_csv_cells_starting_with_a_formula_are_quoted(client: TestClient) -> None:
    container.adapter = _FormulaAdapter()
    container.config_manager.config.publication.anonymous_capabilities = ["search", "csv"]
    response = client.get("/v1/search?q=abc&format=csv")
    assert response.status_code == 200
    rows = list(csv.reader(StringIO(response.text)))
    title_col = rows[0].index("title")
    assert rows[1][title_col] == '\'=HYPERLINK("http://evil","x")'


# ---------------------------------------------------------------------------
# 2. Admin responses are never cached
# ---------------------------------------------------------------------------


def test_admin_responses_are_no_store(client: TestClient, admin_headers: dict[str, str]) -> None:
    response = client.get("/admin/v1/keys", headers=admin_headers)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    login = client.get("/admin/login")
    assert login.headers["cache-control"] == "no-store"


# ---------------------------------------------------------------------------
# 3. The admin key is not a partner key
# ---------------------------------------------------------------------------


def test_admin_key_is_refused_on_the_public_api(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    response = client.get("/v1/search?q=abc", headers=admin_headers)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"
    partner = container.api_keys.create("partner-l0bis").key
    assert client.get("/v1/search?q=abc", headers={"x-api-key": partner}).status_code == 200


# ---------------------------------------------------------------------------
# 4. Wizard secrets never reach the setup_drafts table
# ---------------------------------------------------------------------------


def test_wizard_password_is_kept_out_of_the_database(
    client: TestClient, admin_ui_session: str
) -> None:
    from app.admin_ui.setup_service import SetupDraftService

    client.post("/admin/ui/setup/start", data={"csrf_token": admin_ui_session})
    client.post(
        "/admin/ui/setup/backend",
        data={
            "csrf_token": admin_ui_session,
            "backend_type": "elasticsearch",
            "backend_url": "http://es.example.org:9200",
            "auth_mode": "basic",
            "auth_username": "elastic",
            "auth_password": "typed-wizard-secret",
        },
    )
    stored = container.store.load_setup_draft("admin")
    assert stored is not None
    assert "typed-wizard-secret" not in json.dumps(stored)

    svc = SetupDraftService(container.store)
    sidecar = svc.secrets_path("admin")
    assert sidecar.is_file()
    assert stat.S_IMODE(sidecar.stat().st_mode) == 0o600
    draft, _ = svc.load("admin")
    assert draft.backend["auth"]["password"] == "typed-wizard-secret"

    svc.reset("admin")
    assert not sidecar.exists()


def test_wizard_lost_sidecar_never_sends_the_marker(client: TestClient) -> None:
    from app.admin_ui.setup_service import SetupDraft, SetupDraftService

    svc = SetupDraftService(container.store)
    draft = SetupDraft()
    draft.backend["auth"] = {"mode": "bearer", "token": "tok-123"}
    svc.save("k1", draft, "backend")
    svc.secrets_path("k1").unlink()
    loaded, _ = svc.load("k1")
    assert loaded.backend["auth"]["token"] is None


# ---------------------------------------------------------------------------
# 6. Metrics token comparison is constant-time
# ---------------------------------------------------------------------------


def test_metrics_token_uses_compare_digest(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hmac

    calls: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(a: Any, b: Any) -> bool:
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setenv("SILENE_METRICS_TOKEN", "scrape-token")
    monkeypatch.setattr(hmac, "compare_digest", spy)
    assert client.get("/metrics", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert (
        client.get("/metrics", headers={"Authorization": "Bearer scrape-token"}).status_code == 200
    )
    assert (b"scrape-token", b"scrape-token") in calls


# ---------------------------------------------------------------------------
# 7. detect() checks the engine, not just "some JSON"
# ---------------------------------------------------------------------------


def _root(payload: Any) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=payload)))


@pytest.mark.parametrize(
    "payload",
    [{}, {"status": "ok"}, {"version": "8"}, {"version": {"number": "banana"}}, ["x"]],
)
def test_detect_refuses_a_root_that_is_not_a_search_engine(payload: Any) -> None:
    adapter = ElasticsearchAdapter("http://x", "records", client=_root(payload), max_retries=0)
    with pytest.raises(AppError) as excinfo:
        adapter.detect()
    assert excinfo.value.code == "unsupported_backend"


def test_detect_refuses_the_other_distribution() -> None:
    opensearch_root = {"version": {"number": "2.19.0", "distribution": "opensearch"}}
    es = ElasticsearchAdapter("http://x", "records", client=_root(opensearch_root), max_retries=0)
    with pytest.raises(AppError) as excinfo:
        es.detect()
    assert excinfo.value.code == "unsupported_backend"
    assert excinfo.value.details["found"] == "opensearch"

    es_root = {"version": {"number": "8.15.0", "build_flavor": "default"}}
    os_adapter = OpenSearchAdapter("http://x", "records", client=_root(es_root), max_retries=0)
    with pytest.raises(AppError) as excinfo:
        os_adapter.detect()
    assert excinfo.value.code == "unsupported_backend"

    ok = OpenSearchAdapter("http://x", "records", client=_root(opensearch_root), max_retries=0)
    assert ok.detect()["distribution"] == "opensearch"


# ---------------------------------------------------------------------------
# 8. Every public 503 carries Retry-After
# ---------------------------------------------------------------------------


class _DownAdapter(FakeAdapter):
    def search(self, query: NormalizedQuery) -> dict[str, Any]:
        raise AppError("backend_unavailable", "down", status_code=503)

    def health(self) -> dict[str, Any]:
        raise AppError("backend_unavailable", "down", status_code=503)


def test_public_503_carries_retry_after(client: TestClient) -> None:
    container.adapter = _DownAdapter()
    for path in ("/v1/search?q=abc", "/v1/readyz"):
        response = client.get(path)
        assert response.status_code == 503, path
        assert int(response.headers["retry-after"]) > 0, path


# ---------------------------------------------------------------------------
# 9. Links: only clean http(s), in every mode; manifest redirect checked
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:text/html,x",
        "https://user:pass@example.org/",
        "https://trusted.example@evil.example/",
        "https://example.org/a b",
        "https://example.org/\nSet-Cookie:x",
        "https://example.org:99999/",
    ],
)
def test_unsafe_links_are_refused(url: str) -> None:
    assert _safe_public_url(url) is None


def _mapper_with_link(mode: MappingMode) -> SchemaMapper:
    cfg = container.config_manager.config
    cfg.mapping["links.iiif_manifest"] = FieldMapping(source="manifest", mode=mode)
    approve(cfg, "links")
    return SchemaMapper(cfg)


@pytest.mark.parametrize("mode", ["direct", "url_passthrough"])
def test_links_are_checked_whatever_the_mapping_mode(mode: MappingMode) -> None:
    mapper = _mapper_with_link(mode)
    bad = mapper.map_record({"id": "1", "type": "object", "manifest": "javascript:alert(1)"})
    assert bad.links.iiif_manifest is None
    good = mapper.map_record({"id": "1", "type": "object", "manifest": "https://iiif.example/m"})
    assert good.links.iiif_manifest == "https://iiif.example/m"


class _ManifestAdapter(FakeAdapter):
    def __init__(self, manifest: str) -> None:
        super().__init__()
        self.manifest = manifest

    def get_record(self, record_id: str, scope: Any) -> dict[str, Any] | None:
        return {"id": record_id, "type": "object", "manifest": self.manifest}


def test_manifest_redirect_only_to_a_validated_url(client: TestClient) -> None:
    container.mapper = _mapper_with_link("direct")
    partner = container.api_keys.create("partner-manifest").key
    headers = {"x-api-key": partner}
    container.adapter = _ManifestAdapter("https://user:pw@iiif.example/m")
    assert client.get("/v1/manifest/r1", headers=headers, follow_redirects=False).status_code == 404
    container.adapter = _ManifestAdapter("https://iiif.example/m")
    response = client.get("/v1/manifest/r1", headers=headers, follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == "https://iiif.example/m"


# ---------------------------------------------------------------------------
# 10. date_parser keeps the source text; bounds only when certain
# ---------------------------------------------------------------------------


def test_date_parser_year_gets_whole_year_bounds() -> None:
    assert _parse_date("1850") == {
        "display": "1850",
        "sort": "1850-01-01",
        "start": "1850-01-01",
        "end": "1850-12-31",
    }
    month = _parse_date("1852-02")
    assert month is not None and month["end"] == "1852-02-29"


@pytest.mark.parametrize("text", ["ca. 1700", "1850?", "18..", "XIXe siècle", "1850-13"])
def test_date_parser_uncertain_dates_keep_text_without_bounds(text: str) -> None:
    parsed = _parse_date(text)
    assert parsed is not None
    assert parsed["display"] == text
    assert parsed["start"] is None and parsed["end"] is None


def test_date_parser_fills_the_record_date_object() -> None:
    cfg = container.config_manager.config
    cfg.mapping["date"] = FieldMapping(source="date_raw", mode="date_parser")
    cfg.mapping["date.end"] = FieldMapping(source="date_raw", mode="date_parser")
    approve(cfg, "date")
    record = SchemaMapper(cfg).map_record({"id": "1", "type": "object", "date_raw": "1850"})
    assert record.date.display == "1850"
    assert record.date.start == "1850-01-01"
    assert record.date.end == "1850-12-31"
    uncertain = SchemaMapper(cfg).map_record({"id": "2", "type": "object", "date_raw": "ca. 1700"})
    assert uncertain.date.display == "ca. 1700"
    assert uncertain.date.start is None


# ---------------------------------------------------------------------------
# 12. Readiness: anonymous, minimal, 503 when not ready
# ---------------------------------------------------------------------------


class _RedAdapter(FakeAdapter):
    def health(self) -> dict[str, Any]:
        return {"status": "red", "cluster_name": "secret-cluster"}


def test_readyz_is_anonymous_and_reveals_nothing(client: TestClient) -> None:
    ok = client.get("/v1/readyz")
    assert ok.status_code == 200
    assert ok.json() == {"status": "ready"}
    container.adapter = _RedAdapter()
    red = client.get("/v1/readyz")
    assert red.status_code == 503
    assert "secret-cluster" not in red.text
    assert red.headers["retry-after"]
    assert client.get("/v1/health").status_code == 404


# ---------------------------------------------------------------------------
# 11. The desktop bundle ships every runtime dependency
# ---------------------------------------------------------------------------


def _requirement_name(spec: str) -> str:
    import re

    return re.split(r"[<>=!~;\[ ]", spec, maxsplit=1)[0].strip().lower().replace("_", "-")


def test_briefcase_requires_cover_the_runtime_dependencies() -> None:
    import sys

    if sys.version_info >= (3, 11):
        import tomllib
    else:  # pragma: no cover - only hit on Python 3.10
        import tomli as tomllib

    root = Path(__file__).resolve().parents[2]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    runtime = {_requirement_name(d) for d in pyproject["project"]["dependencies"]}
    bundled = {
        _requirement_name(r) for r in pyproject["tool"]["briefcase"]["app"]["silene"]["requires"]
    }
    # defusedxml was missing: the desktop app crashed on the first XML import.
    assert runtime <= bundled, sorted(runtime - bundled)


# ---------------------------------------------------------------------------
# 5. One-time links and the admin key stay out of logs and terminals
# ---------------------------------------------------------------------------


def test_access_log_redacts_one_time_sign_in_tokens() -> None:
    import logging

    from app.logging import RedactingFilter, install_access_log_redaction

    install_access_log_redaction()
    access = logging.getLogger("uvicorn.access")
    assert any(isinstance(f, RedactingFilter) for f in access.filters)
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", "/admin/setup-otp/SECRET-OTP-123", "1.1", 303),
        None,
    )
    for f in access.filters:
        f.filter(record)
    assert "SECRET-OTP-123" not in record.getMessage()
    assert "/admin/setup-otp/***" in record.getMessage()


class _NoServer:
    """``uvicorn.Server`` stubbed: started, stopped at once (``silene run``/``start``)."""

    def __init__(self, _config: object) -> None:
        self.started = True
        self.should_exit = False

    def run(self) -> None:
        return None


def test_silene_start_does_not_print_the_admin_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import argparse

    from app import cli
    from app.runtime_paths import get_bootstrap_admin_key

    monkeypatch.setattr(cli.uvicorn, "Server", _NoServer)
    args = argparse.Namespace(host="127.0.0.1", port=8000, no_browser=True)
    assert cli.cmd_start(args) in (0, None)
    printed = capsys.readouterr().out
    key = get_bootstrap_admin_key("")
    assert key not in printed
    assert "Admin key" in printed


class _IdleServer:
    """The windowed launcher's server, stubbed: already stopped."""

    def is_alive(self) -> bool:
        return False

    def join(self) -> None:
        return None

    def stop(self, timeout: float = 0) -> bool:
        return True


def test_desktop_launcher_keeps_the_one_time_link_out_of_launcher_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app import desktop

    monkeypatch.setattr(desktop, "prepare_state_and_mint_otp", lambda: ("k", "OTP-SECRET-XYZ"))
    monkeypatch.setattr(desktop, "_start_server", lambda host, port: _IdleServer())
    monkeypatch.setattr(desktop, "_wait_for_server", lambda *a, **k: True)

    # ``None`` in sys.modules makes ``import webview`` raise ImportError.
    monkeypatch.setitem(__import__("sys").modules, "webview", None)
    dialogs: list[str] = []
    monkeypatch.setattr(
        desktop, "show_native_dialog", lambda _t, body: dialogs.append(body) or True
    )
    assert desktop.launch(host="127.0.0.1", port=54321) == 0
    # capsys is not a TTY, exactly like launcher.log: the link is not printed...
    captured = capsys.readouterr()
    assert "OTP-SECRET-XYZ" not in captured.out + captured.err
    # ...but the operator still gets it on screen through the native dialog.
    assert any("OTP-SECRET-XYZ" in body for body in dialogs)


# ---------------------------------------------------------------------------
# 13. No alert is wired to a constant
# ---------------------------------------------------------------------------


def test_alert_rules_never_evaluate_a_constant() -> None:
    import yaml

    root = Path(__file__).resolve().parents[2]
    rules = yaml.safe_load((root / "ops" / "prometheus" / "alerts.yml").read_text("utf-8"))
    exprs = [r["expr"] for g in rules["groups"] for r in g["rules"] if "alert" in r]
    assert exprs
    # ``vector(0)`` made SileneRetentionStalled a rule that can never fire.
    assert not [e for e in exprs if "vector(" in str(e)]


# ---------------------------------------------------------------------------
# Independent review of L0-bis: regressions for its findings
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["0000", "0000-05"])
def test_review_date_parser_survives_year_zero(text: str) -> None:
    parsed = _parse_date(text)
    assert parsed is not None
    assert parsed["display"] == text and parsed["start"] is None


@pytest.mark.parametrize("mode", ["nested_object", "direct"])
def test_review_whole_links_object_is_checked(mode: MappingMode) -> None:
    cfg = container.config_manager.config
    cfg.mapping["links"] = FieldMapping(source="links", mode=mode)
    cfg.mapping["rights.uri"] = FieldMapping(source="rights_uri", mode="direct")
    cfg.mapping["media"] = FieldMapping(source="media", mode="direct")
    approve(cfg, "links", "rights", "media")
    record = SchemaMapper(cfg).map_record(
        {
            "id": "1",
            "type": "object",
            "links": {"iiif_manifest": "javascript:alert(1)", "source": "https://ok.example/"},
            "rights_uri": "javascript:alert(2)",
            "media": [{"url": "javascript:alert(3)", "label": "x"}],
        }
    )
    assert record.links.iiif_manifest is None
    assert record.links.source == "https://ok.example/"
    assert record.rights.uri is None
    assert record.media == [{"url": None, "label": "x"}]


class _CountingAdapter(FakeAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def ready(self) -> bool:
        self.calls += 1
        return True

    def health(self) -> dict[str, Any]:
        raise AssertionError("readyz must not read cluster-wide health")


def test_readyz_is_not_ready_while_the_publication_is_suspended(
    client: TestClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Decision I-59, spec V1 OPS-05: readiness reflects the publication
    # service, not only the backend. Found by the TLS proxy test (L8-n).
    from app.public_api import routes as public_routes

    # The backend answers: only the publication decides here.
    monkeypatch.setattr(public_routes, "_backend_ready", lambda: True)
    assert client.get("/v1/readyz").status_code == 200
    assert client.post("/admin/v1/publication/suspend", headers=admin_headers).status_code == 200
    suspended = client.get("/v1/readyz")
    assert suspended.status_code == 503
    assert suspended.json()["error"]["code"] == "not_ready"
    assert suspended.headers["retry-after"]
    assert "suspend" not in suspended.text


def test_review_readyz_checks_the_index_and_caches(client: TestClient) -> None:
    adapter = _CountingAdapter()
    container.adapter = adapter
    for _ in range(20):
        assert client.get("/v1/readyz").status_code == 200
    assert adapter.calls == 1


def test_review_es_readiness_ignores_other_indices() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/records/_search":
            return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})
        return httpx.Response(403, json={"error": "no monitor privilege"})

    adapter = ElasticsearchAdapter(
        "http://x",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
    )
    assert adapter.ready() is True
    assert seen == ["/records/_search"]


def test_review_admin_status_carries_backend_detail(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    body = client.get("/admin/v1/status", headers=admin_headers).json()
    assert body["backend"]["health"]["status"] == "green"
    assert body["backend"]["index_ready"] is True


def test_review_whoami_refuses_the_admin_key(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    assert client.get("/v1/auth/whoami", headers=admin_headers).status_code == 403


def test_review_expired_draft_secrets_are_swept() -> None:
    import os
    import time

    from app.admin_ui.setup_service import SetupDraft, SetupDraftService

    svc = SetupDraftService(container.store)
    draft = SetupDraft()
    draft.backend["auth"] = {"mode": "bearer", "token": "tok-old"}
    svc.save("old", draft, "backend")
    svc.save("fresh", draft, "backend")
    old = svc.secrets_path("old")
    past = time.time() - 25 * 3600
    os.utime(old, (past, past))
    assert SetupDraftService.sweep_expired_secrets(24) == 1
    assert not old.exists()
    assert svc.secrets_path("fresh").exists()


def test_review_silene_start_keeps_the_link_off_captured_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import argparse

    from app import cli

    monkeypatch.setattr(cli.uvicorn, "Server", _NoServer)
    cli.cmd_start(argparse.Namespace(host="127.0.0.1", port=8000, no_browser=True))
    assert "/admin/setup-otp/" not in capsys.readouterr().out


def test_review_desktop_launcher_without_stdout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    from app import desktop

    monkeypatch.setattr(desktop, "prepare_state_and_mint_otp", lambda: ("k", "OTP"))
    monkeypatch.setattr(desktop, "_start_server", lambda host, port: _IdleServer())
    monkeypatch.setattr(desktop, "_wait_for_server", lambda *a, **k: True)
    monkeypatch.setattr(desktop, "show_native_dialog", lambda *_a: True)
    monkeypatch.setitem(sys.modules, "webview", None)
    monkeypatch.setattr(sys, "stdout", None)
    # print() to a None stdout is a no-op; isatty() on it was a crash.
    assert desktop.launch(host="127.0.0.1", port=54321) == 0
