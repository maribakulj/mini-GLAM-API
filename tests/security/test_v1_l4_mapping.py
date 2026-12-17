"""Lot L4-c: mapping proposal from a sample of real records (MAP-01, MAP-02, MAP-04).

* a sample is bounded and writes nothing to the store;
* the field profile tells absent, empty and ``null`` apart and flags value
  patterns (dates such as ``1850?`` or ``[18..]``, ARK, ISBN, ISSN, DOI,
  URIs, language codes);
* a mapping profile is verified against the sample; heuristics combine
  names and values, list alternatives when ambiguous, and prefill only
  what they are sure of;
* the preview maps real records and reports a failing one without a 500;
* applying a proposal changes ``mapping`` and never ``publication.fields``;
* a private Omeka value never reaches the proposal.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config.models import FieldMapping
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import JobExecutor, JobRepository
from app.mappers.schema_mapper import SchemaMapper
from app.mapping import sample as sampling
from app.mapping.preview import candidate_config, evaluate
from app.mapping.profile import profile_documents, value_patterns
from app.mapping.proposal import propose
from app.mapping.sample import Sample, sample_source
from app.sync.task import MirrorSyncTask

BASE = "https://omeka.example.org/s"
OAI_URL = "https://oai.example.org/oai"
CANARY = "SILENECANARY0123456789ab"


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def _literal(text: str, *, public: bool = True) -> dict[str, Any]:
    return {"type": "literal", "property_id": 1, "@value": text, "is_public": public}


def _item(oid: int, title: str = "", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "o:id": oid,
        "o:is_public": True,
        "o:title": title,
        "o:item_set": [],
        "o:media": [],
        "o:created": {"@value": "2026-01-01T00:00:00+00:00", "@type": "xsd:dateTime"},
        "o:modified": {"@value": "2026-01-02T00:00:00+00:00", "@type": "xsd:dateTime"},
    }
    if title:
        item["dcterms:title"] = [_literal(title)]
    item.update(extra)
    return item


class Omeka:
    """An Omeka S API answering ``page``/``per_page`` with its total, in id order.

    Like Omeka S 4.1 and 4.2, it filters on ``id[]``.
    """

    def __init__(
        self,
        items: list[dict[str, Any]],
        item_sets: list[dict[str, Any]] | None = None,
        classes: list[dict[str, Any]] | None = None,
    ) -> None:
        self.items = items
        self.item_sets = item_sets or []
        self.classes = classes or []
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.on_request: Callable[[httpx.Request], httpx.Response | None] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        path = request.url.path.removeprefix("/s/api/")
        self.requests.append((path, params))
        assert "key_identity" not in params and "authorization" not in request.headers
        if self.on_request is not None:
            answer = self.on_request(request)
            if answer is not None:
                return answer
        pool = {"items": self.items, "item_sets": self.item_sets, "resource_classes": self.classes}[
            path
        ]
        ids = request.url.params.get_list("id[]")
        if ids:
            pool = [r for r in pool if str(r["o:id"]) in ids]
        ordered = sorted(pool, key=lambda r: r["o:id"])
        per_page = int(params.get("per_page", "25"))
        start = (int(params.get("page", "1")) - 1) * per_page
        return httpx.Response(
            200,
            json=ordered[start : start + per_page],
            headers={"Omeka-S-Version": "4.2.1", "Omeka-S-Total-Results": str(len(pool))},
        )

    def client(self, *_params: Any) -> httpx.Client:
        # Decision I-60 (lot L8-p): the sample's client factory takes the
        # source's parameters (its declared perimeter); a fake ignores them.
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _dc(rid: str, **elements: str | list[str]) -> str:
    body = f"<dc:identifier>{rid}</dc:identifier>"
    for name, value in elements.items():
        for text in value if isinstance(value, list) else [value]:
            body += f"<dc:{name}>{text}</dc:{name}>"
    return (
        f"<record><header><identifier>{rid}</identifier>"
        "<datestamp>2026-01-01</datestamp></header><metadata>"
        '<oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" '
        f'xmlns:dc="http://purl.org/dc/elements/1.1/">{body}</oai_dc:dc></metadata></record>'
    )


def _list_records(records: list[str], token: str | None = None) -> bytes:
    token_xml = f"<resumptionToken>{token}</resumptionToken>" if token is not None else ""
    return (
        '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">'
        "<responseDate>2026-03-01T10:00:00Z</responseDate>"
        f"<ListRecords>{''.join(records)}{token_xml}</ListRecords></OAI-PMH>"
    ).encode()


class Repository:
    """Answers ``ListRecords`` from ``pages`` (by resumption token)."""

    def __init__(self, pages: dict[str | None, bytes]) -> None:
        self.pages = pages
        self.requests: list[dict[str, str]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.requests.append(params)
        return httpx.Response(200, content=self.pages[params.get("resumptionToken")])

    def client(self, *_params: Any) -> httpx.Client:
        # Decision I-60 (lot L8-p): the sample's client factory takes the
        # source's parameters (its declared perimeter); a fake ignores them.
        return httpx.Client(transport=httpx.MockTransport(self.handler))


DC_RECORDS = [
    _dc("oai:1", title="Vue du port", date="1850", language="fre", creator="Nadar"),
    _dc("oai:2", title="Carte marine", date="1850?", language="eng", creator="Anonyme"),
    _dc("oai:3", title="Affiche", date="ca. 1700", language="fre", creator="Mucha"),
    _dc("oai:4", title="Plan de ville", date="[18..]", language="lat", creator="Turgot"),
]


# ---------------------------------------------------------------------------
# Sampling
# ---------------------------------------------------------------------------


def test_an_omeka_sample_stops_at_its_limit() -> None:
    source = Omeka([_item(i, f"Item {i}") for i in range(1, 61)])
    found = sample_source(
        "omeka_s", {"url": BASE}, 5, client_factory=source.client, sleep=lambda _s: None
    )
    assert [rid for rid, _doc in found.records] == ["1", "2", "3", "4", "5"]
    assert [p for p, _q in source.requests if p == "items"] == ["items"]


def test_an_omeka_sample_reads_only_the_item_sets_its_items_refer_to() -> None:
    source = Omeka(
        [
            _item(1, "Vue", **{"o:item_set": [{"o:id": 7}], "o:resource_class": {"o:id": 23}}),
            _item(2, "Carte", **{"o:item_set": [{"o:id": 7}, {"o:id": 8}]}),
        ],
        item_sets=[_item(i, f"Fonds {i}") for i in range(1, 60)],
        classes=[{"o:id": 23, "o:term": "dctype:Image"}, {"o:id": 24, "o:term": "dctype:Text"}],
    )
    found = sample_source(
        "omeka_s", {"url": BASE}, 5, client_factory=source.client, sleep=lambda _s: None
    )
    docs = dict(found.records)
    assert docs["1"]["collection"] == "Fonds 7" and docs["1"]["resource_class"] == "dctype:Image"
    assert docs["2"]["item_sets"] == ["7", "8"]
    asked = [(path, q) for path, q in source.requests if path != "items"]
    # By id, in one request each: never the whole list of item sets.
    assert [path for path, _q in asked] == ["item_sets", "resource_classes"]
    assert all("id[]" in q for _path, q in asked)


def test_one_deadline_bounds_the_whole_omeka_sample(monkeypatch: pytest.MonkeyPatch) -> None:
    """Items, then item sets, then classes: one time budget for all of them."""
    monkeypatch.setattr(sampling, "MAX_SECONDS", 120.0)
    now = [0.0]
    source = Omeka(
        [_item(1, "Vue", **{"o:item_set": [{"o:id": 7}], "o:resource_class": {"o:id": 23}})],
        item_sets=[_item(7, "Fonds")],
        classes=[{"o:id": 23, "o:term": "dctype:Image"}],
    )

    def slow(_request: httpx.Request) -> None:
        now[0] += 70.0

    source.on_request = slow
    with pytest.raises(AppError) as exc:
        sample_source(
            "omeka_s",
            {"url": BASE},
            5,
            client_factory=source.client,
            sleep=lambda _s: None,
            clock=lambda: now[0],
        )
    assert exc.value.code == "backend_unavailable"
    assert [path for path, _q in source.requests] == ["items", "item_sets"]


@pytest.mark.parametrize("kind", ["omeka_s", "oaipmh"])
def test_a_retry_after_past_the_sample_deadline_is_not_waited(
    kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sampling, "MAX_SECONDS", 120.0)
    now = [0.0]
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        now[0] += seconds

    def busy(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, headers={"Retry-After": "100"})

    with pytest.raises(AppError) as exc:
        sample_source(
            kind,
            {"url": BASE if kind == "omeka_s" else OAI_URL, "parser": "dc"},
            5,
            client_factory=lambda: httpx.Client(transport=httpx.MockTransport(busy)),
            sleep=sleep,
            clock=lambda: now[0],
        )
    assert (exc.value.code, exc.value.status_code) == ("backend_unavailable", 503)
    # The first wait fits in the budget; the second would end past it.
    assert waits == [100.0]


def test_an_oai_sample_stops_at_its_limit() -> None:
    repo = Repository(
        {
            None: _list_records(DC_RECORDS[:2], token="t1"),
            "t1": _list_records(DC_RECORDS[2:], token=""),
        }
    )
    found = sample_source("oaipmh", {"url": OAI_URL, "parser": "dc"}, 2, client_factory=repo.client)
    assert [rid for rid, _doc in found.records] == ["oai:1", "oai:2"]
    assert len(repo.requests) == 1


def test_a_file_source_cannot_be_sampled() -> None:
    with pytest.raises(AppError) as exc:
        sample_source("csv_file", {}, 10)
    assert (exc.value.code, exc.value.status_code) == ("sample_unavailable", 409)


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


def test_the_profile_tells_absent_empty_and_null_apart() -> None:
    profiles = profile_documents(
        [
            {"a": None, "tags": ["x", "y"], "nested": {"b": 1}},
            {"a": "", "tags": []},
            {"a": "x" * 200, "tags": ["x"]},
            {},
        ]
    )
    a = profiles["a"].as_dict()
    assert (a["present"], a["empty"], a["null"], a["absent"]) == (1, 1, 1, 1)
    assert a["presence"] == 0.25
    assert a["examples"] == ["x" * 79 + "…"]
    assert profiles["tags"].as_dict()["cardinality"] == "multi"
    assert profiles["tags"].as_dict()["distinct"] == 2
    assert profiles["nested.b"].as_dict()["types"] == ["integer"]


@pytest.mark.parametrize(
    ("value", "pattern"),
    [
        ("1850", "date"),
        ("1850?", "date"),
        ("ca. 1700", "date"),
        ("[18..]", "date"),
        ("2026-01-02T00:00:00+00:00", "datetime"),
        ("https://example.org/notice/1", "uri"),
        ("ark:/12148/bpt6k1234", "ark"),
        ("978-2-07-036822-8", "isbn"),
        ("0395-2037", "issn"),
        ("10.1000/xyz123", "doi"),
        ("fre", "language"),
        ("fr-FR", "language"),
    ],
)
def test_value_patterns(value: str, pattern: str) -> None:
    assert pattern in value_patterns(value)


def test_plain_text_follows_no_pattern() -> None:
    assert value_patterns("Vue du port de Marseille") == set()


# ---------------------------------------------------------------------------
# Proposal
# ---------------------------------------------------------------------------


def _by_field(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["public_field"]: item for item in items}


def test_heuristics_find_dates_and_languages_by_their_values() -> None:
    repo = Repository({None: _list_records(DC_RECORDS)})
    found = sample_source("oaipmh", {"url": OAI_URL, "parser": "dc"}, client_factory=repo.client)
    docs = [doc for _rid, doc in found.records]
    items = _by_field(propose(profile_documents(docs), len(docs)))
    for field, source, evidence in (
        ("date.display", "date", "look like dates"),
        ("languages", "language", "look like language codes"),
        ("title", "title", "varied text"),
        ("creators", "creators", "short text"),
    ):
        assert items[field]["category"] == "strong_heuristic", items[field]
        assert items[field]["source"] == source
        assert any(evidence in reason for reason in items[field]["reasons"])
    assert items["identifiers.isbn"]["category"] == "absent"
    assert items["identifiers.isbn"]["source"] is None


def test_an_ambiguous_field_lists_its_alternatives_and_prefills_nothing() -> None:
    docs = [
        {"id": str(i), "titre": f"Titre {i}", "title": f"Title {i}", "x9": f"978-2-07-03682{i}-X"}
        for i in range(4)
    ]
    items = _by_field(propose(profile_documents(docs), len(docs)))
    title = items["title"]
    assert title["category"] == "ambiguous"
    assert title["source"] is None and title["rule"] is None
    assert {a["source"] for a in title["alternatives"]} == {"titre", "title"}
    # Values alone (an ISBN under a meaningless name): one kind of evidence.
    isbn = items["identifiers.isbn"]
    assert isbn["category"] == "ambiguous"
    assert [a["source"] for a in isbn["alternatives"]] == ["x9"]
    assert isbn["reasons"] == ["only one kind of evidence: confirm it"]


def test_a_semicolon_list_is_proposed_as_a_split_list() -> None:
    docs = [{"id": str(i), "auteur": f"Hugo, Victor; Nadar {i}"} for i in range(3)]
    creators = _by_field(propose(profile_documents(docs), len(docs)))["creators"]
    assert creators["category"] == "strong_heuristic"
    assert creators["rule"] == {
        "source": "auteur",
        "mode": "split_list",
        "criticality": "optional",
    }


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def test_the_preview_reports_failing_records_and_collisions() -> None:
    mapping = {
        "id": FieldMapping(source="id", criticality="required"),
        "title": FieldMapping(source="title"),
    }
    sample = Sample(
        "oaipmh",
        [
            ("a", {"id": "1", "title": "Un", "type": "x"}),
            ("b", {"id": "1", "title": 2, "type": "x"}),
            ("c", {"title": "Sans identifiant"}),
        ],
    )
    config = candidate_config(container.config, mapping, display_all=True)
    docs = [doc for _rid, doc in sample.records]
    report, pairs = evaluate(sample, config, profile_documents(docs))
    assert (report["mapped"], report["invalid"], report["empty_ids"]) == (2, 1, 1)
    assert report["errors"][0]["source_record_id"] == "c"
    assert report["id_collisions"] == [{"id": "1", "count": 2}]
    assert report["mixed_types"] == [
        {"public_field": "title", "source": "title", "types": ["integer", "string"]}
    ]
    assert pairs[0]["after"]["title"] == "Un"
    assert pairs[2]["status"] == "invalid" and pairs[2]["after"] is None
    # The live configuration approved nothing new.
    assert "title" in container.config.mapping


# ---------------------------------------------------------------------------
# Admin API
# ---------------------------------------------------------------------------


@pytest.fixture
def mirror_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    container.config.backend.type = "mirror"
    yield
    if container._mirror is not None:
        container._mirror.close()


@pytest.fixture
def omeka(monkeypatch: pytest.MonkeyPatch) -> Omeka:
    source = Omeka(
        [
            _item(
                1,
                "Vue du port",
                **{
                    "dcterms:creator": [_literal("Nadar"), _literal(CANARY, public=False)],
                    "dcterms:date": [_literal("1850?")],
                },
            ),
            _item(2, "Carte marine", **{"dcterms:creator": [_literal("Anonyme")]}),
            _item(3, "Brouillon", **{"o:is_public": False, "dcterms:subject": [_literal(CANARY)]}),
        ]
    )
    monkeypatch.setattr(sampling, "default_client", source.client)
    return source


def _source(client: TestClient, headers: dict[str, str], **payload: Any) -> int:
    body = {"label": "Source", "kind": "omeka_s", "url": BASE, **payload}
    created = client.post("/admin/v1/imports", headers=headers, json=body)
    assert created.status_code == 201, created.text
    return int(created.json()["id"])


def test_the_omeka_profile_is_verified_against_the_sample(
    client: TestClient, admin_headers: dict[str, str], mirror_mode: None, omeka: Omeka
) -> None:
    sid = _source(client, admin_headers)
    response = client.post(f"/admin/v1/imports/{sid}/proposal?limit=50", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["source_id"], body["kind"], body["profile"]) == (
        sid,
        "omeka_s",
        "omeka-s-dcterms-v1",
    )
    assert body["sampled"] == 2  # the private item is not read
    items = _by_field(body["proposal"])
    for field in ("id", "title", "creators", "date.display"):
        assert items[field]["category"] == "profile_verified", items[field]
    assert items["creators"]["rule"]["source"] == "creators"
    for field in ("contributors", "description", "subjects"):
        assert items[field]["category"] == "absent"
    assert items["title"]["displayed"] is True
    assert items["date.display"]["displayed"] is False
    assert {"path", "presence", "cardinality", "patterns"} <= set(body["fields"][0])
    # The preview shows the proposed fields, the live publication is unchanged.
    first = body["preview"][0]
    assert first["before"]["title"] == "Vue du port"
    assert first["after"]["date"]["display"] == "1850?"
    assert not container.config.publication.displays("date.display")
    assert body["validation"]["mapped"] == 2


def test_a_private_value_never_reaches_the_proposal(
    client: TestClient, admin_headers: dict[str, str], mirror_mode: None, omeka: Omeka
) -> None:
    sid = _source(client, admin_headers)
    response = client.post(f"/admin/v1/imports/{sid}/proposal", headers=admin_headers)
    assert response.status_code == 200
    assert CANARY not in response.text


def test_a_proposal_writes_nothing_to_the_store(
    client: TestClient, admin_headers: dict[str, str], mirror_mode: None, omeka: Omeka
) -> None:
    sid = _source(client, admin_headers)
    executor = JobExecutor(JobRepository(container.store), start_thread=False)
    executor.register(
        "mirror_sync",
        lambda job: MirrorSyncTask(
            job,
            store=container.mirror_store,
            config=lambda: container.config_manager.config,
            client_factory=omeka.client,
            sleep=lambda _s: None,
        ),
    )
    container._jobs = executor
    assert client.post(f"/admin/v1/imports/{sid}/run", headers=admin_headers).status_code == 202
    assert executor.run_next()

    def counts() -> tuple[int, ...]:
        db = container.mirror_store.reader()
        return tuple(
            int(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
            for table in ("documents", "generations", "tombstones")
        )

    jobs_before = len(executor.repository.for_source(f"source-{sid}", 50))
    before = counts()
    assert before[0] == 2
    response = client.post(f"/admin/v1/imports/{sid}/proposal?limit=1", headers=admin_headers)
    assert response.status_code == 200
    assert response.json()["sampled"] == 1
    assert counts() == before
    assert len(executor.repository.for_source(f"source-{sid}", 50)) == jobs_before


def test_a_failing_record_is_reported_not_a_500(
    client: TestClient,
    admin_headers: dict[str, str],
    mirror_mode: None,
    omeka: Omeka,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = SchemaMapper.map_record

    def flaky(self: SchemaMapper, doc: dict[str, Any]) -> Any:
        if doc.get("id") == "2":
            raise RuntimeError("boom")
        return real(self, doc)

    monkeypatch.setattr(SchemaMapper, "map_record", flaky)
    sid = _source(client, admin_headers)
    response = client.post(f"/admin/v1/imports/{sid}/proposal", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["validation"]["invalid"] == 1
    assert body["validation"]["errors"] == [
        {"source_record_id": "2", "code": "mapping_failed", "message": "RuntimeError"}
    ]
    assert [p["status"] for p in body["preview"]] == ["ok", "invalid"]


def test_applying_changes_the_mapping_never_the_publication(
    client: TestClient, admin_headers: dict[str, str], mirror_mode: None, omeka: Omeka
) -> None:
    container.config.publication.status = "unpublished"
    fields_before = container.config.publication.model_dump()["fields"]
    sid = _source(client, admin_headers)
    chosen = {
        "id": {"source": "id", "mode": "direct", "criticality": "required"},
        "type": {"source": "type", "mode": "direct", "criticality": "required"},
        "title": {"source": "title"},
        "description": {"source": "description"},
        "creators": {"source": "creators"},
        "date.display": {"source": "date"},
    }
    response = client.post(
        f"/admin/v1/imports/{sid}/proposal/apply", headers=admin_headers, json={"fields": chosen}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["applied"] == sorted(chosen)
    assert body["not_displayed"] == ["date.display"]
    assert any("description" in w for w in body["warnings"])
    live = container.config_manager.config
    assert live.mapping["date.display"].source == "date"
    assert live.mapping["creators"].mode == "direct"
    assert live.publication.model_dump()["fields"] == fields_before
    assert not live.publication.displays("date.display")


@pytest.mark.parametrize(
    ("fields", "problem"),
    [
        ({"id": {"source": "nowhere"}}, "id: nowhere holds no value"),
        ({"not_a_field": {"source": "title"}}, "not a field of the public record"),
        ({"title": {"source": "title", "mode": "telepathy"}}, "title:"),
        # ``creators`` is approved for display: it must stay mapped.
        ({"id": {"source": "id"}, "title": {"source": "title"}}, "absent from mapping"),
    ],
)
def test_an_invalid_mapping_is_refused(
    client: TestClient,
    admin_headers: dict[str, str],
    mirror_mode: None,
    omeka: Omeka,
    fields: dict[str, Any],
    problem: str,
) -> None:
    container.config.publication.status = "unpublished"
    mapping_before = dict(container.config.mapping)
    sid = _source(client, admin_headers)
    response = client.post(
        f"/admin/v1/imports/{sid}/proposal/apply", headers=admin_headers, json={"fields": fields}
    )
    assert response.status_code == 422, response.text
    error = response.json()["error"]
    assert error["code"] == "mapping_invalid"
    assert any(problem in p for p in error["details"]["problems"]), error
    assert container.config_manager.config.mapping == mapping_before


def test_a_file_source_answers_sample_unavailable(
    client: TestClient, admin_headers: dict[str, str], mirror_mode: None
) -> None:
    sid = _source(client, admin_headers, kind="csv_file", url=None)
    for path in ("proposal", "proposal/apply"):
        response = client.post(
            f"/admin/v1/imports/{sid}/{path}",
            headers=admin_headers,
            json={"fields": {"title": {"source": "title"}}},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "sample_unavailable"


def test_the_proposal_needs_mirror_mode_a_known_source_and_the_admin_key(
    client: TestClient, admin_headers: dict[str, str], omeka: Omeka
) -> None:
    sid = _source(client, admin_headers)
    outside = client.post(f"/admin/v1/imports/{sid}/proposal", headers=admin_headers)
    assert outside.status_code == 409
    assert outside.json()["error"]["code"] == "imports_unavailable"
    container.config.backend.type = "mirror"
    assert client.post("/admin/v1/imports/999/proposal", headers=admin_headers).status_code == 404
    assert client.post(f"/admin/v1/imports/{sid}/proposal").status_code == 401
    too_many = client.post(f"/admin/v1/imports/{sid}/proposal?limit=501", headers=admin_headers)
    assert too_many.status_code in {400, 422}
    assert omeka.requests == []


def test_a_network_failure_is_an_explicit_error(
    client: TestClient,
    admin_headers: dict[str, str],
    mirror_mode: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(
        # Decision I-60 (lot L8-p): the factory takes the source's parameters.
        sampling,
        "default_client",
        lambda *_params: httpx.Client(transport=httpx.MockTransport(down)),
    )
    sid = _source(client, admin_headers)
    response = client.post(f"/admin/v1/imports/{sid}/proposal", headers=admin_headers)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "backend_unavailable"
    assert "SILENECANARY" not in json.dumps(response.json())


def test_a_record_outside_the_published_scope_lends_nothing_to_the_proposal(
    client: TestClient,
    admin_headers: dict[str, str],
    mirror_mode: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.publication.models import VisibilityConfig

    container.config.publication.scope.visibility = VisibilityConfig(
        strategy="field_predicate", field="rights", values=["public"]
    )
    repo = Repository(
        {
            None: _list_records(
                [
                    _dc("oai:1", title="Vue du port", rights="public"),
                    _dc("oai:2", title=CANARY, rights="private", subject=CANARY),
                ]
            )
        }
    )
    monkeypatch.setattr(sampling, "default_client", repo.client)
    sid = _source(client, admin_headers, kind="oaipmh", url=OAI_URL)
    response = client.post(f"/admin/v1/imports/{sid}/proposal", headers=admin_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert CANARY not in response.text
    assert body["profile"] == "oai-dc-v1"  # shipped by lot L5-c
    assert [p["status"] for p in body["preview"]] == ["ok", "excluded"]
    assert body["preview"][1]["before"] is None
    assert body["validation"]["excluded"] == 1
    assert _by_field(body["proposal"])["subjects"]["category"] == "absent"
