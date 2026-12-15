"""Regression tests for the phase 2 consolidation (docs/remediation-plan.md).

One section per task id (R2.x). Each test fails on the code before its fix.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.connectors.contracts import SearchPage
from app.dependencies import container
from app.main import app
from tests._fakes import full_capabilities, harvest_page
from tests._publication import approve, authorized, open_scope

# ---------------------------------------------------------------------------
# R2.1 — no public cursor
# ---------------------------------------------------------------------------


def test_r2_1_cursor_is_an_unknown_parameter(client: TestClient) -> None:
    response = client.get("/v1/search", params={"q": "x", "cursor": "WyJhIl0"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_parameter"


def test_r2_1_max_depth_has_no_bypass(client: TestClient) -> None:
    depth = container.policy.profile.max_depth
    response = client.get("/v1/search", params={"q": "x", "page": depth, "page_size": 50})
    assert response.status_code == 400


def test_r2_1_no_cursor_in_any_public_representation(client: TestClient) -> None:
    for params, headers in (
        ({"q": "x"}, {}),
        ({"q": "x", "include_fields": "title"}, {}),
        ({"q": "x"}, {"accept": "application/ld+json"}),
    ):
        response = client.get("/v1/search", params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert "cursor" not in response.text
    assert "cursor" not in json.dumps(app.openapi())


# ---------------------------------------------------------------------------
# R2.3 / R2.4 / R2.5 — backend-side OAI harvest contract
# ---------------------------------------------------------------------------

import xml.etree.ElementTree as ET  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter  # noqa: E402
from app.config.models import AppConfig, QueryFieldsConfig  # noqa: E402

_OAI = "{http://www.openarchives.org/OAI/2.0/}"
PAGE = 5


@pytest.fixture
def oai(client: TestClient) -> Any:
    cfg = container.config_manager.config
    cfg.oai.enabled = True
    cfg.publication.anonymous_capabilities = ["search", "oai"]
    cfg.oai.datestamp_field = "modified"
    cfg.oai.repository_identifier = "repo.example.org"
    cfg.oai.admin_email = "oai@example.org"
    cfg.oai.direct_completeness_acknowledged = True
    cfg.publication.status = "public"
    container.policy.profile.page_size_max = PAGE
    return container.adapter


def _docs(n: int, *, day: str = "2024-01-01", prefix: str = "r") -> list[dict[str, Any]]:
    return [
        {
            "id": f"{prefix}{i:03d}",
            "type": "object",
            "title": f"T{i}",
            "modified": f"{day}T00:00:{i % 60:02d}Z",
        }
        for i in range(n)
    ]


def _list(client: TestClient, **params: str) -> ET.Element:
    response = client.get("/v1/oai", params={"verb": "ListIdentifiers", **params})
    assert response.status_code == 200, response.text
    return ET.fromstring(response.text)


def _ids(root: ET.Element) -> list[str]:
    return [e.text.rsplit(":", 1)[-1] for e in root.iter(f"{_OAI}identifier") if e.text]


def _token(root: ET.Element) -> ET.Element | None:
    return root.find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")


def _harvest_all(client: TestClient, **params: str) -> list[str]:
    root = _list(client, metadataPrefix="oai_dc", **params)
    seen = _ids(root)
    token = _token(root)
    while token is not None and token.text:
        root = _list(client, resumptionToken=token.text)
        seen += _ids(root)
        token = _token(root)
    return seen


def test_r2_4_from_until_reach_the_backend_as_a_range() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"hits": {"total": {"value": 0}, "hits": []}})

    adapter = ElasticsearchAdapter(
        "http://es:9200", "idx", client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    harvest_page(
        adapter,
        datestamp_field="modified",
        from_inclusive="2024-01-01T00:00:00Z",
        until_exclusive="2024-02-01T00:00:00Z",
        search_after=[1, "a"],
        size=6,
        scope=open_scope(),
    )
    body = bodies[0]
    assert {"exists": {"field": "modified"}} in body["query"]["bool"]["filter"]
    assert {"exists": {"field": "id"}} in body["query"]["bool"]["filter"]
    assert {
        "range": {
            "modified": {
                "gte": "2024-01-01T00:00:00Z",
                "lt": "2024-02-01T00:00:00Z",
                "format": "strict_date_optional_time",
            }
        }
    } in body["query"]["bool"]["filter"]
    assert body["sort"] == [{"modified": "asc"}, {"id": "asc"}]
    assert body["search_after"] == [1, "a"] and body["size"] == 6
    assert body["track_total_hits"] is True and "from" not in body


def test_r2_4_every_non_final_page_is_full_and_size_is_exact(client: TestClient, oai: Any) -> None:
    # 20 records outside the window first in id order, 7 inside: Python-side
    # filtering used to return short or empty pages and a wrong total.
    oai.oai_docs = _docs(20, day="2023-06-01", prefix="old") + _docs(7, day="2024-03-01")
    root = _list(client, metadataPrefix="oai_dc", **{"from": "2024-01-01"})
    assert len(_ids(root)) == PAGE
    assert _token(root).get("completeListSize") == "7"
    assert sorted(_harvest_all(client, **{"from": "2024-01-01"})) == [f"r{i:03d}" for i in range(7)]


def test_r2_4_oai_requires_a_datestamp_field() -> None:
    identity = {
        "repository_identifier": "repo.example.org",
        "admin_email": "oai@example.org",
        "direct_completeness_acknowledged": True,
    }
    with pytest.raises(ValidationError, match="datestamp"):
        AppConfig.model_validate({"oai": {"enabled": True, **identity}})
    ok = AppConfig.model_validate(
        {
            "oai": {"enabled": True, **identity},
            "mapping": {
                **AppConfig().model_dump()["mapping"],
                "timestamps.updated_at": {"source": "modified"},
            },
        }
    )
    assert ok.effective_oai_datestamp_field() == "modified"


def test_r2_5_exact_multiple_of_page_size_ends_without_an_empty_page(
    client: TestClient, oai: Any
) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    first = _list(client, metadataPrefix="oai_dc")
    assert len(_ids(first)) == PAGE and _token(first).text
    second = _list(client, resumptionToken=_token(first).text)
    assert len(_ids(second)) == PAGE
    last = _token(second)
    assert last is not None and not last.text and last.get("cursor") == str(PAGE)
    assert oai.harvest_calls == 2


def test_r2_5_single_page_has_no_token_and_empty_repo_is_no_records_match(
    client: TestClient, oai: Any
) -> None:
    oai.oai_docs = _docs(PAGE)
    assert _token(_list(client, metadataPrefix="oai_dc")) is None
    oai.oai_docs = []
    err = _list(client, metadataPrefix="oai_dc").find(f"{_OAI}error")
    assert err is not None and err.get("code") == "noRecordsMatch"


def test_r2_3_concurrent_modification_is_never_duplicated_nor_lost(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import oai_provider

    start = datetime(2024, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
    clock = {"now": start}
    monkeypatch.setattr(oai_provider, "_utcnow", lambda: clock["now"])
    oai.oai_docs = _docs(3 * PAGE)

    first = _list(client, metadataPrefix="oai_dc")
    seen = _ids(first)
    # While the harvester pages: one record already delivered and one not
    # yet delivered are modified (their datestamp moves to "now").
    clock["now"] = start + timedelta(minutes=5)
    stamp = clock["now"].strftime("%Y-%m-%dT%H:%M:%SZ")
    for doc in oai.oai_docs:
        if doc["id"] in {"r000", "r012"}:
            doc["modified"] = stamp
    token = _token(first)
    while token is not None and token.text:
        page = _list(client, resumptionToken=token.text)
        seen += _ids(page)
        token = _token(page)
    assert len(seen) == len(set(seen)), "a record was listed twice"
    assert "r012" not in seen  # moved past the frozen bound

    # The next incremental harvest, from the previous start, catches both.
    clock["now"] = start + timedelta(hours=1)
    incremental = _harvest_all(client, **{"from": start.strftime("%Y-%m-%dT%H:%M:%SZ")})
    assert sorted(incremental) == ["r000", "r012"]


# ---------------------------------------------------------------------------
# R2.2 — signed, versioned, expiring, bound resumption tokens
# ---------------------------------------------------------------------------


def _first_token(client: TestClient, verb: str = "ListIdentifiers", **params: str) -> str:
    response = client.get("/v1/oai", params={"verb": verb, "metadataPrefix": "oai_dc", **params})
    root = ET.fromstring(response.text)
    element = root.find(f"{_OAI}{verb}/{_OAI}resumptionToken")
    assert element is not None and element.text
    return element.text


def _resume_error(client: TestClient, token: str, verb: str = "ListIdentifiers") -> str | None:
    response = client.get("/v1/oai", params={"verb": verb, "resumptionToken": token})
    err = ET.fromstring(response.text).find(f"{_OAI}error")
    return None if err is None else err.get("code")


def test_r2_2_token_is_versioned_signed_and_announces_expiry(client: TestClient, oai: Any) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    response = client.get("/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"})
    element = ET.fromstring(response.text).find(f"{_OAI}ListIdentifiers/{_OAI}resumptionToken")
    assert element.text.startswith("v1.") and element.text.count(".") == 2
    expiry = datetime.strptime(element.get("expirationDate"), "%Y-%m-%dT%H:%M:%SZ")
    assert timedelta(hours=23) < expiry.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)
    assert _resume_error(client, element.text) is None


def test_r2_2_tampered_token_is_rejected(client: TestClient, oai: Any) -> None:
    import base64

    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    version, body, sig = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    payload["o"] = 0
    payload["a"] = [0, "a"]
    forged_body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    assert _resume_error(client, f"{version}.{forged_body}.{sig}") == "badResumptionToken"
    assert _resume_error(client, f"v2.{body}.{sig}") == "badResumptionToken"


def test_r2_2_token_is_bound_to_its_verb(client: TestClient, oai: Any) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client, "ListIdentifiers")
    assert _resume_error(client, token, verb="ListRecords") == "badResumptionToken"


def test_r2_2_expired_token_is_rejected(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import oai_provider

    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    monkeypatch.setattr(oai_provider, "_utcnow", lambda: later)
    assert _resume_error(client, token) == "badResumptionToken"


@pytest.mark.parametrize(
    "change",
    [
        lambda cfg: setattr(cfg.oai, "datestamp_field", "issued"),
        lambda cfg: setattr(cfg.query_fields, "tiebreaker", "ark"),
        lambda cfg: setattr(cfg.backend, "index", "other_index"),
    ],
    ids=["datestamp-field", "tiebreaker", "index"],
)
def test_r2_2_token_is_bound_to_the_list_it_came_from(
    client: TestClient, oai: Any, change: Any
) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    change(container.config_manager.config)
    assert _resume_error(client, token) == "badResumptionToken"


def test_r2_2_token_from_another_repository_is_rejected(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import oai_provider

    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    monkeypatch.setattr(oai_provider, "_repository_identity", lambda: ("elsewhere", "Other"))
    assert _resume_error(client, token) == "badResumptionToken"


def test_r2_2_rotating_the_key_invalidates_tokens(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    monkeypatch.setenv("SILENE_OAI_TOKEN_KEY", "ab" * 32)
    assert _resume_error(client, token) == "badResumptionToken"


# ---------------------------------------------------------------------------
# R2.6 — a backend outage is not a bad resumption token
# ---------------------------------------------------------------------------


def _outage(*_: Any, **__: Any) -> Any:
    from app.errors import AppError

    raise AppError("backend_unavailable", "Backend is unavailable", status_code=503)


def test_r2_6_outage_during_resumption_is_503_and_token_survives(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    real = oai.next
    monkeypatch.setattr(oai, "next", _outage)
    down = client.get("/v1/oai", params={"verb": "ListIdentifiers", "resumptionToken": token})
    assert down.status_code == 503
    assert down.headers["Retry-After"].isdigit()
    assert "badResumptionToken" not in down.text
    monkeypatch.setattr(oai, "next", real)
    assert _resume_error(client, token) is None  # same token, once the backend is back


def test_r2_6_outage_on_first_request_is_503(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oai, "next", _outage)
    response = client.get("/v1/oai", params={"verb": "ListRecords", "metadataPrefix": "oai_dc"})
    assert response.status_code == 503 and "Retry-After" in response.headers


def test_r2_6_backend_rejection_of_a_resumed_query_is_bad_token(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.errors import AppError

    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)

    def rejected(*_: Any, **__: Any) -> Any:
        raise AppError("backend_rejected_request", "bad search_after", status_code=502)

    monkeypatch.setattr(oai, "next", rejected)
    assert _resume_error(client, token) == "badResumptionToken"


# ---------------------------------------------------------------------------
# R2.7 — no invented datestamps
# ---------------------------------------------------------------------------


def test_r2_7_records_without_datestamp_are_not_harvested(client: TestClient, oai: Any) -> None:
    oai.oai_docs = [
        *_docs(2),
        {"id": "undated", "type": "object", "title": "No date"},
        {"id": "garbage", "type": "object", "modified": "vers 1880"},
    ]
    assert sorted(_harvest_all(client)) == ["r000", "r001"]


def test_r2_7_get_record_without_datestamp_is_id_does_not_exist(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oai, "get_record", lambda rid, _scope: {"id": rid, "type": "object"})
    response = client.get(
        "/v1/oai",
        params={
            "verb": "GetRecord",
            "metadataPrefix": "oai_dc",
            "identifier": "oai:repo.example.org:undated",
        },
    )
    assert ET.fromstring(response.text).find(f"{_OAI}error").get("code") == "idDoesNotExist"
    # Twice in a row: nothing time-dependent leaks into the answer.
    assert "datestamp" not in response.text


def test_r2_7_datestamp_is_stable_across_requests(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app import oai_provider

    oai.oai_docs = _docs(1)
    first = client.get("/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"})
    monkeypatch.setattr(oai_provider, "_utcnow", lambda: datetime(2030, 1, 1, tzinfo=timezone.utc))
    second = client.get("/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"})
    stamp = lambda r: ET.fromstring(r.text).find(f".//{_OAI}datestamp").text  # noqa: E731
    assert stamp(first) == stamp(second) == "2024-01-01T00:00:00Z"


def test_r2_7_earliest_datestamp_is_the_real_minimum(
    client: TestClient, oai: Any, caplog: pytest.LogCaptureFixture
) -> None:
    oai.oai_docs = [*_docs(3, day="2019-03-04"), {"id": "undated", "type": "object"}]
    with caplog.at_level("WARNING", logger="silene.oai_provider"):
        response = client.get("/v1/oai", params={"verb": "Identify"})
    earliest = ET.fromstring(response.text).find(f".//{_OAI}earliestDatestamp").text
    assert earliest == "2019-03-04T00:00:00Z"
    assert "missing=1" in caplog.text


# ---------------------------------------------------------------------------
# R2.8 — Identify is configured, never a placeholder
# ---------------------------------------------------------------------------


def test_r2_8_oai_requires_identity_when_enabled() -> None:
    mapping = {**AppConfig().model_dump()["mapping"], "timestamps.updated_at": {"source": "m"}}
    with pytest.raises(ValidationError, match=r"repository_identifier and oai\.admin_email"):
        AppConfig.model_validate({"oai": {"enabled": True}, "mapping": mapping})
    for bad in ({"repository_identifier": "silene"}, {"admin_email": "admin@localhost"}):
        with pytest.raises(ValidationError):
            AppConfig.model_validate({"oai": bad})


def test_r2_8_identify_publishes_configured_identity(client: TestClient, oai: Any) -> None:
    container.config_manager.config.oai.repository_name = "Bibliothèque & Archives"
    root = ET.fromstring(client.get("/v1/oai", params={"verb": "Identify"}).text)
    assert root.find(f".//{_OAI}repositoryName").text == "Bibliothèque & Archives"
    assert root.find(f".//{_OAI}adminEmail").text == "oai@example.org"
    ns = "{http://www.openarchives.org/OAI/2.0/oai-identifier}"
    assert root.find(f".//{ns}repositoryIdentifier").text == "repo.example.org"
    assert "localhost" not in ET.tostring(root, encoding="unicode")


def test_r2_8_local_identifiers_are_encoded_and_round_trip(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    rid = "ark:/12148/bt v1 é#%"
    oai.oai_docs = [{"id": rid, "type": "object", "modified": "2024-01-01T00:00:00Z"}]
    root = _list(client, metadataPrefix="oai_dc")
    identifier = root.find(f".//{_OAI}identifier").text
    assert identifier == "oai:repo.example.org:ark:/12148/bt%20v1%20%C3%A9%23%25"
    asked: list[str] = []

    def get_record(record_id: str, scope: Any) -> dict[str, Any]:
        asked.append(record_id)
        return {"id": record_id, "type": "object", "modified": "2024-01-01T00:00:00Z"}

    monkeypatch.setattr(oai, "get_record", get_record)
    response = client.get(
        "/v1/oai",
        params={"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": identifier},
    )
    assert ET.fromstring(response.text).find(f"{_OAI}error") is None
    assert asked == [rid]
    other = client.get(
        "/v1/oai",
        params={"verb": "GetRecord", "metadataPrefix": "oai_dc", "identifier": "oai:other.org:x"},
    )
    assert ET.fromstring(other.text).find(f"{_OAI}error").get("code") == "idDoesNotExist"
    assert asked == [rid]


# ---------------------------------------------------------------------------
# R2.11 — ETag safe for indices written outside Silene
# ---------------------------------------------------------------------------


class _MutableIndex:
    """Stand-in for an index that another process writes to."""

    capabilities = full_capabilities

    def __init__(self) -> None:
        self.title = "Before"
        self.calls = 0

    def search(self, query: Any) -> SearchPage:
        self.calls += 1
        doc = {"id": "r1", "type": "object", "title": self.title}
        return SearchPage(documents=(doc,), total=1)

    def get_record(self, record_id: str, scope: Any) -> dict[str, Any]:
        self.calls += 1
        return {"id": record_id, "type": "object", "title": self.title}

    def get_facets(self, query: Any) -> dict[str, dict[str, int]]:
        self.calls += 1
        return {"type": {self.title: 1}}


@pytest.mark.parametrize(
    ("path", "headers"),
    [
        ("/v1/search?q=x", {}),
        ("/v1/search?q=x&format=csv", {}),
        ("/v1/search?q=x", {"accept": "application/ld+json"}),
        ("/v1/search?q=x&include_fields=title", {}),
        ("/v1/records/r1", {}),
        ("/v1/records/r1", {"accept": "application/ld+json"}),
        ("/v1/facets?q=x&facet=type", {}),
    ],
)
def test_r2_11_external_write_is_visible_through_if_none_match(
    client: TestClient, path: str, headers: dict[str, str]
) -> None:
    index = _MutableIndex()
    container.adapter = index  # type: ignore[assignment]
    container.config_manager.config.publication.anonymous_capabilities = ["search", "csv"]
    first = client.get(path, headers=headers)
    assert first.status_code == 200, first.text
    etag = first.headers["ETag"]
    # Unchanged index: the revalidation queries the backend and answers 304.
    calls = index.calls
    unchanged = client.get(path, headers={**headers, "If-None-Match": etag})
    assert unchanged.status_code == 304
    assert index.calls == calls + 1
    # Another process updates the index; Silene knows nothing about it.
    index.title = "After"
    changed = client.get(path, headers={**headers, "If-None-Match": etag})
    assert changed.status_code == 200
    assert "After" in changed.text
    assert changed.headers["ETag"] != etag


def test_r2_11_representations_have_distinct_etags(client: TestClient) -> None:
    container.adapter = _MutableIndex()  # type: ignore[assignment]
    plain = client.get("/v1/records/r1").headers["ETag"]
    linked = client.get("/v1/records/r1", headers={"accept": "application/ld+json"})
    assert linked.headers["ETag"] != plain
    assert client.get("/v1/records/r1", headers={"If-None-Match": "*"}).status_code == 200


# ---------------------------------------------------------------------------
# R2.12 — config and secret files are saved together or not at all
# ---------------------------------------------------------------------------


def _basic_auth_config(password: str) -> AppConfig:
    cfg = AppConfig()
    cfg.backend.auth.mode = "basic"
    cfg.backend.auth.username = "silene"
    cfg.backend.auth.password = password
    return cfg


def _snapshot(directory: Any) -> dict[str, bytes]:
    return {
        str(p.relative_to(directory)): p.read_bytes()
        for p in sorted(directory.rglob("*"))
        if p.is_file()
    }


def test_r2_12_yaml_failure_after_staging_secrets_changes_nothing(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import revisions
    from app.config.manager import ConfigManager

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    manager = ConfigManager(tmp_path)
    manager.save(_basic_auth_config("old-password"))
    before = _snapshot(tmp_path)
    assert before["secrets/backend_password.1"] == b"old-password"

    def failing_checkpoint(step: str) -> None:
        # The new secret is already written when the revision fails: what
        # this write left is removed, the active revision stays.
        if step == "config":
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(revisions, "_checkpoint", failing_checkpoint)
    with pytest.raises(OSError):
        manager.save(_basic_auth_config("new-password"))
    monkeypatch.setattr(revisions, "_checkpoint", lambda step: None)

    assert _snapshot(tmp_path) == before  # same files, same contents, no temp left
    assert manager.config.backend.auth.password == "old-password"
    reloaded = ConfigManager(tmp_path)
    assert reloaded.revision == 1
    assert reloaded.config.backend.auth.resolve_password() == "old-password"


def test_r2_12_secret_failure_leaves_the_revision_untouched(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import revisions
    from app.config.manager import ConfigManager

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    manager = ConfigManager(tmp_path)
    manager.save(_basic_auth_config("old-password"))
    before = _snapshot(tmp_path)

    real_open = revisions.os.open

    def failing_open(path: Any, *args: Any) -> int:
        if "backend_password" in str(path):
            raise PermissionError(13, "read-only secrets dir")
        return real_open(path, *args)

    monkeypatch.setattr(revisions.os, "open", failing_open)
    with pytest.raises(PermissionError):
        manager.save(_basic_auth_config("new-password"))
    assert _snapshot(tmp_path) == before


def test_r2_12_saved_files_are_private(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    import stat

    from app.config.manager import ConfigManager

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    manager = ConfigManager(tmp_path)
    manager.save(_basic_auth_config("pw"))
    revision = tmp_path / "config" / "revisions" / "1"
    for path in (
        revision / "silene.yaml",
        revision / "manifest.json",
        tmp_path / "config" / "active.json",
        tmp_path / "secrets" / "backend_password.1",
    ):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    for directory in (revision, tmp_path / "config", tmp_path / "secrets"):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700


# ---------------------------------------------------------------------------
# R2.13 — stale secrets and drafts are purged
# ---------------------------------------------------------------------------


def test_r2_13_switching_auth_mode_keeps_the_old_secret_while_a_revision_cites_it(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config.manager import ConfigManager
    from app.config.revisions import RevisionStore

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    manager = ConfigManager(tmp_path)
    manager.save(_basic_auth_config("old-password"))
    password_file = tmp_path / "secrets" / "backend_password.1"
    assert password_file.exists()

    bearer = AppConfig()
    bearer.backend.auth.mode = "bearer"
    bearer.backend.auth.token = "tok"
    manager.save(bearer)
    # Revision 1 still cites it: a rollback must find it.
    assert password_file.read_text() == "old-password"
    assert (tmp_path / "secrets" / "backend_token.2").read_text() == "tok"

    manager.store = RevisionStore(tmp_path, keep=2)
    manager.save(AppConfig())  # auth: none; revision 1 leaves the history
    assert not password_file.exists()
    assert sorted(p.name for p in (tmp_path / "secrets").iterdir()) == ["backend_token.2"]
    manager.save(AppConfig())  # revision 2 leaves the history too
    assert list((tmp_path / "secrets").iterdir()) == []


def test_r2_13_operator_secret_files_are_never_deleted(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config.manager import ConfigManager
    from app.config.revisions import RevisionStore

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    (tmp_path / "secrets").mkdir()
    own = tmp_path / "secrets" / "vault_password"
    own.write_text("operator-managed")
    manager = ConfigManager(tmp_path)
    manager.store = RevisionStore(tmp_path, keep=1)
    manager.save(AppConfig())
    manager.save(AppConfig())
    manager.store.recover()
    assert own.read_text() == "operator-managed"


def test_r2_13_migration_scrubs_legacy_draft_secrets(tmp_path: Any) -> None:
    import sqlite3
    from datetime import datetime, timedelta, timezone

    from app.storage.migrations import MIGRATIONS
    from app.storage.sqlite_store import SQLiteStore

    db = tmp_path / "legacy.sqlite3"
    store = SQLiteStore(db)
    store.initialize()
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM schema_version WHERE version = 12")
        now = datetime.now(timezone.utc)
        legacy = {"first_key": {"key_id": "partner", "key": "silene_live_SECRET"}, "step": "keys"}
        conn.execute(
            "INSERT INTO setup_drafts (key_id, payload, step, updated_at) VALUES (?, ?, ?, ?)",
            ("fresh", json.dumps(legacy), "keys", now.isoformat()),
        )
        stale = {"backend": {"auth": {"mode": "basic", "password": "pw"}}}
        conn.execute(
            "INSERT INTO setup_drafts (key_id, payload, step, updated_at) VALUES (?, ?, ?, ?)",
            ("stale", json.dumps(stale), "backend", (now - timedelta(days=3)).isoformat()),
        )
    SQLiteStore(db).initialize()  # runs pending migrations
    with sqlite3.connect(db) as conn:
        rows = dict(conn.execute("SELECT key_id, payload FROM setup_drafts").fetchall())
        versions = {v for (v,) in conn.execute("SELECT version FROM schema_version")}
    assert set(rows) == {"fresh"}
    assert "silene_live_SECRET" not in rows["fresh"]
    assert json.loads(rows["fresh"])["first_key"] == {"key_id": "partner"}
    assert max(m.version for m in MIGRATIONS) in versions


# ---------------------------------------------------------------------------
# R2.14 — a reload never closes an adapter that is still serving requests
# ---------------------------------------------------------------------------


class _SlowBackend:
    """Real HTTP server answering every search after ``delay`` seconds."""

    def __init__(self, delay: float) -> None:
        import http.server
        import threading

        backend = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                import time

                length = int(self.headers.get("content-length") or 0)
                self.rfile.read(length)
                time.sleep(backend.delay)
                body = json.dumps({"hits": {"total": {"value": 0}, "hits": []}}).encode()
                self.send_response(200)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                return

        self.delay = delay
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_r2_14_in_flight_request_survives_a_reload(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import time

    from app.adapters.factory import build_adapter
    from app.schemas.query import NormalizedQuery

    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    backend = _SlowBackend(delay=0.6)
    try:
        cfg = container.config_manager.config.model_copy(deep=True)
        cfg.backend.url = backend.url
        cfg.backend.max_retries = 0
        old = build_adapter(cfg)
        container.adapter = old
        outcome: dict[str, Any] = {}

        def in_flight() -> None:
            try:
                outcome["result"] = container.adapter.search(authorized(NormalizedQuery(q="x")))
            except Exception as exc:  # pragma: no cover - the failure being tested
                outcome["error"] = exc

        worker = threading.Thread(target=in_flight)
        worker.start()
        time.sleep(0.2)  # the request is now waiting on the backend
        container.reload(cfg)
        assert container.adapter is not old
        worker.join(timeout=10)
        assert "error" not in outcome, outcome.get("error")
        assert outcome["result"].total == 0
        deadline = time.monotonic() + 10
        while not old.client.is_closed and time.monotonic() < deadline:
            time.sleep(0.05)
        assert old.client.is_closed  # released once idle: no descriptor leak
    finally:
        backend.close()


# ---------------------------------------------------------------------------
# R2.15 — identifier only in ``_id``; tie-breaker missing from the index
# ---------------------------------------------------------------------------

from app.schemas.query import NormalizedQuery  # noqa: E402


def _id_only_adapter(handler: Any) -> ElasticsearchAdapter:
    return ElasticsearchAdapter(
        "http://es:9200", "idx", client=httpx.Client(transport=httpx.MockTransport(handler))
    )


def test_r2_15_search_maps_records_whose_id_is_only_in_underscore_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    hits = [{"_id": "ark:/12148/bpt6k1", "_source": {"type": "book", "title": "Atlas"}}]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"hits": {"total": {"value": 1}, "hits": hits}})

    monkeypatch.setattr(container.adapter, "search", _id_only_adapter(handler).search)
    response = client.get("/v1/search", params={"q": "atlas"})
    assert response.status_code == 200, response.text
    assert [r["id"] for r in response.json()["results"]] == ["ark:/12148/bpt6k1"]
    assert '"_id"' not in response.text


def test_r2_15_get_record_passes_underscore_id_to_the_mapper() -> None:
    adapter, _ = _lookup_adapter([], {"_id": "rec 1", "_source": {"title": "Sans id"}})
    document = adapter.get_record("rec 1", open_scope())
    assert document == {"title": "Sans id", "_id": "rec 1"}
    record = container.mapper.map_record(document)
    assert record.id == "rec 1"
    assert '"_id"' not in record.model_dump_json()


def test_r2_15_public_sort_survives_a_missing_tie_breaker() -> None:
    adapter = _id_only_adapter(lambda _r: httpx.Response(200, json={}))
    body = adapter.translate_query(authorized(NormalizedQuery(q="x", sort="title_asc")))
    assert body["sort"][-1] == {"id": {"order": "asc", "unmapped_type": "keyword"}}


def test_r2_15_field_caps_reports_sortability_across_indices() -> None:
    payload = {
        "fields": {
            "id": {"keyword": {"type": "keyword", "searchable": True, "aggregatable": True}},
            "title": {"text": {"type": "text", "searchable": True, "aggregatable": False}},
            "ark": {
                "keyword": {
                    "type": "keyword",
                    "searchable": True,
                    "aggregatable": True,
                    "indices": ["a"],
                },
                "unmapped": {
                    "type": "unmapped",
                    "searchable": False,
                    "aggregatable": False,
                    "indices": ["b"],
                },
            },
        }
    }
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=payload)

    caps = _id_only_adapter(handler).field_caps(["title", "id", "ark", "absent"])
    assert seen[0].url.path == "/idx/_field_caps"
    assert seen[0].url.params["fields"] == "absent,ark,id,title"
    assert caps["id"]["aggregatable"] is True
    assert caps["title"] == {"types": ["text"], "searchable": True, "aggregatable": False}
    assert caps["ark"]["aggregatable"] is False  # missing from index b
    assert "absent" not in caps


@pytest.mark.parametrize(
    ("change", "field"),
    [
        (lambda m: m.pop("id"), "id"),
        (lambda m: m.__setitem__("id", "text"), "id"),
        (lambda m: m.__setitem__("modified", "keyword"), "modified"),
        (lambda m: m.pop("modified"), "modified"),
        (lambda m: m.__setitem__("modified", "date_nanos"), "modified"),
    ],
    ids=[
        "id-only-in-_id",
        "text-tiebreaker",
        "keyword-datestamp",
        "absent-datestamp",
        "date-nanos-datestamp",
    ],
)
def test_r2_15_oai_refuses_an_index_without_a_total_order(
    client: TestClient, oai: Any, change: Any, field: str
) -> None:
    change(oai.mapped_fields)
    calls = oai.harvest_calls
    response = client.get("/v1/oai", params={"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"})
    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "invalid_configuration"
    assert f'"{field}"' not in json.dumps(error)  # mapping details stay in the operator log
    assert oai.harvest_calls == calls  # refused before any harvest query


# ---------------------------------------------------------------------------
# R2.16 — the wizard verifies the index before publishing
# ---------------------------------------------------------------------------

from app.admin_ui import capability_check  # noqa: E402
from app.admin_ui.capability_check import check_capabilities  # noqa: E402
from tests._fakes import FakeAdapter, PermissiveCapsAdapter  # noqa: E402


def _caps_adapter(fields: dict[str, dict[str, Any]]) -> ElasticsearchAdapter:
    """A real adapter whose ``_field_caps`` answer is ``fields``.

    ``_alias`` answers one concrete index (DP-10 is tested elsewhere).
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/_alias"):
            return httpx.Response(200, json={"idx": {"aliases": {}}})
        assert request.url.path.endswith("/_field_caps")
        return httpx.Response(200, json={"fields": fields})

    return _id_only_adapter(handler)


def _kw(es_type: str = "keyword") -> dict[str, dict[str, Any]]:
    aggregatable = es_type not in {"text"}
    return {es_type: {"type": es_type, "searchable": True, "aggregatable": aggregatable}}


def _wizard_config(
    sorts: tuple[str, ...] = ("title",), facets: tuple[str, ...] = ("subjects",), **overrides: Any
) -> AppConfig:
    """Title and description searched; ``sorts`` and ``facets`` approved (lot L1)."""
    mapping = AppConfig().model_dump(mode="python")["mapping"]
    mapping["subjects"] = {"source": "subject", "mode": "direct"}
    if "date" in sorts:
        mapping["date"] = {"source": "date.start", "mode": "direct"}
    fields: dict[str, dict[str, bool]] = {
        "id": {"display": True},
        "type": {"display": True},
        "title": {"display": True, "search": True},
        "description": {"display": True, "search": True},
        "creators": {"display": True},
        "subjects": {"display": True},
    }
    for name in sorts:
        fields.setdefault(name, {"display": True})["sort"] = True
    for name in facets:
        fields[name]["facet"] = True
    payload: dict[str, Any] = {"mapping": mapping, "publication": {"fields": fields}}
    payload.update(overrides)
    return AppConfig.model_validate(payload)


def _problems(issues: list[Any]) -> set[tuple[str, str, bool]]:
    """Field issues; mapping and optional-parameter warnings have their own tests."""
    own_tests = {"mapping_absent", "optional_absent", "optional_unfit", "suggest_unfit"}
    return {(i.field, i.problem, i.blocking) for i in issues if i.problem not in own_tests}


_MAPPED = {"type": _kw(), "creator_csv": _kw("text")}


def test_r2_16_compatible_index_has_no_issue() -> None:
    adapter = _caps_adapter(
        {
            "id": _kw(),
            "title": _kw("text"),
            "title.keyword": _kw(),
            "description": _kw("text"),
            "subject": _kw(),
            **_MAPPED,
            # Optional public parameters (review, finding 13).
            **{name: _kw() for name in ("collection", "language", "institution")},
            **{name: _kw("boolean") for name in ("has_digital", "has_iiif")},
            **{name: _kw("date") for name in ("date.start", "date.end")},
        }
    )
    cfg = _wizard_config(query_fields={"fields": {"title": "title.keyword"}})
    assert check_capabilities(cfg, adapter) == []


def test_r2_16_mapping_source_missing_from_the_index_is_a_warning() -> None:
    adapter = _caps_adapter(
        {"id": _kw(), "title": _kw("text"), "description": _kw("text"), "subject": _kw()}
    )
    cfg = _wizard_config(sorts=())
    issues = [i for i in check_capabilities(cfg, adapter) if i.problem == "mapping_absent"]
    assert {(i.field, i.usage, i.blocking) for i in issues} == {
        ("type", "Public field 'type'", False),
        ("creator_csv", "Public field 'creators'", False),
    }


def test_r2_16_search_fields_derived_from_the_mapping_do_not_include_id() -> None:
    adapter = _caps_adapter({"title": _kw("text"), "description": _kw("text"), **_MAPPED})
    fields = AppConfig().publication.model_dump(mode="python")["fields"]
    fields["title"]["sort"] = fields["type"]["facet"] = False
    cfg = AppConfig.model_validate({"publication": {"fields": fields}})
    assert _problems(check_capabilities(cfg, adapter)) == {("id", "tiebreaker_absent", False)}


def test_r2_16_identifier_only_in_underscore_id_is_a_warning() -> None:
    adapter = _caps_adapter({"title": _kw("text"), "description": _kw("text"), "subject": _kw()})
    cfg = _wizard_config(sorts=())
    issues = check_capabilities(cfg, adapter)
    assert _problems(issues) == {("id", "tiebreaker_absent", False)}
    assert any("keyword copy of the identifier" in i.message for i in issues)


def test_r2_16_identifier_only_in_underscore_id_blocks_oai() -> None:
    adapter = _caps_adapter(
        {
            "title": _kw("text"),
            "description": _kw("text"),
            "subject": _kw(),
            "modified": _kw("date"),
        }
    )
    cfg = _wizard_config(
        sorts=(),
        oai={
            "enabled": True,
            "datestamp_field": "modified",
            "repository_identifier": "repo.example.org",
            "admin_email": "oai@example.org",
            "direct_completeness_acknowledged": True,
        },
    )
    assert _problems(check_capabilities(cfg, adapter)) == {("id", "absent", True)}


def test_r2_16_text_field_without_keyword_cannot_sort_or_facet() -> None:
    adapter = _caps_adapter(
        {"id": _kw(), "title": _kw("text"), "description": _kw("text"), "subject": _kw("text")}
    )
    issues = check_capabilities(_wizard_config(), adapter)
    assert _problems(issues) == {
        ("title", "not_sortable", True),
        ("subject", "not_sortable", True),
    }
    assert any("Sort 'title_asc'" in i.message for i in issues)
    assert any("Facet 'subject'" in i.message for i in issues)


def test_r2_16_absent_fields_are_reported_per_usage() -> None:
    adapter = _caps_adapter({"id": _kw(), "title": _kw("text")})
    cfg = _wizard_config(
        sorts=("date",),
        oai={
            "enabled": True,
            "datestamp_field": "modified",
            "repository_identifier": "repo.example.org",
            "admin_email": "oai@example.org",
            "direct_completeness_acknowledged": True,
        },
    )
    assert _problems(check_capabilities(cfg, adapter)) == {
        ("description", "absent", True),
        ("subject", "absent", True),
        ("date.start", "absent", True),
        ("modified", "absent", True),
    }


def test_r2_16_oai_datestamp_must_be_a_date() -> None:
    adapter = _caps_adapter(
        {
            "id": _kw(),
            "title": _kw(),
            "description": _kw("text"),
            "subject": _kw(),
            "modified": _kw(),
        }
    )
    cfg = _wizard_config(
        oai={
            "enabled": True,
            "datestamp_field": "modified",
            "repository_identifier": "repo.example.org",
            "admin_email": "oai@example.org",
            "direct_completeness_acknowledged": True,
        }
    )
    assert _problems(check_capabilities(cfg, adapter)) == {("modified", "not_date", True)}


def test_review_3_date_nanos_datestamp_is_refused_before_publication() -> None:
    fields = {"id": _kw(), "title": _kw(), "description": _kw("text"), "subject": _kw()}
    adapter = _caps_adapter({**fields, "modified": _kw("date_nanos")})
    cfg = _wizard_config(
        oai={
            "enabled": True,
            "datestamp_field": "modified",
            "repository_identifier": "repo.example.org",
            "admin_email": "oai@example.org",
            "direct_completeness_acknowledged": True,
        }
    )
    issues = [i for i in check_capabilities(cfg, adapter) if i.problem == "not_date"]
    assert len(issues) == 1 and "date_nanos" in issues[0].message


def _ready_to_publish(sorts: list[str]) -> None:
    container.store.save_setup_draft(
        "admin",
        {
            "backend": {"type": "elasticsearch", "url": "http://x", "auth": {"mode": "none"}},
            "source": {"index": "records"},
            "mapping": {
                "id": {"source": "id", "mode": "direct", "criticality": "required"},
                "type": {"source": "type", "mode": "direct", "criticality": "required"},
                "title": {"source": "title", "mode": "direct", "criticality": "optional"},
            },
            "security_profile": "prudent",
            "publication_status": "public",
            "visibility": {
                "strategy": "verified_public_surface",
                "evidence": "synthetic test index, public records only",
            },
            "field_matrix": {
                "id": {"display": True},
                "type": {"display": True, "facet": True},
                "title": {"display": True, "search": True, "sort": "title_asc" in sorts},
            },
        },
        "done",
    )


def test_r2_16_publish_is_blocked_with_one_message_per_field(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(capability_check, "build_adapter", lambda _cfg: FakeAdapter())
    before = container.config_manager.config
    _ready_to_publish(["relevance", "title_asc"])
    resp = client.post("/admin/ui/setup/publish", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 400
    assert "Sort &#39;title_asc&#39;: field &#39;title&#39; cannot be sorted" in resp.text
    assert container.config_manager.config is before
    assert container.store.load_setup_draft("admin") is not None


def test_r2_16_unreachable_backend_blocks_publication(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.errors import AppError

    class Down(FakeAdapter):
        def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
            raise AppError("backend_unavailable", "Backend is unavailable", status_code=503)

    monkeypatch.setattr(capability_check, "build_adapter", lambda _cfg: Down())
    before = container.config_manager.config
    _ready_to_publish(["relevance"])
    resp = client.post("/admin/ui/setup/publish", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 502
    assert "The engine could not be checked before publishing" in resp.text
    assert container.config_manager.config is before


def test_r2_16_non_blocking_warning_is_shown_after_publication(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    class IdOnly(PermissiveCapsAdapter):
        def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
            caps = super().field_caps(fields)
            caps.pop("id", None)
            return caps

    monkeypatch.setattr(capability_check, "build_adapter", lambda _cfg: IdOnly())
    _ready_to_publish(["relevance"])
    resp = client.post("/admin/ui/setup/publish", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 200, resp.text
    assert 'id="capability-warnings"' in resp.text
    assert "order of equal results is not guaranteed" in resp.text


# ---------------------------------------------------------------------------
# R2.20 — found by the heritage corpus: nested backend sources
# ---------------------------------------------------------------------------

from app.config.models import FieldMapping  # noqa: E402
from app.mappers.schema_mapper import MappingHealthService, SchemaMapper  # noqa: E402


def _nested_cfg() -> AppConfig:
    cfg = AppConfig()
    for part in ("display", "start", "end"):
        cfg.mapping[f"date.{part}"] = FieldMapping(source=f"date.{part}", mode="direct")
    cfg.mapping["subjects"] = FieldMapping(source="meta.subjects.labels", mode="direct")
    cfg.mapping["creators"] = FieldMapping(source="meta.creators", mode="split_list")
    return approve(cfg, "date", "subjects")


def test_r2_20_dotted_sources_read_nested_objects() -> None:
    doc = {
        "id": "1",
        "type": "book",
        "date": {"display": "vers 1880", "start": "1875-01-01", "end": "1885-12-31"},
        "meta": {"subjects": {"labels": ["Paris", "Gravure"]}, "creators": "A;B"},
    }
    record = SchemaMapper(_nested_cfg()).map_record(doc)
    assert (record.date.display, record.date.start, record.date.end) == (
        "vers 1880",
        "1875-01-01",
        "1885-12-31",
    )
    assert record.subjects == ["Paris", "Gravure"]
    assert record.creators == ["A", "B"]


def test_r2_20_literal_dotted_keys_still_win() -> None:
    doc = {"id": "1", "type": "book", "date.display": "flat", "date": {"display": "nested"}}
    assert SchemaMapper(_nested_cfg()).map_record(doc).date.display == "flat"


def test_r2_20_mapping_health_sees_nested_sources() -> None:
    cfg = _nested_cfg()
    doc = {"id": "1", "type": "t", "date": {"display": "1900"}, "meta": {}}
    health = MappingHealthService().classify(cfg.mapping, doc)
    assert health["date.display"] == "ok"
    assert health["date.start"] == "degraded"  # absent, optional
    assert health["subjects"] == "degraded"


def test_r2_20_public_search_counts_past_ten_thousand() -> None:
    adapter = _id_only_adapter(lambda _r: httpx.Response(200, json={}))
    assert adapter.translate_query(authorized(NormalizedQuery(q="x")))["track_total_hits"] is True


# ---------------------------------------------------------------------------
# Independent review (R2.21), finding 1 — wizard probes and server secrets
# ---------------------------------------------------------------------------

import base64  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402


class _CaptureAuth(BaseHTTPRequestHandler):
    seen: list[str | None] = []  # noqa: RUF012

    def log_message(self, *_: Any) -> None:
        return

    def do_GET(self) -> None:
        self.seen.append(self.headers.get("authorization"))
        body = b'{"version": {"number": "8.15.3"}}'
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def test_review_1_wizard_never_sends_server_secrets_to_a_typed_origin(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SILENE_BACKEND_PASSWORD", "live-backend-secret")
    _CaptureAuth.seen = []
    server = HTTPServer(("127.0.0.1", 0), _CaptureAuth)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    form = {
        "csrf_token": admin_ui_session,
        "action": "test",
        "backend_type": "elasticsearch",
        "backend_url": f"http://127.0.0.1:{server.server_port}",
        "auth_mode": "basic",
        "auth_username": "elastic",
    }
    try:
        client.post("/admin/ui/setup/start", data={"csrf_token": admin_ui_session})
        resp = client.post(
            "/admin/ui/setup/backend", data={**form, "auth_password_env": "SILENE_BACKEND_PASSWORD"}
        )
        assert "different host" in resp.text
        assert _CaptureAuth.seen == []
        # Credentials typed in the same draft may follow the new origin.
        client.post("/admin/ui/setup/backend", data={**form, "auth_password": "typed-now"})
        assert [base64.b64decode((h or " x").split()[1]) for h in _CaptureAuth.seen] == [
            b"elastic:typed-now"
        ]
    finally:
        server.shutdown()


# ---------------------------------------------------------------------------
# Review finding 4 — records are looked up under the id search publishes
# ---------------------------------------------------------------------------


def _lookup_adapter(
    search_hits: list[dict[str, Any]], doc: dict[str, Any] | None, **kwargs: Any
) -> tuple[ElasticsearchAdapter, list[str]]:
    """``search_hits`` answer the lookup on the id field, ``doc`` the ``ids`` one.

    Both lookups are scoped searches (lot L1); ``calls`` names each one.
    """
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST" and request.url.path == "/idx/_search"
        clause = json.loads(request.content)["query"]["bool"]["filter"][0]
        if "term" in clause:
            calls.append("term")
            return httpx.Response(200, json={"hits": {"hits": search_hits}})
        calls.append("ids")
        return httpx.Response(200, json={"hits": {"hits": [doc] if doc else []}})

    adapter = ElasticsearchAdapter(
        "http://es:9200",
        "idx",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        **kwargs,
    )
    return adapter, calls


def test_review_4_record_with_a_generated_underscore_id_is_found_by_its_id() -> None:
    hit = {"_id": "Xy12auto", "_source": {"id": "rec-1", "title": "Atlas"}}
    adapter, calls = _lookup_adapter([hit], None)
    assert adapter.get_record("rec-1", open_scope()) == {
        "id": "rec-1",
        "title": "Atlas",
        "_id": "Xy12auto",
    }
    assert calls == ["term"]


def test_review_4_underscore_id_never_answers_for_a_record_with_its_own_id() -> None:
    doc = {"_id": "Xy12auto", "_source": {"id": "rec-1"}}
    adapter, calls = _lookup_adapter([], doc)
    assert adapter.get_record("Xy12auto", open_scope()) is None
    assert calls == ["term", "ids"]


def test_review_4_record_whose_id_is_only_in_underscore_id_is_still_found() -> None:
    doc = {"_id": "ark:/1/a", "_source": {"title": "Atlas"}}
    adapter, _ = _lookup_adapter([], doc)
    assert adapter.get_record("ark:/1/a", open_scope()) == {"title": "Atlas", "_id": "ark:/1/a"}


def test_review_4_duplicate_ids_are_an_explicit_backend_error() -> None:
    from app.errors import AppError

    hits = [{"_id": n, "_source": {"id": "rec-1"}} for n in ("a", "b")]
    adapter, _ = _lookup_adapter(hits, None)
    with pytest.raises(AppError) as excinfo:
        adapter.get_record("rec-1", open_scope())
    assert excinfo.value.status_code == 502


def test_review_4_lookup_field_follows_the_id_mapping() -> None:
    def config(rule: dict[str, Any]) -> AppConfig:
        return AppConfig.model_validate(
            {"mapping": {"id": rule}, "publication": {"fields": {"id": {"display": True}}}}
        )

    assert config({"source": "ark", "mode": "direct"}).effective_id_field() == "ark"
    assert config({"source": "_id", "mode": "direct"}).effective_id_field() is None
    assert config({"mode": "template", "template": "x-${n}"}).effective_id_field() is None
    adapter, calls = _lookup_adapter([], {"_id": "a", "_source": {}}, id_field=None)
    adapter.get_record("a", open_scope())
    assert calls == ["ids"]


# ---------------------------------------------------------------------------
# Review finding 5 — an overloaded backend (429) is a quota answer (503)
# ---------------------------------------------------------------------------


def test_review_5_backend_429_is_retried_then_reported_as_quota_exceeded() -> None:
    from app.errors import AppError

    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, json={"error": "es_rejected_execution_exception"})

    adapter = ElasticsearchAdapter(
        "http://es:9200",
        "idx",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        max_retries=1,
        retry_backoff_seconds=0,
    )
    with pytest.raises(AppError) as excinfo:
        harvest_page(
            adapter,
            datestamp_field="modified",
            from_inclusive=None,
            until_exclusive="2030-01-01T00:00:00Z",
            search_after=[1, "a"],
            size=2,
            scope=open_scope(),
        )
    assert (excinfo.value.code, excinfo.value.status_code) == ("backend_quota_exceeded", 503)
    assert len(calls) == 2


def test_review_5_backend_429_on_resumption_keeps_the_token(
    client: TestClient, oai: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    oai.oai_docs = _docs(2 * PAGE)
    token = _first_token(client)
    response = httpx.Response(429, request=httpx.Request("POST", "http://es/_search"))

    def overloaded(*_: Any, **__: Any) -> Any:
        ElasticsearchAdapter._ensure_ok(response, "Backend harvest failed")

    monkeypatch.setattr(oai, "next", overloaded)
    down = client.get("/v1/oai", params={"verb": "ListIdentifiers", "resumptionToken": token})
    assert down.status_code == 503 and "badResumptionToken" not in down.text


# ---------------------------------------------------------------------------
# Review finding 6 — the index name cannot leave its URL path segment
# ---------------------------------------------------------------------------

_HOSTILE_INDICES = [
    "records/_doc/pwned?refresh=true&routing=",
    "../_all",
    "records#x",
    "records%2F_bulk",
    "Records",
    "re cords",
    "_internal",
    "-records",
    "",
    "a,",
]


@pytest.mark.parametrize("index", _HOSTILE_INDICES)
def test_review_6_config_refuses_an_index_that_could_leave_its_segment(index: str) -> None:
    from pydantic import ValidationError

    from app.errors import AppError

    with pytest.raises(ValidationError):
        AppConfig.model_validate({"backend": {"index": index}})
    with pytest.raises(AppError) as excinfo:
        ElasticsearchAdapter("http://es:9200", index)
    assert excinfo.value.status_code == 400


@pytest.mark.parametrize("index", ["records", "heritage-2024.v2", "museum_*", "books,maps", "a+b"])
def test_review_6_aliases_patterns_and_lists_stay_accepted(index: str) -> None:
    assert AppConfig.model_validate({"backend": {"index": index}}).backend.index == index


def test_review_6_wizard_refuses_a_hostile_index(client: TestClient, admin_ui_session: str) -> None:
    client.post("/admin/ui/setup/start", data={"csrf_token": admin_ui_session})
    client.post(
        "/admin/ui/setup/backend",
        data={
            "csrf_token": admin_ui_session,
            "backend_type": "elasticsearch",
            "backend_url": "http://es.example.org:9200",
            "auth_mode": "none",
            "action": "next",
        },
    )
    resp = client.post(
        "/admin/ui/setup/source",
        data={"csrf_token": admin_ui_session, "index": _HOSTILE_INDICES[0], "action": "next"},
    )
    assert resp.status_code == 400
    assert "lowercase index" in resp.text


# ---------------------------------------------------------------------------
# Review finding 14 — no credentials inside backend.url
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://elastic:s3cr3t@es.example.org:9200",
        "https://token@es.example.org",
        "ftp://es.example.org",
        "es.example.org:9200",
        "http://es.example.org:9200/?pretty",
        "http://es.example.org:99999",
    ],
)
def test_review_14_backend_url_must_be_plain_http_without_credentials(url: str) -> None:
    from pydantic import ValidationError

    from app.errors import AppError

    with pytest.raises(ValidationError):
        AppConfig.model_validate({"backend": {"url": url}})
    with pytest.raises(AppError):
        ElasticsearchAdapter(url, "records")


def test_review_14_reverse_proxy_path_prefix_stays_accepted() -> None:
    url = "https://gateway.example.org/search-backend"
    assert AppConfig.model_validate({"backend": {"url": url}}).backend.url == url


def test_review_14_wizard_never_stores_a_url_with_a_password(
    client: TestClient, admin_ui_session: str
) -> None:
    client.post("/admin/ui/setup/start", data={"csrf_token": admin_ui_session})
    resp = client.post(
        "/admin/ui/setup/backend",
        data={
            "csrf_token": admin_ui_session,
            "backend_type": "elasticsearch",
            "backend_url": "https://elastic:s3cr3t@es.example.org:9200",
            "auth_mode": "none",
            "action": "test",
        },
    )
    assert resp.status_code == 400 and "backend.auth" in resp.text
    stored = container.store.load_setup_draft("admin")
    assert "s3cr3t" not in json.dumps(stored)


# ---------------------------------------------------------------------------
# Review finding 10 — rotating the bootstrap admin key really retires it
# ---------------------------------------------------------------------------


def _bootstrap_store(tmp_path: Path) -> Any:
    from app.storage.sqlite_store import SQLiteStore

    store = SQLiteStore(tmp_path / "state.sqlite3", pepper=b"p" * 32)
    store.initialize()
    return store


def _is_admin(store: Any, key: str) -> bool:
    identity = store.validate_api_key(key)
    return identity is not None and identity.role == "admin"


def test_review_10_changed_bootstrap_key_replaces_the_old_one(tmp_path: Path) -> None:
    store = _bootstrap_store(tmp_path)
    store.ensure_admin_key("first-bootstrap-value")
    assert store.ensure_admin_key("second-bootstrap-value") is True  # operator rotated the env
    assert _is_admin(store, "second-bootstrap-value")
    assert store.validate_api_key("first-bootstrap-value") is None


def test_review_10_unchanged_bootstrap_key_keeps_an_api_rotation(tmp_path: Path) -> None:
    store = _bootstrap_store(tmp_path)
    store.ensure_admin_key("bootstrap-value")
    rotated = store.rotate_api_key("admin")
    assert store.ensure_admin_key("bootstrap-value") is False  # restart, same env
    assert _is_admin(store, rotated)
    assert store.validate_api_key("bootstrap-value") is None


def test_review_10_unchanged_bootstrap_key_keeps_a_revocation(tmp_path: Path) -> None:
    store = _bootstrap_store(tmp_path)
    store.ensure_admin_key("bootstrap-value")
    store.set_key_status_by_key_id("admin", "revoked")
    store.ensure_admin_key("bootstrap-value")
    assert store.validate_api_key("bootstrap-value") is None
    store.ensure_admin_key("new-bootstrap-value")  # a new value is a deliberate re-key
    assert _is_admin(store, "new-bootstrap-value")


def test_review_10_first_start_after_upgrade_records_without_replacing(tmp_path: Path) -> None:
    store = _bootstrap_store(tmp_path)
    store.ensure_admin_key("old-value")
    with store._connect() as conn:  # a database written before migration 13
        conn.execute("UPDATE api_keys SET bootstrap_digest = NULL")
    assert store.ensure_admin_key("other-value") is False
    assert _is_admin(store, "old-value")  # never resurrects nor overrides blindly
    assert store.ensure_admin_key("third-value") is True  # later changes apply


def test_review_10_production_error_does_not_recommend_the_yaml_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.runtime_paths import resolve_bootstrap_admin_key

    monkeypatch.delenv("SILENE_BOOTSTRAP_ADMIN_KEY", raising=False)
    monkeypatch.setenv("SILENE_ENV", "production")
    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    with pytest.raises(RuntimeError) as excinfo:
        resolve_bootstrap_admin_key("")
    message = str(excinfo.value)
    assert "SILENE_BOOTSTRAP_ADMIN_KEY" in message and "not a durable source" in message


# ---------------------------------------------------------------------------
# Review finding 11 — a rejected wizard draft never logs its password
# ---------------------------------------------------------------------------


def test_review_11_publish_validation_error_never_logs_the_password(
    client: TestClient, admin_ui_session: str
) -> None:
    from structlog.testing import capture_logs

    from app.admin_ui.setup_service import SetupDraft, SetupDraftService

    draft = SetupDraft()
    draft.backend = {
        "type": "elasticsearch",
        "url": "http://es.internal:9200",
        "auth": {"mode": "basic", "password": "Pa55-very-secret"},
    }
    draft.source = {"index": "records"}
    SetupDraftService(container.store).save("admin", draft, "done")
    with capture_logs() as logs:
        resp = client.post("/admin/ui/setup/publish", data={"csrf_token": admin_ui_session})
    assert resp.status_code == 400
    events = [e for e in logs if e["event"] == "setup_publish_build_config_failed"]
    assert events and events[0]["error_type"] == "ValidationError"
    assert "requires a username" in events[0]["error"]
    assert "Pa55-very-secret" not in repr(logs) + resp.text


def test_review_11_config_validation_never_echoes_submitted_values(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    payload = container.config_manager.config.model_dump(mode="json")
    payload["backend"]["auth"] = {"mode": "basic", "password": "Pa55-very-secret"}
    resp = client.post("/admin/v1/config/validate", headers=admin_headers, json=payload)
    assert resp.json()["valid"] is False
    assert "backend.auth: Value error" in resp.json()["error"]
    assert "Pa55-very-secret" not in resp.text


# ---------------------------------------------------------------------------
# Review finding 8 — GetRecord's datestamp is the one lists sort on
# ---------------------------------------------------------------------------


def test_review_8_record_datestamp_is_read_from_the_backend_sort_value() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"hits": {"hits": [{"sort": [1700000000000]}]}})

    adapter = _id_only_adapter(handler)
    assert adapter.record_datestamp({"_id": "a", "modified": 1700000000}, "modified") == (
        1700000000000
    )
    assert bodies[0]["query"]["bool"]["filter"][0] == {"ids": {"values": ["a"]}}
    assert bodies[0]["sort"] == [{"modified": {"order": "asc"}}]
    assert adapter.record_datestamp({"modified": 1}, "modified") is None  # no _id: never guessed
    assert len(bodies) == 1


# ---------------------------------------------------------------------------
# Review finding 13 — every public parameter's field is translated and checked
# ---------------------------------------------------------------------------


def test_review_13_flag_filters_go_through_query_fields() -> None:
    from app.schemas.query import NormalizedQuery

    adapter = ElasticsearchAdapter(
        "http://es:9200",
        "idx",
        query_fields=QueryFieldsConfig(fields={"has_iiif": "iiif.present"}),
    )
    body = adapter.translate_query(authorized(NormalizedQuery(has_iiif=True, has_digital=False)))
    filters = body["query"]["bool"]["filter"]
    assert {"term": {"iiif.present": True}} in filters
    assert {"term": {"has_digital": False}} in filters


def test_review_13_optional_parameters_get_warnings_not_blocks() -> None:
    adapter = _caps_adapter(
        {
            "id": _kw(),
            "title": _kw("text"),
            "description": _kw("text"),
            "subject": _kw(),
            "type": _kw(),
            "language": _kw("text"),
            "has_iiif": _kw("boolean"),
            "date.start": _kw("date"),
            "date.end": _kw("date"),
        }
    )
    # Approved filters whose field is missing or unfit only warn (lot L1:
    # only approved filters are checked; collections are scope, not filters).
    mapping = AppConfig().model_dump(mode="python")["mapping"]
    mapping |= {
        "languages": {"source": "language", "mode": "direct"},
        "holding_institution": {"source": "institution", "mode": "direct"},
        "availability.digital": {"source": "has_digital", "mode": "boolean_cast"},
        "availability.iiif": {"source": "has_iiif", "mode": "boolean_cast"},
        "date": {"source": "date.start", "mode": "direct"},
    }
    fields = AppConfig().publication.model_dump(mode="python")["fields"]
    fields["title"]["sort"] = False
    fields["creators"]["search"] = False
    for name in ("languages", "holding_institution", "availability", "date"):
        fields[name] = {"display": True, "filter": True}
    cfg = AppConfig.model_validate({"mapping": mapping, "publication": {"fields": fields}})
    optional = {
        (i.field, i.problem)
        for i in check_capabilities(cfg, adapter)
        if i.problem in {"optional_absent", "optional_unfit", "suggest_unfit"}
    }
    assert optional == {
        ("institution", "optional_absent"),
        ("has_digital", "optional_absent"),
        ("language", "optional_unfit"),
    }
    assert not any(i.blocking for i in check_capabilities(cfg, adapter))


# ---------------------------------------------------------------------------
# Review finding 16 — explicit format, single-valued parameters, _source
# ---------------------------------------------------------------------------


def test_review_16_explicit_format_json_wins_over_accept(client: TestClient) -> None:
    from app.public_api.jsonld import JSONLD_MEDIA_TYPE

    container.config_manager.config.publication.status = "public"
    headers = {"Accept": JSONLD_MEDIA_TYPE}
    explicit = client.get("/v1/search", params={"q": "x", "format": "json"}, headers=headers)
    assert explicit.headers["content-type"].startswith("application/json")
    negotiated = client.get("/v1/search", params={"q": "x"}, headers=headers)
    assert negotiated.headers["content-type"].startswith(JSONLD_MEDIA_TYPE)


@pytest.mark.parametrize("name", ["q", "page", "sort", "format", "date_from"])
def test_review_16_single_valued_parameters_cannot_repeat(client: TestClient, name: str) -> None:
    container.config_manager.config.publication.status = "public"
    values = {"q": "a", "page": "1", "sort": "relevance", "format": "json", "date_from": "1900"}
    params = [("q", "x"), (name, values[name]), (name, values[name])]
    response = client.get("/v1/search", params=params)
    assert response.status_code == 400
    assert response.json()["error"]["details"]["repeated"] == [name]


def test_review_16_facets_and_filters_still_take_several_values(client: TestClient) -> None:
    container.config_manager.config.publication.status = "public"
    params = [("q", "x"), ("type", "a"), ("type", "b"), ("facet", "type")]
    assert client.get("/v1/search", params=params).status_code == 200


@pytest.mark.parametrize(
    "answer",
    [([], {"_id": "a"}), ([{"_id": "a"}], None)],
    ids=["ids-search", "term-search"],
)
def test_review_16_disabled_source_is_an_explicit_502(
    answer: tuple[list[dict[str, Any]], dict[str, Any] | None],
) -> None:
    from app.errors import AppError

    adapter, _ = _lookup_adapter(*answer)
    with pytest.raises(AppError) as excinfo:
        adapter.get_record("a", open_scope())
    assert excinfo.value.status_code == 502


# ---------------------------------------------------------------------------
# Review follow-up — every 429 tells the client when to come back
# ---------------------------------------------------------------------------


def test_review_429_public_quota_has_retry_after(client: TestClient) -> None:
    from app.rate_limit.limiter import InMemoryRateLimiter

    container.config_manager.config.publication.status = "public"
    container.config_manager.config.rate_limit.public_window_seconds = 45
    container.rate_limiter = InMemoryRateLimiter(max_requests=1, window_seconds=45)
    assert client.get("/v1/search", params={"q": "x"}).status_code == 200
    limited = client.get("/v1/search", params={"q": "x"})
    assert limited.status_code == 429 and limited.headers["Retry-After"] == "45"


def test_review_429_public_lockout_has_retry_after(client: TestClient) -> None:
    from app.rate_limit.lockout import PublicAuthLockout

    container.public_lockout = PublicAuthLockout(threshold=1, window_seconds=90)
    container.public_lockout.record_failure("testclient")
    try:
        limited = client.get("/v1/search", params={"q": "x"})
        assert limited.status_code == 429 and limited.headers["Retry-After"] == "90"
    finally:
        container.public_lockout.reset("testclient")


def test_review_429_admin_login_has_retry_after(client: TestClient) -> None:
    from app.rate_limit.limiter import InMemoryRateLimiter

    container.login_rate_limiter = InMemoryRateLimiter(max_requests=1, window_seconds=300)
    client.post("/admin/login", data={"api_key": "bad"}, follow_redirects=False)
    limited = client.post("/admin/login", data={"api_key": "bad"}, follow_redirects=False)
    assert limited.status_code == 429
    expected = container.config_manager.config.rate_limit.admin_login_window_seconds
    assert limited.headers["Retry-After"] == str(expected)
