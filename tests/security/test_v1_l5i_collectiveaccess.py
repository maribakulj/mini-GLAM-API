"""Lots L5-h and L5-i: the CollectiveAccess profile over GraphQL, offline.

CollectiveAccess itself is qualified by ``tests/qualification/collectiveaccess``
against the live instance of ``qualification.yml``; here, on the answers
recorded from it (``tests/fixtures/collectiveaccess-2.0.12``), decision
I-45:

* the GraphQL documents are constants, none a mutation, and the session
  sends no other;
* credentials only over HTTPS or to this machine (CON-05), kept in
  Silene's secrets (0600), bound to the source and its origin, gone with
  the source;
* ``checkAccess`` on every request, ``access`` read again on every object,
  relation, collection and representation, an absent code being private:
  a relation outside the public codes is removed whole, an object outside
  them fails the run and nothing is activated;
* another code than ``1`` is a widening the operator acknowledges (I-32);
* a full run asks again by id for each published object it did not read;
* level C (no read-only role, no version, lot L5-h), the generic OAI-PMH
  fallback at B; CollectiveAccess's provider is neither AtoM nor Koha;
* the API, the harness's descriptor and the workflow's job.
"""

from __future__ import annotations

import copy
import json
import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config.models import AppConfig
from app.connectors import detection
from app.connectors.detection import Response, detect_atom_oai, detect_koha_oai, detect_oai
from app.connectors.errors import ConnectorError
from app.connectors.registry import load_mapping_profile, load_registry
from app.errors import AppError
from app.importers import format_access_codes, normalize_metadata_prefix, parse_access_codes
from app.importers.source_credentials import (
    SourceCredential,
    credential_path,
    delete_credential,
    load_credential,
    save_credential,
)
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mapping.sample import sample_source
from app.mapping.service import mapping_profile
from app.storage.sqlite_store import SQLiteStore
from app.store.mirror import MirrorStore
from app.sync import collectiveaccess as ca
from app.sync.harvest import NO_SET, SETS_FIELD
from app.sync.task import MirrorSyncTask
from tests._publication import published

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "collectiveaccess-2.0.12"
MANIFEST: dict[str, Any] = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
BASE = "https://ca.example.org/providence"
PUBLIC = frozenset({1})
CANARY = re.compile(r"SILENECANARY[0-9a-f]{12}")
CASES = ("public", "private-relation", "restricted-representation", "private-collection")


def _answer(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def _row(case: str, checked: str = "checked") -> dict[str, Any]:
    [row] = _answer(f"graphql-find-{case}-{checked}.json")["data"]["find"]["result"]
    return copy.deepcopy(row)


def _bundle(row: dict[str, Any], code: str) -> dict[str, Any]:
    return next(b for b in row["bundles"] if b["code"] == code)


def _drop(row: dict[str, Any], code: str) -> dict[str, Any]:
    row["bundles"] = [b for b in row["bundles"] if b["code"] != code]
    return row


# ---------------------------------------------------------------------------
# The documents: constants, none a mutation (I-45)
# ---------------------------------------------------------------------------


def test_no_document_is_a_mutation() -> None:
    assert ca.DOCUMENTS == (ca.LOGIN, ca.STATUS, ca.OBJECTS, ca.OBJECTS_BY_ID)
    for document in ca.DOCUMENTS:
        assert document.startswith("query "), document
        assert "mutation" not in document.lower(), document
    # Nothing in the module or the harness-free code writes: no Edit, no
    # import, no configuration service is ever named.
    source = (ROOT / "app" / "sync" / "collectiveaccess.py").read_text(encoding="utf-8")
    code = source.split('"""', 2)[2]  # past the module's docstring
    for service in ('"Edit"', '"MetadataImport"', '"Config"'):
        assert service not in code, service
    lines = [line.split("#", 1)[0] for line in code.splitlines()]
    assert not [line for line in lines if "mutation" in line.lower()]


def test_the_session_sends_no_other_document() -> None:
    session = ca.Session(
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
        BASE,
        SourceCredential(token="t"),
    )
    with pytest.raises(ValueError):
        session.query("Edit", "mutation { add { id } }", {})
    with pytest.raises(ValueError):
        session.query("Search", ca.OBJECTS + " ", {})


def test_the_bundles_read_every_access_code() -> None:
    accesses = [b for b in ca.BUNDLES if ".access" in b]
    assert {b.split(".access")[0] for b in accesses} == {
        "ca_objects",
        "ca_objects.related",
        "ca_collections",
        "ca_object_representations",
    }
    assert all(b.endswith("delimiter=|") and "convertCodesToIdno=0" in b for b in accesses)


# ---------------------------------------------------------------------------
# Credentials: HTTPS or loopback, kept in Silene's secrets (CON-05)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url", ["http://ca.example.org/providence", "http://10.0.0.5", "http://ca.internal:8080"]
)
def test_credentials_never_cross_plain_http(url: str) -> None:
    with pytest.raises(ConnectorError):
        ca.Session(httpx.Client(), url, SourceCredential(username="u", password="p"))
    with pytest.raises(ConnectorError):
        save_credential(901, "2026-01-01T00:00:00Z", url, SourceCredential(token="t"))
    assert not credential_path(901).exists()


@pytest.mark.parametrize("url", [BASE, "http://127.0.0.1:63101", "http://localhost/ca"])
def test_https_or_this_machine(url: str) -> None:
    ca.Session(httpx.Client(), url, SourceCredential(username="u", password="p"))


def test_the_address_is_the_installation_without_secret() -> None:
    assert ca.installation_url(f"{BASE}/service.php/Search") == BASE
    assert ca.installation_url(f"{BASE}/") == BASE
    for bad in ("ftp://ca.example.org", "https://u:p@ca.example.org", f"{BASE}?a=1", f"{BASE}#x"):
        with pytest.raises(AppError):
            ca.installation_url(bad)


def test_a_credential_is_kept_0600_bound_to_its_source_and_origin() -> None:
    created = "2026-01-01T00:00:00Z"
    cred = SourceCredential(username="silene-reader", password="s3cret-pass")
    assert "s3cret" not in repr(cred) and "s3cret" not in str(cred)
    save_credential(902, created, BASE, cred)
    path = credential_path(902)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 or os.name == "nt"
    assert load_credential(902, created, f"{BASE}/other") == cred  # same origin
    for source_id, at, url in (
        (902, "2026-01-02T00:00:00Z", BASE),  # another source with a reused id
        (902, created, "https://elsewhere.example.org/providence"),  # another origin
        (902, created, "https://ca.example.org:8443/providence"),  # another port
        (903, created, BASE),  # another source
    ):
        with pytest.raises(AppError) as err:
            load_credential(source_id, at, url)
        assert err.value.code == "source_credentials_missing"
    delete_credential(902)
    assert not path.exists()
    delete_credential(902)  # idempotent


def test_a_credential_is_an_account_or_a_token() -> None:
    for kwargs in (
        {},
        {"username": "u"},
        {"password": "p"},
        {"username": "u", "password": "p", "token": "t"},
        {"username": " ", "password": "p"},
        {"token": "x" * 4097},
    ):
        with pytest.raises(ValueError):
            SourceCredential(**kwargs)


# ---------------------------------------------------------------------------
# Every row read again (I-45)
# ---------------------------------------------------------------------------


def test_the_recorded_answers_with_the_filter_hold_no_canary() -> None:
    for case in CASES:
        text = (FIXTURES / f"graphql-find-{case}-checked.json").read_text(encoding="utf-8")
        assert not CANARY.search(text), case
    assert _answer("graphql-find-private-checked.json")["data"]["find"]["count"] == 0


def test_without_the_filter_the_account_reads_private_rows() -> None:
    # What CollectiveAccess sends when checkAccess is not given: the
    # dedicated account is not public (I-45).
    for case in ("private-relation", "restricted-representation", "private-collection"):
        text = (FIXTURES / f"graphql-find-{case}-unchecked.json").read_text(encoding="utf-8")
        assert CANARY.search(text), case


@pytest.mark.parametrize(
    "case", ["private-relation", "restricted-representation", "private-collection"]
)
def test_a_row_outside_the_public_codes_is_removed_whole(case: str) -> None:
    oid, doc = ca.flatten_object(_row(case, "unchecked"), PUBLIC)
    _oid, filtered = ca.flatten_object(_row(case), PUBLIC)
    assert (oid, doc) == (_oid, filtered)
    assert not CANARY.search(json.dumps(doc, ensure_ascii=False)), doc


def test_what_is_kept_of_an_object() -> None:
    oid, doc = ca.flatten_object(_row("restricted-representation"), PUBLIC)
    assert oid == "6" and doc["id"] == "6" and doc["type"] == "object"
    assert doc["identifiers"] == ["silene-v1-0006"]
    assert doc["title"].startswith("Registre paroissial")
    assert doc["collection"] == "Fonds synthétique Aubépine"
    assert doc[SETS_FIELD] == ["1"]
    assert doc["representations"] == ["Vue publique 6"]
    _oid, alone = ca.flatten_object(_row("private-collection", "unchecked"), PUBLIC)
    assert alone[SETS_FIELD] == [NO_SET] and "collection" not in alone


def test_an_absent_code_is_private() -> None:
    row = _drop(_row("restricted-representation", "unchecked"), "ca_object_representations.access")
    _oid, doc = ca.flatten_object(row, PUBLIC)
    assert "representations" not in doc
    row = _drop(_row("private-relation", "unchecked"), "ca_objects.related.access")
    _oid, doc = ca.flatten_object(row, PUBLIC)
    assert "related" not in doc
    with pytest.raises(AppError) as err:
        ca.flatten_object(_drop(_row("public"), "ca_objects.access"), PUBLIC)
    assert err.value.code == "source_access_breach"


def test_an_unreadable_code_is_private() -> None:
    row = _row("restricted-representation", "unchecked")
    _bundle(row, "ca_object_representations.access")["values"] = [{"value": "public|0"}]
    _oid, doc = ca.flatten_object(row, PUBLIC)
    assert "representations" not in doc


@pytest.mark.parametrize("case", ["private", "restricted"])
def test_an_object_outside_the_public_codes_is_a_breach(case: str) -> None:
    with pytest.raises(AppError) as err:
        ca.flatten_object(_row(case, "unchecked"), PUBLIC)
    assert err.value.code == "source_access_breach" and err.value.status_code == 502


def test_another_code_only_as_a_widening() -> None:
    # The restricted objects carry code 2: published only once declared.
    oid, doc = ca.flatten_object(_row("restricted", "unchecked"), frozenset({1, 2}))
    assert doc["id"] == oid and "title" in doc
    assert oid == str(MANIFEST["objects"][MANIFEST["cases"]["restricted"][0]])
    assert ca.public_codes(None) == frozenset({1})
    with pytest.raises(AppError):
        ca.public_codes([-1])


def test_lists_that_do_not_line_up_are_an_error() -> None:
    row = _row("restricted-representation", "unchecked")
    _bundle(row, "ca_object_representations.preferred_labels.name")["values"].pop()
    with pytest.raises(AppError) as err:
        ca.flatten_object(row, PUBLIC)
    assert err.value.code == "backend_unavailable"


def test_the_blank_label_is_no_title() -> None:
    row = _row("public")
    _bundle(row, "ca_objects.preferred_labels.name")["values"] = [{"value": ca.BLANK_LABEL}]
    _oid, doc = ca.flatten_object(row, PUBLIC)
    assert "title" not in doc


def test_an_object_without_its_identifier_is_an_error() -> None:
    row = _row("public")
    row["id"] = 999
    with pytest.raises(AppError):
        ca.flatten_object(row, PUBLIC)


# ---------------------------------------------------------------------------
# A CollectiveAccess answering with the recorded rows
# ---------------------------------------------------------------------------


class CollectiveAccess:
    """GraphQL services answering from the recorded rows (``httpx.MockTransport``)."""

    def __init__(
        self,
        *,
        ignore_check_access: bool = False,
        unlisted: tuple[str, ...] = (),
        withdrawn: tuple[str, ...] = (),
    ) -> None:
        self.checked = {r["id"]: r for r in (_row(c) for c in CASES)}
        self.unchecked = {
            r["id"]: r for r in (_row(c, "unchecked") for c in (*CASES, "private", "restricted"))
        }
        self.ignore_check_access = ignore_check_access
        self.unlisted = {int(i) for i in unlisted}
        self.withdrawn = {int(i) for i in withdrawn}
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def _ok(self, data: Any) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "data": data})

    def _rows(self, access: Any) -> dict[int, dict[str, Any]]:
        if access is None or self.ignore_check_access:
            return self.unchecked
        assert access == [1], access
        return self.checked

    def handler(self, request: httpx.Request) -> httpx.Response:
        service = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content)
        document, variables = body["query"], body.get("variables") or {}
        self.requests.append((service, body))
        if not request.url.path.startswith("/providence/service.php/"):
            return httpx.Response(404)
        if service == "Auth" and document == ca.LOGIN:
            return self._ok({"login": {"jwt": "recorded-jwt"}})
        if request.headers.get("authorization") != "Bearer recorded-jwt":
            return httpx.Response(401)
        if service == "Status" and document == ca.STATUS:
            return httpx.Response(200, content=(FIXTURES / "graphql-status.json").read_bytes())
        if service == "Search" and document == ca.OBJECTS:
            rows = [r for i, r in sorted(self._rows(variables["access"]).items())]
            rows = [r for r in rows if r["id"] not in self.unlisted | self.withdrawn]
            start, limit = variables["start"], variables["limit"]
            return self._ok({"search": {"count": len(rows), "result": rows[start : start + limit]}})
        if service == "Search" and document == ca.OBJECTS_BY_ID:
            asked = {int(i) for i in variables["ids"]}
            rows = [
                r
                for i, r in sorted(self._rows(variables["access"]).items())
                if i in asked and i not in self.withdrawn
            ]
            return self._ok({"find": {"count": len(rows), "result": rows}})
        return httpx.Response(500, json={"ok": False, "errors": [{"message": "refused"}]})

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _config() -> AppConfig:
    mapping = {k: v.model_dump() for k, v in load_mapping_profile("collectiveaccess-v1").items()}
    return published(
        {"backend": {"type": "mirror"}, "mapping": mapping},
        fields={"title": {"display": True}, "description": {"display": True}},
    )


@pytest.fixture
def state(tmp_path: Path) -> Iterator[SQLiteStore]:
    s = SQLiteStore(tmp_path / "state.sqlite3")
    s.initialize()
    yield s
    s.close()


@pytest.fixture
def mirror(tmp_path: Path) -> Iterator[MirrorStore]:
    s = MirrorStore(tmp_path / "mirror.sqlite3")
    yield s
    s.close()


CREATED = "2026-01-01T00:00:00Z"
SOURCE = 911


@pytest.fixture
def credential() -> Iterator[None]:
    save_credential(SOURCE, CREATED, BASE, SourceCredential(username="reader", password="pw-1"))
    yield
    delete_credential(SOURCE)


def _params(**extra: Any) -> dict[str, Any]:
    return {
        "url": BASE,
        "connector": "collectiveaccess",
        "source": SOURCE,
        "source_created_at": CREATED,
        "public_codes": [1],
        **extra,
    }


class Harness:
    def __init__(self, state: SQLiteStore, mirror: MirrorStore, source: CollectiveAccess) -> None:
        self.mirror = mirror
        self.executor = JobExecutor(JobRepository(state), start_thread=False)
        self.executor.register(
            "mirror_sync",
            lambda job: MirrorSyncTask(
                job,
                store=mirror,
                config=_config,
                client_factory=source.client,
                sleep=lambda _s: None,
            ),
        )

    def run(self, mode: str = "full", **params: Any) -> Job:
        job = self.executor.submit(
            "mirror_sync", f"source-{SOURCE}", {"mode": mode, **_params(**params)}
        )
        assert self.executor.run_next()
        return self.executor.repository.get(job.id)

    def stored(self) -> dict[str, dict[str, Any]]:
        rows = self.mirror.reader().execute(
            "SELECT d.source_record_id, d.record_json FROM documents d "
            "JOIN active_generation a USING (gen_id)"
        )
        return {str(r[0]): json.loads(r[1]) for r in rows}


def _codes(job: Job) -> set[str]:
    return {e.get("code", "") for e in job.errors}


def test_a_full_synchronisation_stores_the_public_objects(
    state: SQLiteStore, mirror: MirrorStore, credential: None
) -> None:
    source = CollectiveAccess()
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    stored = Harness(state, mirror, source).stored()
    assert set(stored) == {str(i) for i in source.checked}
    assert not CANARY.search(json.dumps(stored, ensure_ascii=False))
    # checkAccess on every request, the dedicated account's token, the
    # three read services only, no mutation; no credential in the job.
    services = {s for s, _b in source.requests}
    assert services == {"Auth", "Status", "Search"}
    for service, body in source.requests:
        assert "mutation" not in body["query"].lower()
        if service == "Search":
            assert body["variables"]["access"] == [1]
    assert "pw-1" not in json.dumps(job.params) and "reader" not in json.dumps(job.params)


def test_a_server_that_ignores_check_access_publishes_nothing(
    state: SQLiteStore, mirror: MirrorStore, credential: None
) -> None:
    assert Harness(state, mirror, CollectiveAccess()).run().state == "activated"
    before = Harness(state, mirror, CollectiveAccess()).stored()
    job = Harness(state, mirror, CollectiveAccess(ignore_check_access=True)).run()
    assert job.state == "failed"
    assert "source_access_breach" in _codes(job), job.errors
    assert Harness(state, mirror, CollectiveAccess()).stored() == before


def test_a_first_run_against_such_a_server_activates_nothing(
    state: SQLiteStore, mirror: MirrorStore, credential: None
) -> None:
    job = Harness(state, mirror, CollectiveAccess(ignore_check_access=True)).run()
    assert job.state == "failed" and "source_access_breach" in _codes(job)
    assert Harness(state, mirror, CollectiveAccess()).stored() == {}


def test_an_object_not_listed_but_still_public_is_kept(
    state: SQLiteStore, mirror: MirrorStore, credential: None
) -> None:
    assert Harness(state, mirror, CollectiveAccess()).run().state == "activated"
    source = CollectiveAccess(unlisted=("17",))
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    assert "17" in Harness(state, mirror, source).stored()
    asked = [b for s, b in source.requests if b["query"] == ca.OBJECTS_BY_ID]
    assert [b["variables"]["ids"] for b in asked] == [["17"]]
    assert all(b["variables"]["access"] == [1] for b in asked)


def test_an_object_no_longer_served_is_withdrawn_at_the_full_run(
    state: SQLiteStore, mirror: MirrorStore, credential: None
) -> None:
    assert Harness(state, mirror, CollectiveAccess()).run().state == "activated"
    source = CollectiveAccess(withdrawn=("17",))
    job = Harness(state, mirror, source).run()
    assert job.state == "activated", job.errors
    assert "17" not in Harness(state, mirror, source).stored()


def test_an_incremental_run_is_refused(
    state: SQLiteStore, mirror: MirrorStore, credential: None
) -> None:
    job = Harness(state, mirror, CollectiveAccess()).run("incremental")
    assert job.state == "failed" and "full_only" in _codes(job), job.errors


def test_without_its_credential_nothing_is_read(state: SQLiteStore, mirror: MirrorStore) -> None:
    source = CollectiveAccess()
    job = Harness(state, mirror, source).run()
    assert job.state == "failed" and "source_credentials_missing" in _codes(job), job.errors
    assert source.requests == []


def test_the_sample_reads_as_a_synchronisation(credential: None) -> None:
    sample = sample_source(
        "collectiveaccess", _params(), 2, client_factory=CollectiveAccess().client
    )
    assert len(sample.records) == 2
    assert mapping_profile("collectiveaccess")[0] == "collectiveaccess-v1"


# ---------------------------------------------------------------------------
# Levels and detection (I-2, I-43)
# ---------------------------------------------------------------------------


def test_the_profile_is_c_and_the_generic_fallback_b() -> None:
    entry = load_registry()["collectiveaccess"]
    [interface] = entry.interfaces
    assert (interface.protocol, interface.credentials) == ("graphql", "basic_or_bearer")
    assert entry.fallback == "oai-pmh"
    # Not certified: the role is not read-only and no version is readable
    # by the account (lot L5-h); I-45 says C until the maintainer revises it.
    assert entry.qualification.status == "experimental"
    with CollectiveAccess().client() as client:
        session = ca.Session(client, BASE, SourceCredential(username="u", password="p"))
        assessment = ca.assess(session)
    assert assessment.level == "C", assessment.reasons
    assert (
        ca.recognised(
            ca.Session(CollectiveAccess().client(), BASE, SourceCredential(token="recorded-jwt"))
        ).detection_class
        == "probable"
    )


def test_the_provider_of_collectiveaccess_is_neither_atom_nor_koha() -> None:
    # CollectiveAccess routes any path below its provider to it and names
    # its own address in <request> (lot L5-h): a probe appended to it is
    # answered, which used to read as AtoM or Koha, probable.
    resp = Response(200, {}, (FIXTURES / "oai-identify.xml").read_bytes())
    assert detect_oai(resp) is not None
    assert detect_atom_oai(resp) is None
    assert detect_koha_oai(resp) is None
    found = detection.detect(
        "http://127.0.0.1:63101/service.php/OAI/dc",
        client=httpx.Client(
            transport=httpx.MockTransport(
                lambda r: (
                    httpx.Response(
                        200,
                        content=(FIXTURES / "oai-identify.xml").read_bytes(),
                        headers={"content-type": "text/xml"},
                    )
                    if r.url.params.get("verb") == "Identify"
                    else httpx.Response(404)
                )
            )
        ),
    )
    products = {c.product for c in found.candidates}
    assert "atom" not in products and "koha" not in products, found.candidates


# ---------------------------------------------------------------------------
# The API (I-32, I-45)
# ---------------------------------------------------------------------------


def _create(client: TestClient, headers: dict[str, str], **extra: Any) -> Any:
    body = {
        "label": "CA",
        "kind": "collectiveaccess",
        "url": f"{BASE}/service.php/Search",
        "username": "silene-reader",
        "password": "Reader-pass-1",
        **extra,
    }
    return client.post("/admin/v1/imports", json=body, headers=headers)


def test_the_api_declares_a_collectiveaccess_source(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    from app.admin_api.imports import pull_params
    from app.dependencies import container

    created = _create(client, admin_headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["url"] == BASE and body["metadata_prefix"] == "1"
    assert "Reader-pass-1" not in created.text and "silene-reader" not in created.text
    src = container.store.get_import_source(body["id"])
    path = credential_path(src.id)
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 or os.name == "nt"
    assert pull_params(src) == {
        "url": BASE,
        "connector": "collectiveaccess",
        "source": src.id,
        "source_created_at": src.created_at,
        "public_codes": [1],
        # Decision I-60 (lot L8-p): how a source is read carries its declared
        # perimeter.
        "address_scope": "auto",
    }
    assert "Reader-pass-1" not in json.dumps(pull_params(src))
    assert "Reader-pass-1" not in client.get("/admin/v1/imports", headers=admin_headers).text
    incremental = client.post(
        f"/admin/v1/imports/{src.id}/run", json={"mode": "incremental"}, headers=admin_headers
    )
    assert incremental.status_code in {400, 409}, incremental.text
    if incremental.status_code == 400:
        assert incremental.json()["error"]["code"] == "full_only"
    deleted = client.delete(f"/admin/v1/imports/{src.id}", headers=admin_headers)
    assert deleted.status_code in {200, 204}, deleted.text
    assert not path.exists()


def test_the_api_refuses_a_source_it_could_not_read_safely(
    client: TestClient, admin_headers: dict[str, str]
) -> None:
    from app.dependencies import container

    before = container.store.list_import_sources()
    plain = _create(client, admin_headers, url="http://ca.example.org/providence")
    assert plain.status_code in {400, 422} and "Reader-pass-1" not in plain.text
    nothing = _create(client, admin_headers, username=None, password=None)
    assert nothing.status_code in {400, 422}
    both = _create(client, admin_headers, token="tok-1")
    assert both.status_code in {400, 422} and "tok-1" not in both.text
    other = client.post(
        "/admin/v1/imports",
        json={
            "label": "OAI",
            "kind": "oaipmh",
            "url": "https://oai.example.org/oai",
            "username": "u",
            "password": "Reader-pass-1",
        },
        headers=admin_headers,
    )
    assert other.status_code in {400, 422} and "Reader-pass-1" not in other.text
    widened = _create(client, admin_headers, metadata_prefix="1,2")
    assert widened.status_code == 400, widened.text
    assert widened.json()["error"]["code"] == "acknowledgement_required"
    assert container.store.list_import_sources() == before
    accepted = _create(client, admin_headers, metadata_prefix="2,1", acknowledge=True)
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["metadata_prefix"] == "1,2"
    client.delete(f"/admin/v1/imports/{accepted.json()['id']}", headers=admin_headers)


def test_the_imports_page_declares_a_collectiveaccess_source(
    client: TestClient, admin_ui_session: str
) -> None:
    from app.dependencies import container

    page = client.get("/admin/ui/imports")
    assert 'value="collectiveaccess"' in page.text and 'name="ca_password"' in page.text
    form = {
        "csrf_token": admin_ui_session,
        "label": "CA UI",
        "kind": "collectiveaccess",
        "url": f"{BASE}/",
        "ca_username": "silene-reader",
        "ca_password": "Reader-pass-2",
    }
    before = container.store.list_import_sources()
    for refused in (
        {"url": "http://ca.example.org/providence"},  # CON-05
        {"ca_password": ""},  # no account
        {"ca_token": "tok-2"},  # both
        {"ca_access_codes": "1,2"},  # a widening, not acknowledged
        {"ca_access_codes": "public"},
    ):
        answer = client.post("/admin/ui/imports/add", data={**form, **refused})
        assert answer.status_code == 400, (refused, answer.status_code)
        assert "Reader-pass-2" not in answer.text and "tok-2" not in answer.text
    assert container.store.list_import_sources() == before
    ui = client.post("/admin/ui/imports/add", data=form)
    assert ui.status_code == 200, ui.text
    assert "Reader-pass-2" not in ui.text
    [stored] = [s for s in container.store.list_import_sources() if s.label == "CA UI"]
    assert (stored.url, stored.metadata_prefix) == (BASE, "1")
    assert load_credential(stored.id, stored.created_at, stored.url).password == "Reader-pass-2"
    assert "Reader-pass-2" not in client.get("/admin/ui/imports").text
    widened = client.post(
        "/admin/ui/imports/add",
        data={**form, "label": "CA UI 2", "ca_access_codes": "2,1", "ca_acknowledge": "1"},
    )
    assert widened.status_code == 200, widened.text
    [second] = [s for s in container.store.list_import_sources() if s.label == "CA UI 2"]
    assert second.metadata_prefix == "1,2"
    for src in (stored, second):
        gone = client.post(
            f"/admin/ui/imports/{src.id}/delete", data={"csrf_token": admin_ui_session}
        )
        assert gone.status_code == 200, gone.text
        assert not credential_path(src.id).exists()


def test_the_generic_acknowledgement_names_privileged_networks() -> None:
    from app.admin_ui.assistant.source import EVIDENCE, OAI_KIND
    from app.admin_ui.messages.assistant import EN, FR
    from app.admin_ui.messages.console import EN as CONSOLE_EN, FR as CONSOLE_FR

    for catalogue in (EN, FR):
        for key in ("assistant.found.oai.acknowledge", "assistant.found.oai.reads"):
            assert "privileged_networks" in catalogue[key], key
    assert "privileged_networks" in EVIDENCE[OAI_KIND]
    assert "privileged_networks" in CONSOLE_EN["imports.add.url_help"]
    assert "privileged_networks" in CONSOLE_FR["imports.add.url_help"]
    assert "privileged_networks" in load_registry()["oai-pmh"].visibility.notes


def test_the_access_codes_are_read_strictly() -> None:
    assert normalize_metadata_prefix("collectiveaccess", None) == "1"
    assert parse_access_codes("2, 1,2") == (1, 2)
    assert format_access_codes((1, 2)) == "1,2"
    for bad in ("public", "-1", "1;2", ""):
        with pytest.raises(ValueError):
            parse_access_codes(bad)


def test_access_code_0_is_never_public(
    client: TestClient, admin_headers: dict[str, str], admin_ui_session: str
) -> None:
    # Review of L5 (finding 6): 0 is CollectiveAccess's "not accessible to
    # public"; it was accepted although the text said "positive integers".
    from app.dependencies import container

    for raw in ("0", "0,1", "1, 0", "00"):
        with pytest.raises(ValueError) as refused:
            parse_access_codes(raw)
        assert "positive" in str(refused.value)
    with pytest.raises(AppError) as zero:
        ca.public_codes([0, 1])
    assert zero.value.code == "invalid_configuration"
    assert "positive" in zero.value.message
    before = container.store.list_import_sources()
    api = _create(client, admin_headers, metadata_prefix="0,1", acknowledge=True)
    assert api.status_code in {400, 422}, api.text
    form = {
        "csrf_token": admin_ui_session,
        "label": "CA zero",
        "kind": "collectiveaccess",
        "url": f"{BASE}/",
        "ca_username": "silene-reader",
        "ca_password": "Reader-pass-2",
        "ca_access_codes": "0,1",
        "ca_acknowledge": "1",
    }
    ui = client.post("/admin/ui/imports/add", data=form)
    assert ui.status_code == 400, ui.text
    assert container.store.list_import_sources() == before
    from app.admin_ui.messages.console import EN as CONSOLE_EN, FR as CONSOLE_FR

    assert "positive" in CONSOLE_EN["imports.error.ca_codes"]
    assert "positifs" in CONSOLE_FR["imports.error.ca_codes"]


# ---------------------------------------------------------------------------
# The harness (lot L5-h)
# ---------------------------------------------------------------------------


def _oai_repository() -> Any:
    import importlib.util
    import sys

    path = ROOT / "scripts" / "qualification" / "collectiveaccess" / "oai_repository.py"
    spec = importlib.util.spec_from_file_location("silene_qual_ca_oai_repository_l5h", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_descriptor_declares_the_departures_of_the_provider() -> None:
    tool = _oai_repository()
    assert tool.XSD_DEVIATIONS == []
    codes = [d["code"] for d in tool.PROTOCOL_DEVIATIONS]
    assert codes == ["until_alone_ignored", "window_on_any_change"]
    assert all(d["reason"] for d in tool.PROTOCOL_DEVIATIONS)
    # The generic suite proves each one before it takes another route.
    suite = (ROOT / "tests" / "qualification" / "oai_generic").joinpath(
        "test_qualification_oai_generic.py"
    )
    text = suite.read_text(encoding="utf-8")
    assert '"until is no longer ignored"' in text
    assert '"the datestamps now follow the last change"' in text


def test_the_harness_never_runs_through_silene() -> None:
    # Only the harness changes CollectiveAccess (ca.sh, its PHP scripts);
    # the application holds no PHP and no write.
    harness = ROOT / "scripts" / "qualification" / "collectiveaccess"
    assert (harness / "php" / "mutate.php").exists()
    probe = (harness / "probe.py").read_text(encoding="utf-8")
    assert "mutation" in probe  # the harness probes the write points itself
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "service.php/Edit" not in text, path


def test_the_pins_of_the_harness() -> None:
    script = (ROOT / "scripts" / "qualification" / "collectiveaccess" / "ca.sh").read_text(
        encoding="utf-8"
    )
    assert re.search(r'^CA_ARCHIVE_SHA256="[0-9a-f]{64}"$', script, re.M)
    assert re.search(r'^CA_COMMIT="[0-9a-f]{40}"$', script, re.M)
    assert re.search(r'^MYSQL_DIGEST="sha256:[0-9a-f]{64}"$', script, re.M)
    lock = json.loads(
        (ROOT / "scripts" / "qualification" / "collectiveaccess" / "composer.lock").read_text(
            encoding="utf-8"
        )
    )
    assert lock["packages"]


def test_the_collectiveaccess_job_runs_the_preflight_the_profile_then_the_generic_suite() -> None:
    import yaml

    workflow = ROOT / ".github" / "workflows" / "qualification.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["collectiveaccess"]
    assert job["name"] == "CollectiveAccess 2.0.12"
    names = [step.get("name", "") for step in job["steps"]]
    runs = {step.get("name", ""): str(step.get("run", "")) for step in job["steps"]}
    order = [
        "Preflight (every canary in CollectiveAccess)",
        "Record fixtures (dataset records only)",
        "CollectiveAccess profile (tests/qualification/collectiveaccess)",
        "Generic OAI-PMH suite (tests/qualification/oai_generic)",
    ]
    assert [n for n in names if n in order] == order
    assert "test_preflight_collectiveaccess.py" in runs[order[0]]
    assert "tests/qualification/collectiveaccess" in runs[order[2]]
    steps = {s.get("name"): s for s in job["steps"]}
    assert steps[order[2]]["env"]["SILENE_QUAL_DESTRUCTIVE"] == "1"
    assert steps[order[3]]["env"]["SILENE_QUAL_DESTRUCTIVE"] == "1"
    for step in job["steps"]:
        uses = step.get("uses")
        if uses:
            assert re.search(r"@[0-9a-f]{40}$", uses), uses
