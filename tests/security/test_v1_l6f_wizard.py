"""Lot L6-f: the simple assistant, screens 0 to 6 (spec V1 §5.2, §5.3; I-36, I-37; INS-11, INS-13).

* each passing criterion of §5.2 holds, and a screen refuses otherwise;
* each detection class takes its route: Omeka S, generic OAI-PMH, a
  search engine to the expert configuration, anything else to the
  support sheet (never a failure);
* the support sheet holds no secret: no credential, token, key or query
  string, whatever the operator typed or the configuration holds;
* publishing needs the checks of screen 5 on the configuration as it
  stands: a change of the mapping after them makes "Publish" unavailable
  (INS-11); publishing an identical configuration again changes nothing;
* collections (I-37): Silene copies the whole source; a record moved out
  of a published collection stops being served after the next copy;
  changing the selection launches no copy; "records without collection"
  is counted only when measured, never deduced;
* a CSV file, an OAI-PMH repository (recorded: two sets, one deleted
  record) and a recorded Omeka S 4.2.1 go all the way to a public API
  answer, in French and in English.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_ui.assistant import (
    collections as listing,
    detect,
    sheet,
    state as states,
    upload,
)
from app.admin_ui.assistant.state import Found
from app.config.models import AppConfig
from app.dependencies import container
from app.jobs.executor import JobExecutor, JobRepository
from app.mapping import sample as sampling
from app.sync.task import MirrorSyncTask
from tests._replay import RecordedOai, RecordedOmeka, Replayed, mock_client

OMEKA = "https://omeka.example.org/omeka"
OAI = "https://oai.example.org/oai"
SETUP = "/admin/ui/setup"
CSV = (
    "id,title,creator,description,date\n"
    "csv-1,Vue du port,Nadar,Une vue du port de Valbrume,1850\n"
    "csv-2,Carte marine,Anonyme,Une carte du littoral,1750\n"
    "csv-3,Portrait,Nadar,Un portrait d'atelier,1860\n"
)


class Sources:
    """The source the assistant reads, swapped per test."""

    def __init__(self) -> None:
        self.current: Replayed | None = None

    def client(self, *_args: Any, **_kwargs: Any) -> httpx.Client:
        assert self.current is not None, "no source set for this test"
        return mock_client(self.current)

    def omeka(self, version: str = "4.2.1") -> RecordedOmeka:
        source = RecordedOmeka(OMEKA, version)
        self.current = source
        return source

    def oai(self) -> RecordedOai:
        source = RecordedOai("/oai")
        self.current = source
        return source


def _unpublished() -> None:
    data = container.config_manager.config.model_dump(mode="python")
    data["publication"]["status"] = "unpublished"
    container.config = AppConfig.model_validate(data)


@pytest.fixture
def sources(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Sources]:
    holder = Sources()
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    monkeypatch.setattr(detect, "probe_client", holder.client)
    monkeypatch.setattr(listing, "default_client", holder.client)
    monkeypatch.setattr(sampling, "default_client", holder.client)
    executor = JobExecutor(JobRepository(lambda: container.store), start_thread=False)
    executor.register(
        "mirror_sync",
        lambda job: MirrorSyncTask(
            job,
            store=container.mirror_store,
            config=lambda: container.config_manager.config,
            client_factory=holder.client,
            sleep=lambda _s: None,
        ),
    )
    container._jobs = executor
    _unpublished()
    yield holder
    if container._mirror is not None:
        container._mirror.close()


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------


def run_jobs() -> None:
    while container.jobs.run_next():
        pass


def jobs(sid: int) -> list[Any]:
    return container.jobs.repository.for_source(f"source-{sid}")


def detect_page(client: TestClient, csrf: str, address: str, lang: str = "en") -> httpx.Response:
    return client.post(
        f"{SETUP}/connect/detect?lang={lang}", data={"csrf_token": csrf, "address": address}
    )


def connect(client: TestClient, csrf: str, address: str, route: str, ack: bool = False) -> int:
    data = {"csrf_token": csrf, "address": address, "route": route}
    if ack:
        data["acknowledge"] = "yes"
    response = client.post(f"{SETUP}/connect/source", data=data, follow_redirects=False)
    assert response.status_code == 303, response.text
    found = re.fullmatch(rf"{SETUP}/sources/(\d+)/collections", response.headers["location"])
    assert found is not None, response.headers["location"]
    return int(found.group(1))


def send_file(
    client: TestClient,
    csrf: str | None,
    content: str | bytes = CSV,
    *,
    file_format: str = "csv",
    ack: bool = True,
    name: str = "collection.csv",
) -> httpx.Response:
    data = {"format": file_format}
    if csrf is not None:
        data["csrf_token"] = csrf
    if ack:
        data["acknowledge"] = "yes"
    body = content.encode("utf-8") if isinstance(content, str) else content
    return client.post(
        f"{SETUP}/connect/file",
        data=data,
        files={"file": (name, body, "text/csv")},
        follow_redirects=False,
    )


def file_source(client: TestClient, csrf: str, content: str = CSV) -> int:
    response = send_file(client, csrf, content)
    assert response.status_code == 303, response.text
    return int(response.headers["location"].split("/")[-2])


def screen(client: TestClient, sid: int, name: str, lang: str = "en") -> httpx.Response:
    return client.get(f"{SETUP}/sources/{sid}/{name}?lang={lang}")


def post(client: TestClient, csrf: str, sid: int, name: str, **fields: Any) -> httpx.Response:
    return client.post(
        f"{SETUP}/sources/{sid}/{name}",
        data={"csrf_token": csrf, **fields},
        follow_redirects=False,
    )


def choose_collections(
    client: TestClient, csrf: str, sid: int, *ids: str, empty: tuple[str, ...] = ()
) -> httpx.Response:
    screen(client, sid, "collections")
    return post(client, csrf, sid, "collections", collection=list(ids), accept_empty=list(empty))


def choose_records(client: TestClient, csrf: str, sid: int, *fields: str) -> httpx.Response:
    return post(client, csrf, sid, "records", show=list(fields))


def to_verification(
    client: TestClient, csrf: str, sid: int, access: str = "public"
) -> httpx.Response:
    chosen = post(client, csrf, sid, "publication", access=access)
    assert chosen.status_code == 303, chosen.text
    return post(client, csrf, sid, "verification")


def accept_and_publish(client: TestClient, csrf: str, sid: int) -> httpx.Response:
    readiness = states.load()
    from app.admin_ui.assistant import verification

    src = container.store.get_import_source(sid)
    if verification.readiness(src, readiness).reason == "warnings":
        assert post(client, csrf, sid, "verification/accept").status_code == 303
    return post(client, csrf, sid, "service")


def published(
    client: TestClient,
    csrf: str,
    sid: int,
    collections: tuple[str, ...],
    fields: tuple[str, ...] = ("title", "creators"),
    access: str = "public",
) -> httpx.Response:
    assert choose_collections(client, csrf, sid, *collections).status_code == 303
    chosen = choose_records(client, csrf, sid, *fields)
    assert chosen.status_code == 303, chosen.text
    run_jobs()
    assert to_verification(client, csrf, sid, access).status_code == 303
    response = accept_and_publish(client, csrf, sid)
    assert response.status_code == 200, response.text
    return response


def _assert_clean(*pages: httpx.Response) -> None:
    for page in pages:
        assert "SILENECANARY" not in page.text
        assert "Traceback" not in page.text


# ---------------------------------------------------------------------------
# End to end: a file, an OAI-PMH repository, an Omeka S site
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_csv_file_goes_all_the_way_to_the_public_api(
    client: TestClient, admin_ui_session: str, sources: Sources, lang: str
) -> None:
    csrf = admin_ui_session
    pages = [client.get(f"{SETUP}?lang={lang}")]
    sid = file_source(client, csrf)
    pages.append(screen(client, sid, "collections", lang))
    assert 'value="file"' in pages[-1].text
    response = published(client, csrf, sid, ("file",))
    pages.append(response)
    assert "http://testserver/v1/records/csv-1" in response.text
    record = client.get("/v1/records/csv-1")
    assert record.status_code == 200, record.text
    assert record.json()["title"] == "Vue du port"
    assert record.json()["creators"] == ["Nadar"]
    assert record.json().get("description") is None
    found = client.get("/v1/search", params={"q": "carte"}).json()
    assert [r["id"] for r in found["results"]] == ["csv-2"]
    # The file is not kept once copied (SEC-04).
    staged = states.load().file
    assert staged is not None and not Path(staged.path).exists()
    _assert_clean(*pages)


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_an_oai_repository_goes_all_the_way_to_the_public_api(
    client: TestClient, admin_ui_session: str, sources: Sources, lang: str
) -> None:
    csrf = admin_ui_session
    sources.oai()
    found = detect_page(client, csrf, OAI, lang)
    assert found.status_code == 200, found.text
    assert 'name="acknowledge"' in found.text  # generic mode, confirmed (§5.3)
    sid = connect(client, csrf, OAI, "oai", ack=True)
    page = screen(client, sid, "collections", lang)
    assert page.status_code == 200, page.text
    photos, cartes = listing.collection_id("photos"), listing.collection_id("cartes")
    for cid in (photos, cartes, listing.NONE_ID):
        assert f'value="{cid}"' in page.text
    assert "checked" not in page.text  # nothing preselected (INS-05)
    published(client, csrf, sid, (photos,))
    # Published: the records of "photos"; "cartes" alone and no set are not.
    assert client.get("/v1/records/vb-0001").status_code == 200
    assert client.get("/v1/records/vb-0004").status_code == 200  # photos and cartes
    assert client.get("/v1/records/vb-0003").status_code == 404
    assert client.get("/v1/records/vb-0005").status_code == 404
    # The deleted record was never served: no tombstone for it (I-7).
    assert client.get("/v1/records/vb-0006").status_code == 404
    collections = client.get("/v1/collections").json()
    assert [c["id"] for c in collections["collections"]] == [photos]


@pytest.mark.parametrize("lang", ["en", "fr"])
def test_a_recorded_omeka_s_goes_all_the_way_to_the_public_api(
    client: TestClient, admin_ui_session: str, sources: Sources, lang: str
) -> None:
    csrf = admin_ui_session
    sources.omeka("4.2.1")
    found = detect_page(client, csrf, OMEKA + "/api", lang)
    assert found.status_code == 200, found.text
    assert "4.2.1" in found.text
    assert f'value="{OMEKA}"' in found.text
    sid = connect(client, csrf, OMEKA, "omeka")
    page = screen(client, sid, "collections", lang)
    assert page.status_code == 200, page.text
    first = listing.collection_id("1")
    assert f'value="{first}"' in page.text
    response = published(client, csrf, sid, (first,))
    _assert_clean(page, response)
    # A public item of the published item set, without its private value.
    record = client.get("/v1/records/4")
    assert record.status_code == 200, record.text
    assert "SILENECANARY" not in record.text
    # An item of the other item set only is not published.
    assert client.get("/v1/records/257").status_code == 404
    # Omeka's o:title holds a private title: never read.
    stored = client.get("/v1/records/34")
    assert stored.status_code == 200 and "SILENECANARY" not in stored.text


# ---------------------------------------------------------------------------
# §5.2: each screen's passing criterion, and its refusal
# ---------------------------------------------------------------------------


def test_screen_0_needs_a_ready_computer_and_a_deployment(
    client: TestClient, admin_ui_session: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.admin_ui.assistant import system

    csrf = admin_ui_session
    welcome = client.get(SETUP)
    assert welcome.status_code == 200
    assert 'id="system-check"' in welcome.text and 'id="language-pick"' in welcome.text
    wrong = client.post(f"{SETUP}/welcome", data={"csrf_token": csrf, "deployment": "cloud"})
    assert wrong.status_code == 400
    monkeypatch.setattr(system, "_engine", lambda: False)
    blocked = client.get(SETUP)
    assert 'id="system-not-ready"' in blocked.text and "disabled" in blocked.text
    refused = client.post(f"{SETUP}/welcome", data={"csrf_token": csrf, "deployment": "local"})
    assert refused.status_code == 409
    assert 'class="error"' in refused.text
    assert states.load().deployment is None
    monkeypatch.undo()
    for deployment in ("service", "local"):
        passed = client.post(
            f"{SETUP}/welcome",
            data={"csrf_token": csrf, "deployment": deployment},
            follow_redirects=False,
        )
        assert passed.status_code == 303
        assert states.load().deployment == deployment


def test_screen_1_an_oai_repository_needs_the_operator_confirmation(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    sources.oai()
    before = container.config_manager.config.model_dump()
    detect_page(client, admin_ui_session, OAI)
    refused = client.post(
        f"{SETUP}/connect/source",
        data={"csrf_token": admin_ui_session, "address": OAI, "route": "oai"},
    )
    assert refused.status_code == 400
    assert 'name="acknowledge"' in refused.text  # asked again, never assumed
    assert container.store.list_import_sources() == []
    assert container.config_manager.config.model_dump() == before


@pytest.mark.parametrize(
    ("content", "ack", "status"),
    [
        (CSV, False, 400),  # not confirmed publishable (I-8)
        ("title,creator\nSans identifiant,Nadar\n", True, 400),  # no identifier column
        ("", True, 400),  # empty
    ],
    ids=["unconfirmed", "no-identifier", "empty"],
)
def test_screen_1_a_file_is_refused_unless_readable_and_confirmed(
    client: TestClient,
    admin_ui_session: str,
    sources: Sources,
    content: str,
    ack: bool,
    status: int,
) -> None:
    from app.runtime_paths import get_home_dir

    before = container.config_manager.config.model_dump()
    response = send_file(client, admin_ui_session, content, ack=ack)
    assert response.status_code == status
    assert 'class="error"' in response.text
    assert container.store.list_import_sources() == []
    assert container.config_manager.config.model_dump() == before
    # Nothing of the file is kept after a refusal (SEC-04).
    assert list((get_home_dir() / "tmp").glob("*")) == []


def test_screen_1_a_file_needs_the_csrf_token_and_a_form(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    from app.runtime_paths import get_home_dir

    assert send_file(client, None).status_code == 403
    assert send_file(client, "forged").status_code == 403
    raw = client.post(f"{SETUP}/connect/file", content=CSV.encode(), follow_redirects=False)
    assert raw.status_code == 400
    assert container.store.list_import_sources() == []
    assert list((get_home_dir() / "tmp").glob("*")) == []


def test_screen_1_a_file_larger_than_the_limit_is_refused(
    client: TestClient, admin_ui_session: str, sources: Sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.runtime_paths import get_home_dir
    from app.sync import files

    monkeypatch.setattr(files, "MAX_UPLOAD_BYTES", 16)
    monkeypatch.setattr(upload, "ENVELOPE_BYTES", 16)
    response = send_file(client, admin_ui_session, CSV * 50)
    assert response.status_code == 413
    assert list((get_home_dir() / "tmp").glob("*")) == []


def test_the_form_parser_keeps_fields_and_file_apart(tmp_path: Path) -> None:
    boundary = b"XyZ"
    body = (
        b'--XyZ\r\nContent-Disposition: form-data; name="csrf_token"\r\n\r\ntok\r\n'
        b'--XyZ\r\nContent-Disposition: form-data; name="file"; filename="a.csv"\r\n'
        b"Content-Type: text/csv\r\n\r\nid,title\r\n--XyZ-not-a-boundary\r\n"
        b"--XyZ--\r\n"
    )
    path = tmp_path / "body"
    path.write_bytes(body)
    received = upload.split(path, boundary, tmp_path)
    assert received.fields == {"csrf_token": "tok"}
    assert received.filename == "a.csv"
    assert received.file is not None
    assert received.file.read_bytes() == b"id,title\r\n--XyZ-not-a-boundary"
    assert not path.exists()
    received.discard()
    assert upload.boundary_of('multipart/form-data; boundary="b1"') == b"b1"
    with pytest.raises(Exception, match="form"):
        upload.boundary_of("application/x-www-form-urlencoded")


def test_screen_2_needs_one_collection_or_an_empty_one_accepted(
    client: TestClient, admin_ui_session: str, sources: Sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    csrf = admin_ui_session
    sources.oai()
    real = listing._oai_set_page

    def cartes_empty(client_: Any, url: str, spec: str, deadline: float) -> Any:
        return (0, []) if spec == "cartes" else real(client_, url, spec, deadline)

    monkeypatch.setattr(listing, "_oai_set_page", cartes_empty)
    detect_page(client, csrf, OAI)
    sid = connect(client, csrf, OAI, "oai", ack=True)
    photos, cartes = listing.collection_id("photos"), listing.collection_id("cartes")
    page = screen(client, sid, "collections")
    assert f'name="accept_empty" value="{cartes}"' in page.text
    assert f'name="accept_empty" value="{photos}"' not in page.text

    nothing = choose_collections(client, csrf, sid)
    assert nothing.status_code == 400
    unknown = choose_collections(client, csrf, sid, "set-unknown")
    assert unknown.status_code == 400
    empty = choose_collections(client, csrf, sid, cartes)
    assert empty.status_code == 400
    assert container.config_manager.config.publication.published_collections() == []
    accepted = choose_collections(client, csrf, sid, cartes, empty=(cartes,))
    assert accepted.status_code == 303
    assert [c.id for c in container.config_manager.config.publication.published_collections()] == [
        cartes
    ]
    assert jobs(sid) == []  # choosing collections copies nothing


def test_screen_3_needs_a_shown_field_and_an_identifier(
    client: TestClient, admin_ui_session: str, sources: Sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.admin_ui.assistant import records

    csrf = admin_ui_session
    sid = file_source(client, csrf)
    assert choose_collections(client, csrf, sid, listing.FILE_ID).status_code == 303
    assert choose_records(client, csrf, sid).status_code == 400
    real = records._proposal

    def without_identifier(*args: Any) -> dict[str, Any]:
        proposal = real(*args)
        for item in proposal["proposal"]:
            if item["public_field"] == "id":
                item["rule"] = None
        return proposal

    monkeypatch.setattr(records, "_proposal", without_identifier)
    page = screen(client, sid, "records")
    assert 'role="alert"' in page.text  # said before the choice
    refused = choose_records(client, csrf, sid, "title")
    assert refused.status_code == 400
    assert translate("errors.record_identifier_missing") in refused.text
    assert container.config_manager.config.publication.fields == {}
    assert jobs(sid) == []


def translate(key: str, lang: str = "en") -> str:
    from app.i18n import translator

    return translator(lang)(key)


def test_screen_4_needs_a_copy_a_known_visibility_and_an_access(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    sid = file_source(client, csrf)
    assert choose_collections(client, csrf, sid, listing.FILE_ID).status_code == 303
    assert choose_records(client, csrf, sid, "title").status_code == 303
    pending = post(client, csrf, sid, "publication", access="public")
    assert pending.status_code == 409  # the copy has not run
    run_jobs()
    assert post(client, csrf, sid, "publication", access="everyone").status_code == 400
    # Visibility undeclared: "we cannot tell internal from public records".
    data = container.config_manager.config.model_dump(mode="python")
    evidence = data["publication"]["scope"]["visibility"]
    data["publication"]["scope"]["visibility"] = {"strategy": "undeclared"}
    container.config = AppConfig.model_validate(data)
    page = screen(client, sid, "publication")
    assert 'id="assistant-visibility"' in page.text
    assert translate("assistant.publication.visibility_unknown") in page.text
    blocked = post(client, csrf, sid, "publication", access="public")
    assert blocked.status_code == 409
    assert states.load().access is None
    data["publication"]["scope"]["visibility"] = evidence
    container.config = AppConfig.model_validate(data)
    assert post(client, csrf, sid, "publication", access="public").status_code == 303
    assert states.load().access == "public"
    # Choosing the access publishes nothing: screen 6 does.
    assert container.config_manager.config.publication.status == "unpublished"


def _ready_to_verify(client: TestClient, csrf: str, access: str = "public") -> int:
    sid = file_source(client, csrf)
    assert choose_collections(client, csrf, sid, listing.FILE_ID).status_code == 303
    assert choose_records(client, csrf, sid, "title").status_code == 303
    run_jobs()
    assert post(client, csrf, sid, "publication", access=access).status_code == 303
    return sid


def test_screens_5_and_6_publish_only_what_was_verified(
    client: TestClient, admin_ui_session: str, sources: Sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.admin_ui.assistant import verification

    csrf = admin_ui_session
    sid = _ready_to_verify(client, csrf)
    service = screen(client, sid, "service")
    assert 'id="assistant-publish"' not in service.text
    unverified = post(client, csrf, sid, "service")
    assert unverified.status_code == 409
    assert translate("assistant.service.reason.not_verified") in unverified.text

    # A failed check: publishing stays unavailable.
    with monkeypatch.context() as patched:
        patched.setattr(verification, "probe", lambda *a: verification.Probe(record_id="csv-1"))
        assert post(client, csrf, sid, "verification").status_code == 303
        failed = screen(client, sid, "verification")
        assert translate("assistant.verify.failed") in failed.text
        assert post(client, csrf, sid, "service").status_code == 409

    assert post(client, csrf, sid, "verification").status_code == 303
    report = screen(client, sid, "verification")
    assert translate("assistant.verify.passed") in report.text
    assert 'id="assistant-publish"' in screen(client, sid, "service").text
    assert container.config_manager.config.publication.status == "unpublished"
    assert post(client, csrf, sid, "service").status_code == 200
    assert container.config_manager.config.publication.status == "public"


def test_warnings_are_accepted_apart_for_the_configuration_verified(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    sid = _ready_to_verify(client, csrf, access="private")
    assert post(client, csrf, sid, "verification").status_code == 303
    page = screen(client, sid, "verification")
    # No key with preview access yet: a point to check, not a failure.
    assert translate("assistant.verify.keys_private") in page.text
    assert translate("assistant.verify.warnings") in page.text
    refused = post(client, csrf, sid, "service")
    assert refused.status_code == 409
    assert translate("assistant.service.reason.warnings") in refused.text
    assert post(client, csrf, sid, "verification/accept").status_code == 303
    assert post(client, csrf, sid, "service").status_code == 200
    assert container.config_manager.config.publication.status == "private"


# ---------------------------------------------------------------------------
# INS-11: "Publish" needs the checks on the configuration as it stands
# ---------------------------------------------------------------------------


def test_publish_is_unavailable_after_a_mapping_change_posterior_to_the_checks(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    sid = _ready_to_verify(client, csrf)
    assert post(client, csrf, sid, "verification").status_code == 303
    assert 'id="assistant-publish"' in screen(client, sid, "service").text
    # The operator shows one more field after the checks.
    content = CSV
    response = send_file(client, csrf, content)
    assert response.status_code == 303
    assert choose_records(client, csrf, sid, "title", "creators").status_code == 303
    service = screen(client, sid, "service")
    assert 'id="assistant-publish"' not in service.text
    assert translate("assistant.service.reason.stale") in service.text
    refused = post(client, csrf, sid, "service")
    assert refused.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"
    # Even with the new copy done, the old checks do not count.
    run_jobs()
    assert post(client, csrf, sid, "service").status_code == 409
    assert translate("assistant.service.reason.stale") in screen(client, sid, "verification").text


def test_publishing_the_same_configuration_again_changes_nothing(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    sid = _ready_to_verify(client, csrf)
    assert post(client, csrf, sid, "verification").status_code == 303
    assert post(client, csrf, sid, "service").status_code == 200
    revisions = container.config_manager.store.numbers()
    revision = container.config_manager.config.publication.revision
    again = post(client, csrf, sid, "service")
    assert again.status_code == 200, again.text
    assert translate("assistant.published.unchanged") in again.text
    assert container.config_manager.store.numbers() == revisions
    assert container.config_manager.config.publication.revision == revision


# ---------------------------------------------------------------------------
# Detection: each class of the corpus takes its route (I-36)
# ---------------------------------------------------------------------------

CORPUS = Path(__file__).resolve().parents[1] / "fixtures" / "detection"
ROUTED = {
    "es-7.17-root.json": ("expert", None),
    "es-8.15-root.json": ("expert", None),
    "os-1.3-root.json": ("expert", None),
    "os-2.19-root.json": ("expert", None),
    "solr-9.11-system-info.json": ("expert", None),
    "solr-10.1-system-info.json": ("expert", None),
    "solr-8.11-system-info.json": ("expert", None),
    # Mirror only, with an acknowledgement: the expert imports page (I-40).
    "sru-1.2-explain.xml": ("expert", None),
    "sru-zebra-2.2.7-explain.xml": ("expert", None),
}


def _answering(body: bytes, status: int = 200) -> Any:
    kind = "text/xml" if body.lstrip().startswith(b"<") else "application/json"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body, headers={"content-type": kind})

    # Decision I-60 (lot L8-p): the probe client takes the declared
    # perimeter of the host; a recorded answer ignores it.
    return lambda *_perimeter: httpx.Client(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("name", sorted(ROUTED))
def test_each_recognised_product_takes_its_route(name: str) -> None:
    route, reason = ROUTED[name]
    found = detect.find_source(
        "https://source.example.org", _answering((CORPUS / name).read_bytes())
    )
    assert (found.route, found.reason) == (route, reason)


@pytest.mark.parametrize("name", sorted(p.name for p in (CORPUS / "negative").iterdir()))
def test_each_negative_of_the_corpus_gets_the_support_sheet(name: str) -> None:
    found = detect.find_source(
        "https://source.example.org", _answering((CORPUS / "negative" / name).read_bytes())
    )
    assert (found.route, found.reason) == ("sheet", "unknown")


def test_omeka_oai_password_and_untested_version_take_their_routes() -> None:
    omeka = RecordedOmeka(OMEKA)
    assert detect.find_source(OMEKA, omeka.client).route == "omeka"
    omeka.version = "4.0.4"
    assert (detect.find_source(OMEKA, omeka.client).route, "sheet") == ("sheet", "sheet")
    assert detect.find_source(OMEKA, omeka.client).reason == "unsupported_version"
    oai = RecordedOai("/oai")
    assert detect.find_source(OAI, oai.client).route == "oai"
    locked = detect.find_source(OMEKA, _answering(b"Login", status=401))
    assert (locked.route, locked.reason) == ("sheet", "auth_required")


def test_the_route_is_shown_never_as_a_failure(
    client: TestClient, admin_ui_session: str, sources: Sources, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        detect, "probe_client", _answering((CORPUS / "es-8.15-root.json").read_bytes())
    )
    page = detect_page(client, admin_ui_session, "https://search.example.org")
    assert page.status_code == 200
    assert 'href="/admin/ui/setup/backend"' in page.text
    assert 'role="alert"' not in page.text


# ---------------------------------------------------------------------------
# INS-13: the support sheet, without any secret
# ---------------------------------------------------------------------------

CANARY = "SILENECANARYsheet0123456789"


def test_the_support_sheet_holds_no_secret(
    client: TestClient,
    admin_ui_session: str,
    admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    csrf = admin_ui_session
    created = client.post(
        "/admin/v1/keys", json={"key_id": "partner-a"}, headers=admin_headers
    ).json()["key"]
    monkeypatch.setattr(detect, "probe_client", _answering(b"Login", status=401))
    # An address with a password or a query string is refused, and kept nowhere.
    for typed in (
        f"https://reader:{CANARY}@catalogue.example.org/koha",
        f"https://catalogue.example.org/koha?token={CANARY}",
        f"https://catalogue.example.org/koha#{CANARY}",
    ):
        assert detect_page(client, csrf, typed).status_code == 400
    assert detect_page(client, csrf, "https://catalogue.example.org/koha").status_code == 200
    secrets = [
        CANARY,
        admin_headers["x-api-key"],
        created,
        csrf,
        *(c.value for c in client.cookies.jar if c.value),
    ]
    for lang in ("en", "fr"):
        html = client.get(f"{SETUP}/support-sheet?lang={lang}")
        text = client.get(f"{SETUP}/support-sheet.txt?lang={lang}")
        assert html.status_code == text.status_code == 200
        assert "attachment" in text.headers["content-disposition"]
        assert "https://catalogue.example.org/koha" in text.text
        assert translate("assistant.sheet.access.anonymous_preferred", lang) in text.text
        sheet_html = html.text.split('id="support-sheet"', 1)[1].split("</article>", 1)[0]
        for secret in secrets:
            assert secret not in text.text, secret[:6]
            assert secret not in sheet_html, secret[:6]
        assert "?" not in text.text.split("https://catalogue.example.org/koha", 1)[1][:2]


def test_the_sheet_cuts_whatever_an_address_carries() -> None:
    found = Found(
        address=f"https://u:{CANARY}@example.org:8443/oai?token={CANARY}#{CANARY}",
        route="sheet",
        reason="unknown",
    )
    built = sheet.build(found)
    assert built.address == "https://example.org:8443/oai"
    text = sheet.text(built, lambda key: key)
    assert CANARY not in text


def test_the_sheet_names_the_registry_interface_and_access() -> None:
    koha = sheet.build(
        Found("https://k.example.org", "sheet", "koha", "probable", None, "not_supported")
    )
    # Koha's own text: how to enable OAI-PMH, and why not SRU (L5-e, I-41).
    assert koha.interface_key == "assistant.sheet.interface.koha"
    # Koha is read anonymously only, never with an account (L5-d).
    assert koha.access_key == "assistant.sheet.access.anonymous_only"
    solr = sheet.build(Found("https://s.example.org", "expert", "solr", "confirmed", "9.11.0"))
    assert solr.access_key == "assistant.sheet.access.basic_or_bearer"
    assert solr.reason == "expert"


# ---------------------------------------------------------------------------
# I-37: the copy holds the whole source; the selection is the publication scope
# ---------------------------------------------------------------------------


def test_a_record_moved_out_of_a_published_collection_stops_being_served(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    omeka = sources.omeka()
    detect_page(client, csrf, OMEKA)
    sid = connect(client, csrf, OMEKA, "omeka")
    first = listing.collection_id("1")
    published(client, csrf, sid, (first,))
    assert client.get("/v1/records/4").status_code == 200
    omeka.move(4, 2)  # into the item set that is not published
    assert post(client, csrf, sid, "copy").status_code == 303
    run_jobs()
    gone = client.get("/v1/records/4")
    assert gone.status_code in {404, 410}, gone.text


def test_changing_the_selection_launches_no_copy(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    sources.omeka()
    detect_page(client, csrf, OMEKA)
    sid = connect(client, csrf, OMEKA, "omeka")
    first, second = listing.collection_id("1"), listing.collection_id("2")
    published(client, csrf, sid, (first,))
    copies = len(jobs(sid))
    revision = container.config_manager.config.publication.revision
    assert client.get("/v1/records/257").status_code == 404
    widened = post(client, csrf, sid, "collections", collection=[first, second])
    assert widened.status_code == 303
    # A new revision, served at once from the copy already made.
    assert len(jobs(sid)) == copies
    assert container.config_manager.config.publication.revision != revision
    assert client.get("/v1/records/257").status_code == 200
    narrowed = post(client, csrf, sid, "collections", collection=[second])
    assert narrowed.status_code == 303
    assert len(jobs(sid)) == copies
    assert client.get("/v1/records/257").status_code == 200
    assert client.get("/v1/records/4").status_code in {404, 410}


def test_records_without_collection_are_counted_only_when_measured(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    csrf = admin_ui_session
    sources.oai()
    detect_page(client, csrf, OAI)
    sid = connect(client, csrf, OAI, "oai", ack=True)

    def row(page: httpx.Response, cid: str) -> str:
        return page.text.split(f'id="collection-{cid}"', 1)[1].split("</div>", 1)[0]

    before = screen(client, sid, "collections")
    photos = listing.collection_id("photos")
    assert "3" in row(before, photos)  # the repository counted its set
    none = row(before, listing.NONE_ID)
    # Six records announced, three and three in sets: never "0" or "1" deduced.
    assert translate("assistant.collections.count.unknown") in none
    assert not re.search(r"\d", none.split("</strong>", 1)[1])
    [entry] = [c for c in states.load().collections if c.id == listing.NONE_ID]
    assert entry.count is None
    published(client, csrf, sid, (photos,))
    after = row(screen(client, sid, "collections"), listing.NONE_ID)
    # Once copied, the copy measures it: one record without a set.
    assert re.search(r"\b1 records \(counted in Silene", after), after


# ---------------------------------------------------------------------------
# Simple mode: every screen in both languages, no technical word
# ---------------------------------------------------------------------------


def test_every_screen_speaks_simple_words_in_both_languages(
    client: TestClient, admin_ui_session: str, sources: Sources
) -> None:
    from app.i18n import EN, FR
    from tests.security.test_v1_l6e_i18n import _BANNED, _visible

    csrf = admin_ui_session
    sources.oai()
    detected = {lang: detect_page(client, csrf, OAI, lang) for lang in ("en", "fr")}
    sid = connect(client, csrf, OAI, "oai", ack=True)
    photos = listing.collection_id("photos")
    final = {lang: published(client, csrf, sid, (photos,)) for lang in ("en",)}
    monkey = {"found": Found("https://x.example.org", "sheet", reason="unknown")}
    state = states.load()
    state.found = monkey["found"]
    states.save(state)
    for lang in ("en", "fr"):
        pages = {
            "welcome": client.get(f"{SETUP}?lang={lang}"),
            "connect": client.get(f"{SETUP}/connect?lang={lang}"),
            "detected": detected[lang],
            "sheet": client.get(f"{SETUP}/support-sheet?lang={lang}"),
            **{
                name: screen(client, sid, name, lang)
                for name in (
                    "collections",
                    "records",
                    "copy",
                    "publication",
                    "verification",
                    "service",
                )
            },
            "published": client.post(
                f"{SETUP}/sources/{sid}/service?lang={lang}", data={"csrf_token": csrf}
            ),
        }
        if lang == "en":
            pages["first-publish"] = final["en"]
        for name, page in pages.items():
            assert page.status_code == 200, (name, page.text[:300])
            assert f'<html lang="{lang}">' in page.text, name
            text = _visible(page.text)
            assert not _BANNED.search(text), (name, lang, _BANNED.search(text))
            assert 'id="expert-banner"' not in page.text, name
            if lang == "fr":
                english = [
                    v
                    for k, v in EN.items()
                    if v != FR[k] and " " in v and "{" not in v and len(v) > 24 and v in text
                ]
                assert not english, (name, english[:3])
