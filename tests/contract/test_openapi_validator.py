"""The public OpenAPI, checked by validators independent of Silene (L8-o, I-57, TST-24).

``openapi-spec-validator`` validates the document ``/v1/openapi.json``
serves, in direct mode (the suite's engine stand-in) and in mirror mode;
``openapi-schema-validator`` (installed with it) validates real answers
against the schema the document declares for their operation and their
status: a search (200 and a 400), a record (200 and 404), facets, a 503.
An answer the document does not declare, or that does not match its
schema, fails the test.

Both packages need Python 3.11 at the versions the lock holds (the
marker of decision I-55): skipped on 3.10 only, and missing on 3.11 or
later is a failure, not a skip (second review of L8, F6).

An answer must also come in a media type its operation declares for
that status (F6: ``/v1/oai`` answered ``text/xml`` and, on an outage of
the source, a ``text/plain`` 503, while the document said JSON).
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.connectors.contracts import ChangeBatch, Generation
from app.dependencies import container
from app.publication.models import SERVING_STATUSES
from app.store.writer import MirrorWriter
from app.sync.projection import canonical, fingerprint, projection_spec
from app.sync.task import index_spec

if sys.version_info >= (3, 11):
    # Installed with the dev extra from 3.11 on (I-55, I-57): missing is a
    # broken installation, which must fail, never skip (F6).
    import openapi_schema_validator as schema_validator
    import openapi_spec_validator as spec_validator
else:  # pragma: no cover - Python 3.10 only
    spec_validator = pytest.importorskip("openapi_spec_validator", reason="Python 3.11+ (I-57)")
    schema_validator = pytest.importorskip("openapi_schema_validator", reason="Python 3.11+ (I-57)")

# A record each mode serves.
DIRECT_RECORD = "1"
MIRROR_RECORD = "pub-1"


def _mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """Mirror mode with one record in the active generation."""
    from app.adapters.factory import build_adapter

    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    cfg = container.config
    cfg.backend.type = "mirror"
    container.adapter = build_adapter(cfg)
    store = container.mirror_store
    src = container.store.add_import_source(label="file", kind="csv_file")
    source = f"source-{src.id}"
    number = store.begin_generation(
        source,
        policy_revision=1,
        fingerprint=fingerprint(cfg),
        projection=canonical(projection_spec(cfg)),
    )
    generation = Generation(source, number)
    store.sync_serving(cfg.publication.status in SERVING_STATUSES)
    record = {"id": MIRROR_RECORD, "type": "book", "title": "Les Misérables"}
    docs = ({"source_record_id": "1", "record": record, "collections": ["main"]},)
    writer = MirrorWriter(store, index_spec(cfg))
    writer.apply(generation, ChangeBatch(upserts=docs))
    writer.activate(generation)
    yield MIRROR_RECORD
    store.close()


@pytest.fixture(params=["direct", "mirror"])
def served(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[str]:
    """The identifier of a record the mode serves."""
    if request.param == "direct":
        yield DIRECT_RECORD
        return
    yield from _mirror(tmp_path, monkeypatch)


def _document(client: TestClient) -> dict[str, Any]:
    response = client.get("/v1/openapi.json")
    assert response.status_code == 200
    document: dict[str, Any] = response.json()
    return document


def _conforms(document: dict[str, Any], path: str, response: Any) -> None:
    """``response`` matches what ``document`` declares for ``GET path`` and its status.

    The status, then the media type of its ``Content-Type`` among those
    declared for that status, then the body against that media type's
    schema; and every header the status declares is sent.
    """
    responses = document["paths"][path]["get"]["responses"]
    status = str(response.status_code)
    declared = responses.get(status) or responses.get(f"{status[0]}XX") or responses.get("default")
    assert declared is not None, (
        f"GET {path} answered {status}, which the document does not declare"
    )
    for header in declared.get("headers") or {}:
        assert header.lower() in response.headers, (path, status, header)
    content = declared.get("content") or {}
    media_type = response.headers.get("content-type", "").split(";")[0].strip()
    if not content:
        assert not response.content, (path, status, "a body the document does not declare")
        return
    assert media_type in content, (
        f"GET {path} answered {status} in {media_type!r}; the document declares {sorted(content)}"
    )
    schema = content[media_type]["schema"]
    body = response.json() if "json" in media_type else response.text
    # The operation's schema, its references resolved in the document.
    schema_validator.validate(
        body,
        {**schema, "components": document["components"]},
        cls=schema_validator.OAS31Validator,
    )


def test_the_document_is_valid_openapi(client: TestClient, served: str) -> None:
    document = _document(client)
    assert document["openapi"].startswith("3.1")
    spec_validator.validate(document)


def test_real_answers_conform_to_the_document(client: TestClient, served: str) -> None:
    document = _document(client)
    answers = {
        "search 200": ("/v1/search", client.get("/v1/search", params={"q": "*"})),
        "search 400": (
            "/v1/search",
            client.get("/v1/search", params={"q": "*", "sort": "no_such_sort"}),
        ),
        "record 200": ("/v1/records/{record_id}", client.get(f"/v1/records/{served}")),
        # ``missing``: the identifier the stand-in has not (tests/_fakes.py).
        "record 404": ("/v1/records/{record_id}", client.get("/v1/records/missing")),
        "facets 200": (
            "/v1/facets",
            client.get("/v1/facets", params={"q": "*", "facet": "type"}),
        ),
    }
    container.config.oai.enabled = True
    container.config.oai.datestamp_field = "modified"
    container.config.publication.anonymous_capabilities = ["search", "oai", "csv"]
    answers.update(
        {
            "search csv 200": ("/v1/search", client.get("/v1/search?q=*&format=csv")),
            "search jsonld 200": (
                "/v1/search",
                client.get("/v1/search?q=*", headers={"accept": "application/ld+json"}),
            ),
            "record jsonld 200": (
                "/v1/records/{record_id}",
                client.get(f"/v1/records/{served}", headers={"accept": "application/ld+json"}),
            ),
            "suggest 200": ("/v1/suggest", client.get("/v1/suggest", params={"q": "Le"})),
            "collections 200": ("/v1/collections", client.get("/v1/collections")),
            "schema 200": ("/v1/schema", client.get("/v1/schema")),
            "whoami 200": ("/v1/auth/whoami", client.get("/v1/auth/whoami")),
            "livez 200": ("/v1/livez", client.get("/v1/livez")),
            "readyz 200": ("/v1/readyz", client.get("/v1/readyz")),
            "manifest 404": ("/v1/manifest/{record_id}", client.get("/v1/manifest/missing")),
            "oai 200": ("/v1/oai", client.get("/v1/oai", params={"verb": "Identify"})),
            "oai error 200": ("/v1/oai", client.get("/v1/oai", params={"verb": "Nothing"})),
        }
    )
    for name, (path, response) in answers.items():
        expected = int(name.split()[-1])
        assert response.status_code == expected, (name, response.text[:300])
        _conforms(document, path, response)


def test_an_outage_of_the_source_under_oai_conforms(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, served: str
) -> None:
    from app import oai_provider
    from app.errors import AppError

    container.config.oai.enabled = True
    container.config.oai.datestamp_field = "modified"
    container.config.publication.anonymous_capabilities = ["search", "oai"]
    document = _document(client)

    def outage(**_kwargs: Any) -> str:
        raise AppError("backend_unavailable", "down", status_code=503)

    monkeypatch.setattr(oai_provider, "handle", outage)
    response = client.get("/v1/oai", params={"verb": "Identify"})
    assert response.status_code == 503
    assert response.headers["content-type"].startswith("text/plain")
    _conforms(document, "/v1/oai", response)


def test_a_503_conforms_to_the_document(
    client: TestClient, admin_headers: dict[str, str], served: str
) -> None:
    document = _document(client)
    assert client.post("/admin/v1/publication/suspend", headers=admin_headers).status_code == 200
    for path, response in (
        ("/v1/search", client.get("/v1/search", params={"q": "*"})),
        ("/v1/records/{record_id}", client.get(f"/v1/records/{served}")),
        ("/v1/readyz", client.get("/v1/readyz")),
        ("/v1/oai", client.get("/v1/oai", params={"verb": "Identify"})),
    ):
        assert response.status_code == 503, (path, response.text[:300])
        _conforms(document, path, response)
