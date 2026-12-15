"""Lot L2-S-b: Solr in the registry, the levels, the checks and the wizard.

* the Solr profile is certified on 9.11 and 10.1 with closed ranges, and
  a Solr in them is level B (an engine caps at B, decision I-2); a version
  outside, or another product, is C or D;
* the capability check refuses a sort on a multi-valued Solr field (Solr 9
  and 10 would order on its smallest or largest value, silently), and
  judges sorts, facets and filters by what Solr needs (docValues, or an
  indexed, uninvertible, non-tokenized field; an exact filter on any
  non-tokenized field Solr can search);
* the engine wizard offers Solr, explains the URL convention (no
  ``/solr``) and the core as ``index`` in plain words, records the
  evidence of ``/solr/admin/info/system`` through the registry detector,
  and discovery probes Solr's conventional port within the CON-03 budget;
* ``silene check-backend`` reports a Solr core.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from app.adapters.solr.adapter import SolrAdapter
from app.admin_ui import setup_service
from app.admin_ui.capability_check import check_capabilities
from app.admin_ui.setup_service import (
    SetupDraft,
    _interpret_probe,
    build_probe_adapter,
    discover_backend_candidates,
)
from app.config.models import AppConfig
from app.connectors.contracts import Capabilities
from app.connectors.detection import ProbeBudget
from app.connectors.levels import LiveChecks, SourceIdentity, support_level
from app.connectors.registry import load_registry
from app.dependencies import container
from app.errors import AppError
from app.publication import level_check
from tests._solr_wire import check_read_only

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "detection"
SOLR_INFO = "/solr/admin/info/system"


def _info(version: str = "9.11.0") -> dict[str, Any]:
    name = {"9.11.0": "solr-9.11", "10.1.0": "solr-10.1", "8.11.4": "solr-8.11"}.get(version)
    if name is not None:
        doc: dict[str, Any] = json.loads((CORPUS / f"{name}-system-info.json").read_text())
        return doc
    doc = json.loads((CORPUS / "solr-9.11-system-info.json").read_text())
    doc["lucene"]["solr-spec-version"] = version
    return doc


# ---------------------------------------------------------------------------
# Registry and levels
# ---------------------------------------------------------------------------

FULL = Capabilities(
    text_search=True,
    lookup=True,
    filters=True,
    facets=True,
    sorts=True,
    suggest=True,
    date_range=True,
    enumeration=True,
    exact_totals=True,
    deletions=False,
    max_depth=10_000,
    visibility="predicate",
)


def test_the_solr_profile_is_certified_on_the_two_lines_of_d7() -> None:
    entry = load_registry()["solr"]
    assert [i.adapter for i in entry.interfaces] == ["solr"]
    q = entry.qualification
    assert q.status == "certified"
    assert [(t.line, t.exact) for t in q.tested_versions] == [
        ("9.11", "9.11.0"),
        ("10.1", "10.1.0"),
    ]
    assert all("Solr" in t.ci and "ci.yml" in t.ci for t in q.tested_versions)
    assert [(r.minimum, r.maximum_exclusive) for r in q.supported_ranges] == [
        ("9.11", "10"),
        ("10.1", "11"),
    ]
    assert [s.probe_path for s in entry.signatures] == [SOLR_INFO]
    # The same promises as the other engines, so a missing one is C.
    assert entry.capabilities == load_registry()["elasticsearch"].capabilities


@pytest.mark.parametrize("version", ["9.11.0", "9.12.3", "10.1.0", "10.4.1"])
def test_a_solr_in_a_supported_range_is_b(version: str) -> None:
    result = support_level(
        SourceIdentity("solr", "confirmed", version),
        load_registry()["solr"],
        LiveChecks(FULL),
        "passed",
    )
    assert result.level == "B", result
    assert "generic search engine" in result.reasons[0]


@pytest.mark.parametrize("version", ["8.11.4", "9.10.0", "10.0.0", "11.0.0"])
def test_a_solr_outside_every_range_is_c(version: str) -> None:
    result = support_level(
        SourceIdentity("solr", "confirmed", version),
        load_registry()["solr"],
        LiveChecks(FULL),
        "passed",
    )
    assert result.level == "C"
    assert f"Apache Solr {version} is outside every supported range" in result.reasons


def test_another_product_under_the_solr_type_is_d() -> None:
    result = support_level(
        SourceIdentity("elasticsearch", "confirmed", "8.15.3"),
        load_registry()["solr"],
        LiveChecks(FULL),
        "passed",
    )
    assert result.level == "D"


def _schema_handler(
    fields: list[dict[str, Any]],
    *,
    version: str = "9.11.0",
    system_status: int = 200,
    seen: list[httpx.Request] | None = None,
) -> Any:
    """A standalone Solr whose ``records`` core declares ``fields``."""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        check_read_only(request)
        path = request.url.path
        if path == SOLR_INFO:
            if system_status != 200:
                return httpx.Response(system_status)
            return httpx.Response(200, json=_info(version))
        if path == "/solr/admin/cores":
            return httpx.Response(
                200,
                json={
                    "responseHeader": {"status": 0},
                    "status": {"records": {"name": "records", "index": {"numDocs": 3}}},
                },
            )
        if path.endswith("/schema/fieldtypes"):
            return httpx.Response(
                200,
                json={
                    "fieldTypes": [
                        {"name": "string", "class": "solr.StrField"},
                        {"name": "text", "class": "solr.TextField"},
                        {"name": "stext", "class": "solr.SortableTextField"},
                        {"name": "pdate", "class": "solr.DatePointField"},
                        {"name": "boolean", "class": "solr.BoolField"},
                    ]
                },
            )
        if path.endswith("/schema/fields"):
            wanted = dict(parse_qsl(urlsplit(str(request.url)).query)).get("fl")
            entries = [f for f in fields if not wanted or f["name"] in wanted.split(",")]
            return httpx.Response(200, json={"fields": entries})
        if path.endswith("/schema/uniquekey"):
            return httpx.Response(200, json={"uniqueKey": "id"})
        if path.endswith("/admin/luke"):
            return httpx.Response(200, json={"fields": {}})
        if path.endswith("/select"):
            # The scoped ``rows=0`` count of the capability check.
            response = {"numFound": 0, "start": 0, "numFoundExact": True, "docs": []}
            return httpx.Response(200, json={"responseHeader": {"status": 0}, "response": response})
        return httpx.Response(404)

    return handler


def _field(name: str, type_: str = "string", **props: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"name": name, "type": type_, "indexed": True, "docValues": True}
    entry.update(props)
    return entry


def _solr(handler: Any) -> SolrAdapter:
    return SolrAdapter(
        "http://127.0.0.1:8983",
        "records",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=0,
        retry_backoff_seconds=0,
    )


# A core every usage of :func:`_solr_config` can rely on.
GOOD_FIELDS = [
    _field("id"),
    _field("type"),
    _field("title", "text", docValues=False),
    _field("title_sort"),
    _field("description", "text", docValues=False),
    _field("subject", multiValued=True),
    _field("creator", multiValued=True),
    _field("modified", "pdate"),
    _field("date.start", "pdate"),
    _field("date.end", "pdate"),
    _field("public", "boolean"),
]


def _solr_config(**overrides: Any) -> AppConfig:
    """Title and description searched, sorted by title, faceted by subject."""
    mapping = AppConfig().model_dump(mode="python")["mapping"]
    mapping["subjects"] = {"source": "subject", "mode": "direct"}
    payload: dict[str, Any] = {
        "backend": {"type": "solr", "url": "http://127.0.0.1:8983", "index": "records"},
        "mapping": mapping,
        "query_fields": {"fields": {"title": "title_sort"}},
        "publication": {
            "fields": {
                "id": {"display": True},
                "type": {"display": True},
                "title": {"display": True, "search": True, "sort": True},
                "description": {"display": True, "search": True},
                "creators": {"display": True},
                "subjects": {"display": True, "facet": True},
            },
            "scope": {
                "visibility": {
                    "strategy": "field_predicate",
                    "field": "public",
                    "values": [True],
                    "unknown": "deny",
                }
            },
        },
    }
    payload.update(overrides)
    return AppConfig.model_validate(payload)


def test_a_qualified_solr_is_assessed_b_through_its_adapter() -> None:
    adapter = _solr(_schema_handler(GOOD_FIELDS, version="10.1.0"))
    assessment = level_check.assess(_solr_config(), adapter)
    assert assessment.level == "B", assessment
    assert (assessment.product, assessment.version) == ("solr", "10.1.0")


def test_a_solr_8_is_assessed_c_and_a_refused_system_information_d() -> None:
    old = level_check.assess(_solr_config(), _solr(_schema_handler(GOOD_FIELDS, version="8.11.4")))
    assert old.level == "C" and old.version == "8.11.4"
    refused = level_check.assess(
        _solr_config(), _solr(_schema_handler(GOOD_FIELDS, system_status=403))
    )
    # Detection needs config-read on /solr/admin/info/system (registry).
    assert refused.level == "D"
    assert "access to the source is refused" in refused.reasons


# ---------------------------------------------------------------------------
# Capability check: what Solr needs
# ---------------------------------------------------------------------------


def _issues(fields: list[dict[str, Any]], **overrides: Any) -> list[Any]:
    return check_capabilities(_solr_config(**overrides), _solr(_schema_handler(fields)))


def _replace(name: str, **props: Any) -> list[dict[str, Any]]:
    return [({**f, **props} if f["name"] == name else f) for f in GOOD_FIELDS]


def test_a_solr_core_that_serves_everything_has_no_blocking_issue() -> None:
    issues = _issues(GOOD_FIELDS)
    assert [i.message for i in issues if i.blocking] == []
    # A multi-valued facet is fine: Solr facets every value.
    assert not any(i.field == "subject" for i in issues)


def test_a_sort_on_a_multi_valued_solr_field_is_refused() -> None:
    issues = [
        i for i in _issues(_replace("title_sort", multiValued=True)) if i.field == "title_sort"
    ]
    # One per sort direction, each blocking.
    assert {i.usage for i in issues} == {"Sort 'title_asc'", "Sort 'title_desc'"}
    for issue in issues:
        assert issue.blocking and issue.problem == "multi_valued"
        assert "several values" in issue.message and "silently" in issue.message


def test_a_multi_valued_tiebreaker_or_datestamp_is_refused() -> None:
    oai = {
        "enabled": True,
        "datestamp_field": "modified",
        "repository_identifier": "repo.example.org",
        "admin_email": "oai@example.org",
        "direct_completeness_acknowledged": True,
    }
    fields = _replace("modified", multiValued=True)
    fields = [({**f, "multiValued": True} if f["name"] == "id" else f) for f in fields]
    blocking = {(i.field, i.problem) for i in _issues(fields, oai=oai) if i.blocking}
    assert {("id", "multi_valued"), ("modified", "multi_valued")} <= blocking


@pytest.mark.parametrize(
    "props",
    [
        {"type": "text", "docValues": False},  # tokenized text
        {"docValues": False, "uninvertible": False},  # indexed only, not uninvertible
        {"indexed": False, "docValues": False},  # stored only
    ],
)
def test_a_solr_sort_or_facet_needs_doc_values_or_an_uninvertible_index(
    props: dict[str, Any],
) -> None:
    for name in ("title_sort", "subject"):
        issues = [i for i in _issues(_replace(name, **props)) if i.field == name and i.blocking]
        assert issues and {i.problem for i in issues} == {"solr_not_sortable"}
        assert all("docValues" in i.message for i in issues)
        assert not any("keyword sub-field" in i.message for i in issues)


def test_an_indexed_uninvertible_string_sorts_and_facets_without_doc_values() -> None:
    fields = _replace("title_sort", docValues=False)
    fields = [({**f, "docValues": False} if f["name"] == "subject" else f) for f in fields]
    assert [i for i in _issues(fields) if i.blocking] == []


def test_a_solr_scope_or_filter_needs_an_exact_non_tokenized_field() -> None:
    # Indexed, without docValues nor uninverting: a term filter still works.
    exact = _replace("public", docValues=False, uninvertible=False)
    assert not [i for i in _issues(exact) if i.field == "public"]
    # Tokenized text cannot be matched exactly: the scope blocks.
    tokenized = _replace("public", type="stext")
    (issue,) = [i for i in _issues(tokenized) if i.field == "public"]
    assert issue.blocking and issue.problem == "scope_unfit"
    # Neither indexed nor docValues: nothing to match.
    stored = _replace("public", indexed=False, docValues=False)
    assert any(i.field == "public" and i.blocking for i in _issues(stored))


def test_the_elasticsearch_messages_are_unchanged() -> None:
    from app.admin_ui.capability_check import CapabilityIssue

    issue = CapabilityIssue("title", "Sort 'title_asc'", "not_sortable")
    assert "keyword sub-field" in issue.message


# ---------------------------------------------------------------------------
# Wizard, step 1: Solr as an engine
# ---------------------------------------------------------------------------


def _start(client: TestClient, csrf: str) -> None:
    client.post("/admin/ui/setup/start", data={"csrf_token": csrf})


def _submit(client: TestClient, csrf: str, **form: str) -> httpx.Response:
    data = {
        "csrf_token": csrf,
        "backend_type": "solr",
        "backend_url": "http://127.0.0.1:8983",
        "auth_mode": "none",
        "action": "next",
    }
    data.update(form)
    return client.post("/admin/ui/setup/backend", data=data, follow_redirects=False)


def test_the_engine_step_offers_solr_and_explains_its_address(
    client: TestClient, admin_ui_session: str
) -> None:
    _start(client, admin_ui_session)
    page = client.get("/admin/ui/setup/backend").text
    assert '<option value="solr"' in page
    assert "without /solr" in page
    assert "http://localhost:8983" in page


def test_a_solr_address_ending_in_solr_is_a_plain_message(
    client: TestClient, admin_ui_session: str
) -> None:
    _start(client, admin_ui_session)
    resp = _submit(client, admin_ui_session, backend_url="http://127.0.0.1:8983/solr/")
    assert resp.status_code == 400
    assert "without /solr" in resp.text and "http://127.0.0.1:8983" in resp.text
    row = container.store.load_setup_draft("admin")
    assert row is not None and row[0]["backend"].get("url", "") == ""


def test_solr_refuses_an_api_key_and_an_unknown_engine_is_refused(
    client: TestClient, admin_ui_session: str
) -> None:
    _start(client, admin_ui_session)
    resp = _submit(client, admin_ui_session, auth_mode="api_key", auth_token_env="T")
    assert resp.status_code == 400 and "basic or bearer" in resp.text
    resp = _submit(client, admin_ui_session, backend_type="redis")
    assert resp.status_code == 400 and "Choose" in resp.text


def test_solr_is_saved_and_the_next_step_asks_for_the_core(
    client: TestClient, admin_ui_session: str
) -> None:
    _start(client, admin_ui_session)
    resp = _submit(client, admin_ui_session)
    assert resp.status_code == 303
    row = container.store.load_setup_draft("admin")
    assert row is not None and row[0]["backend"]["type"] == "solr"
    page = client.get("/admin/ui/setup/source").text
    assert "core" in page and "collection" in page


def test_the_probe_adapter_is_solr_and_never_sends_credentials_in_clear() -> None:
    draft = SetupDraft()
    draft.backend = {"type": "solr", "url": "http://127.0.0.1:8983", "auth": {"mode": "none"}}
    adapter = build_probe_adapter(draft, container.config_manager.config)
    assert isinstance(adapter, SolrAdapter)
    draft.backend = {
        "type": "solr",
        "url": "http://solr.internal:8983",
        "auth": {"mode": "basic", "username": "reader", "password": "typed"},
    }
    with pytest.raises(AppError) as excinfo:
        build_probe_adapter(draft, container.config_manager.config)
    assert excinfo.value.details["field"] == "backend.url"


def _probe_with(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    import app.admin_ui.routes as routes_mod

    monkeypatch.setattr(routes_mod, "build_probe_adapter", lambda _d, _live: _solr(handler))


def test_testing_a_solr_records_its_version_and_the_registry_evidence(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[httpx.Request] = []
    _probe_with(monkeypatch, _schema_handler(GOOD_FIELDS, seen=seen))
    _start(client, admin_ui_session)
    resp = _submit(client, admin_ui_session, action="test")
    assert resp.status_code == 200, resp.text
    assert "Connection successful" in resp.text and "9.11.0" in resp.text
    payload, _ = container.store.load_setup_draft("admin")  # type: ignore[misc]
    assert payload["detected_version"] == "9.11.0"
    (evidence,) = payload["detection_evidence"]
    assert evidence["path"] == SOLR_INFO
    assert (evidence["signature"], evidence["class"]) == ("solr_system_info", "confirmed")
    # One request: the system information, read once.
    assert [r.url.path for r in seen] == [SOLR_INFO]
    assert "solr_home" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("handler", "words"),
    [
        (_schema_handler(GOOD_FIELDS, version="8.11.4"), "Solr 8.11.4 is not supported"),
        (lambda r: httpx.Response(404, text="Not Found"), "did not answer like Solr"),
        (lambda r: httpx.Response(401), "credentials"),
    ],
)
def test_testing_what_is_not_a_supported_solr_is_a_plain_message(
    client: TestClient,
    admin_ui_session: str,
    monkeypatch: pytest.MonkeyPatch,
    handler: Any,
    words: str,
) -> None:
    _probe_with(monkeypatch, handler)
    _start(client, admin_ui_session)
    resp = _submit(client, admin_ui_session, action="test")
    assert resp.status_code == 400
    assert words in resp.text
    assert "Traceback" not in resp.text


def test_the_source_step_lists_the_solr_cores_and_scans_the_one_there_is(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _probe_with(monkeypatch, _schema_handler(GOOD_FIELDS))
    _start(client, admin_ui_session)
    _submit(client, admin_ui_session)
    resp = client.post(
        "/admin/ui/setup/source",
        data={"csrf_token": admin_ui_session, "index": "", "action": "scan"},
    )
    assert resp.status_code == 200, resp.text
    payload, _ = container.store.load_setup_draft("admin")  # type: ignore[misc]
    assert payload["available_indices"] == ["records"]
    assert payload["source"]["index"] == "records"


def test_a_solr_core_name_follows_solr_rules_not_elasticsearch_ones(
    client: TestClient, admin_ui_session: str
) -> None:
    _start(client, admin_ui_session)
    _submit(client, admin_ui_session)
    ok = client.post(
        "/admin/ui/setup/source",
        data={"csrf_token": admin_ui_session, "index": "Records_1", "action": "next"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    bad = client.post(
        "/admin/ui/setup/source",
        data={"csrf_token": admin_ui_session, "index": "a/b", "action": "next"},
    )
    assert bad.status_code == 400 and "Solr core or collection" in bad.text


# ---------------------------------------------------------------------------
# Discovery: Solr's conventional port, within the CON-03 budget
# ---------------------------------------------------------------------------


def test_default_discovery_includes_solr_on_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SILENE_DISCOVERY_HOSTS", raising=False)
    urls = setup_service._candidate_urls()
    assert "http://localhost:8983" in urls
    assert len(urls) <= ProbeBudget().max_requests


def test_discovery_reads_solr_at_its_system_information_only() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.port == 8983 and request.url.path == SOLR_INFO:
            return httpx.Response(200, json=_info("10.1.0"))
        if request.url.port == 9200 and request.url.path == "/":
            # A Solr body at an engine root is not a Solr.
            return httpx.Response(200, json=_info("9.11.0"))
        raise httpx.ConnectError("refused", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        found = discover_backend_candidates(
            urls=["http://localhost:8983", "http://localhost:9200"], client=client
        )
    by_url = {c.url: c for c in found}
    solr = by_url["http://localhost:8983"]
    assert (solr.status, solr.backend_type, solr.version) == ("ok", "solr", "10.1.0")
    assert by_url["http://localhost:9200"].backend_type is None
    assert all("authorization" not in r.headers for r in seen)


def test_discovery_flags_an_unsupported_solr() -> None:
    resp = httpx.Response(200, json=_info("8.11.4"))
    cand = _interpret_probe("http://localhost:8983", resp, solr=True)
    assert cand.status == "unsupported_version"
    assert "9.x or 10.x" in (cand.message or "")


def test_discovery_spends_the_con03_budget() -> None:
    active = 0
    peak = 0
    lock = threading.Lock()

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        try:
            time.sleep(0.3)
        finally:
            with lock:
                active -= 1
        return httpx.Response(404)

    urls = [f"http://localhost:{9000 + n}" for n in range(30)]
    budget = ProbeBudget(max_requests=6, concurrency=2, per_request_seconds=2.0, total_seconds=0.5)
    started = time.monotonic()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        found = discover_backend_candidates(urls=urls, client=client, budget=budget)
    assert time.monotonic() - started < 2.0
    assert peak <= 2
    assert len(found) == 6  # never more probes than the budget
    assert any("deadline" in (c.message or "") for c in found)


def test_discovery_use_accepts_solr(client: TestClient, admin_ui_session: str) -> None:
    container.store.save_setup_draft("admin", SetupDraft().to_json(), "backend")
    client.post(
        "/admin/ui/setup/discover/use",
        data={
            "csrf_token": admin_ui_session,
            "url": "http://localhost:8983",
            "backend_type": "solr",
        },
    )
    payload, _ = container.store.load_setup_draft("admin")  # type: ignore[misc]
    assert (payload["backend"]["type"], payload["backend"]["url"]) == (
        "solr",
        "http://localhost:8983",
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_check_backend_reports_a_solr_core(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.cli import cmd_check_backend

    monkeypatch.setattr(container, "adapter", _solr(_schema_handler(GOOD_FIELDS)))
    assert cmd_check_backend(None) == 0  # type: ignore[arg-type]
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "ok"
    assert out["backend"]["core"] == "records" and out["backend"]["num_docs"] == 3
    assert out["engine"] == {"product": "solr", "version": "9.11.0"}


def test_check_backend_explains_an_unsupported_solr(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.cli import cmd_check_backend

    monkeypatch.setattr(container, "adapter", _solr(_schema_handler(GOOD_FIELDS, version="8.11.4")))
    assert cmd_check_backend(None) == 3  # type: ignore[arg-type]
    err = capsys.readouterr().err
    assert "not supported" in err and "9.x and 10.x" in err
    assert "(code: unsupported_backend_version)" in err
