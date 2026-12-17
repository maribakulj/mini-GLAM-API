"""Lot L4-d, carried by the simple assistant of L6-f: an Omeka S site (spec V1 §5, MAP-02, I-15).

Address → detection → collections → information to show → copy →
access → verification → go-live, in the admin web UI:

* every screen needs a signed-in operator, and every POST its CSRF token;
* an address that does not answer as Omeka S takes another route (the
  expert configuration, the support sheet), with nothing created and the
  configuration unchanged; a forged next step is refused (no fallback);
* a live publication read from a search engine is never replaced;
* nothing is shown before the operator approves it (MAP-02);
* the happy path ends with the public API serving the approved fields
  only, from Silene's own store (``backend.type: mirror``);
* a failed copy shows a plain message and never publishes;
* no private Omeka value, and no ``SILENECANARY`` marker, reaches a page.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_ui.assistant import collections as listing, detect, golive, state as states
from app.config.models import AppConfig
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import JobExecutor, JobRepository
from app.mapping import sample as sampling
from app.sync.task import MirrorSyncTask

SITE = "https://omeka.example.org/omeka"
CANARY = "SILENECANARY0123456789ab"
SETUP = "/admin/ui/setup"
# A copy still running: the page says so and offers to show the progress
# (no automatic refresh since L6-a, WCAG 2.2.1).
RUNNING = "The copy is running."


def _literal(text: str, *, public: bool = True) -> dict[str, Any]:
    return {"type": "literal", "property_id": 1, "@value": text, "is_public": public}


def _item(oid: int, title: str = "", **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "@context": f"{SITE}/api-context",
        "@id": f"{SITE}/api/items/{oid}",
        "@type": "o:Item",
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


def _items() -> list[dict[str, Any]]:
    return [
        _item(
            1,
            "Vue du port",
            **{
                "dcterms:creator": [_literal("Nadar"), _literal(CANARY, public=False)],
                "dcterms:description": [_literal("Une vue du port de Marseille")],
                "dcterms:date": [_literal("1850?")],
            },
        ),
        _item(
            2,
            **{
                # Omeka stores the first title in ``o:title``, private or not.
                "o:title": CANARY,
                "dcterms:title": [_literal(CANARY, public=False), _literal("Carte marine")],
                "dcterms:creator": [_literal("Anonyme")],
                "dcterms:description": [_literal("Une carte du littoral")],
            },
        ),
        _item(3, "Brouillon", **{"o:is_public": False, "dcterms:subject": [_literal(CANARY)]}),
    ]


class Omeka:
    """An Omeka S installation under ``/omeka``: its REST API, 404 elsewhere.

    Pages by ``page``/``per_page`` in id order and announces its count in
    ``Omeka-S-Total-Results``, as Omeka S 4.1 and 4.2 do.
    """

    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items
        self.requests: list[str] = []
        self.version: str | None = "4.2.1"
        self.lie_about_total = False
        self.unreachable = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        assert "key_identity" not in request.url.params
        assert "authorization" not in request.headers
        if self.unreachable:
            raise httpx.ConnectError("unreachable", request=request)
        path = request.url.path
        if not path.startswith("/omeka/api/"):
            return httpx.Response(404, text="Not found")
        name = path.removeprefix("/omeka/api/")
        pools = {"items": self.items, "item_sets": [], "resource_classes": []}
        if name not in pools:
            return httpx.Response(404, json={"errors": {"error": "Not found"}})
        pool = sorted(pools[name], key=lambda r: r["o:id"])
        params = dict(request.url.params)
        per_page = int(params.get("per_page", "25"))
        start = (int(params.get("page", "1")) - 1) * per_page
        total = len(pool) + (1 if self.lie_about_total and name == "items" else 0)
        headers = {"Omeka-S-Total-Results": str(total)}
        if self.version is not None:
            headers["Omeka-S-Version"] = self.version
        return httpx.Response(200, json=pool[start : start + per_page], headers=headers)

    def client(self, *_args: Any, **_kwargs: Any) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _search_engine(request: httpx.Request) -> httpx.Response:
    """An Elasticsearch root, and nothing else: not an Omeka S."""
    if request.url.path in {"", "/", "/omeka", "/omeka/"}:
        return httpx.Response(
            200,
            json={
                "name": "node",
                "cluster_name": "c",
                "version": {"number": "8.15.0", "build_flavor": "default"},
                "tagline": "You Know, for Search",
            },
        )
    return httpx.Response(404, json={"error": "no handler"})


def _search_engine(request: httpx.Request) -> httpx.Response:
    """An Elasticsearch root, and nothing else: not an Omeka S."""
    if request.url.path in {"", "/", "/omeka", "/omeka/"}:
        return httpx.Response(
            200,
            json={
                "name": "node",
                "cluster_name": "c",
                "version": {"number": "8.15.0", "build_flavor": "default"},
                "tagline": "You Know, for Search",
            },
        )
    return httpx.Response(404, json={"error": "no handler"})


def _unpublished() -> None:
    """A fresh install: nothing published, the engine settings untouched."""
    data = container.config_manager.config.model_dump(mode="python")
    data["publication"]["status"] = "unpublished"
    container.config = AppConfig.model_validate(data)


@pytest.fixture
def omeka(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Omeka]:
    """A fake Omeka S behind detection, listing, sampling and the copy job."""
    source = Omeka(_items())
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    monkeypatch.setattr(detect, "probe_client", source.client)
    monkeypatch.setattr(listing, "default_client", source.client)
    monkeypatch.setattr(sampling, "default_client", source.client)
    executor = JobExecutor(JobRepository(lambda: container.store), start_thread=False)
    executor.register(
        "mirror_sync",
        lambda job: MirrorSyncTask(
            job,
            store=container.mirror_store,
            config=lambda: container.config_manager.config,
            client_factory=source.client,
            sleep=lambda _s: None,
        ),
    )
    container._jobs = executor
    _unpublished()
    yield source
    if container._mirror is not None:
        container._mirror.close()


def _jobs() -> JobExecutor:
    return container.jobs


def _run_jobs() -> None:
    while _jobs().run_next():
        pass


def _path(sid: int, screen: str) -> str:
    return f"{SETUP}/sources/{sid}/{screen}"


def _connect(client: TestClient, csrf: str, *, collections: bool = True) -> int:
    """Declare the site; with ``collections``, publish its only collection."""
    response = client.post(
        f"{SETUP}/connect/source",
        data={"csrf_token": csrf, "address": SITE, "route": "omeka"},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    found = re.fullmatch(rf"{SETUP}/sources/(\d+)/collections", response.headers["location"])
    assert found is not None, response.headers["location"]
    sid = int(found.group(1))
    if collections:
        assert client.get(_path(sid, "collections")).status_code == 200
        chosen = client.post(
            _path(sid, "collections"),
            data={"csrf_token": csrf, "collection": listing.ALL_ID},
            follow_redirects=False,
        )
        assert chosen.status_code == 303, chosen.text
    return sid


def _choose(client: TestClient, csrf: str, sid: int, *fields: str) -> httpx.Response:
    return client.post(
        _path(sid, "records"),
        data={"csrf_token": csrf, "show": list(fields)},
        follow_redirects=False,
    )


def _publish(client: TestClient, csrf: str, sid: int, access: str) -> httpx.Response:
    """Access, verification (warnings accepted), go-live: the last answer."""
    chosen = client.post(
        _path(sid, "publication"),
        data={"csrf_token": csrf, "access": access},
        follow_redirects=False,
    )
    if chosen.status_code != 303:
        return chosen
    client.post(_path(sid, "verification"), data={"csrf_token": csrf})
    client.post(_path(sid, "verification/accept"), data={"csrf_token": csrf})
    return client.post(_path(sid, "service"), data={"csrf_token": csrf}, follow_redirects=False)


def _assert_clean(*pages: httpx.Response) -> None:
    for page in pages:
        assert "SILENECANARY" not in page.text
        assert "Traceback" not in page.text


# ---------------------------------------------------------------------------
# Login and CSRF
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", f"{SETUP}/connect"),
        ("post", f"{SETUP}/welcome"),
        ("post", f"{SETUP}/connect/detect"),
        ("post", f"{SETUP}/connect/source"),
        ("post", f"{SETUP}/connect/file"),
        ("post", f"{SETUP}/connect/withdraw"),
        ("get", f"{SETUP}/support-sheet"),
        ("get", f"{SETUP}/support-sheet.txt"),
        *[
            (method, f"{SETUP}/sources/1/{screen}")
            for screen in (
                "collections",
                "records",
                "copy",
                "publication",
                "verification",
                "service",
            )
            for method in ("get", "post")
        ],
        ("post", f"{SETUP}/sources/1/verification/accept"),
    ],
)
def test_every_step_needs_a_signed_in_operator(
    client: TestClient, omeka: Omeka, method: str, path: str
) -> None:
    response = getattr(client, method)(path, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"
    assert omeka.requests == []


def test_every_post_needs_its_csrf_token(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    for path in (
        "welcome",
        "connect/detect",
        "connect/source",
        "connect/withdraw",
        *[
            f"sources/1/{screen}"
            for screen in (
                "collections",
                "records",
                "copy",
                "publication",
                "verification",
                "verification/accept",
                "service",
            )
        ],
    ):
        response = client.post(
            f"{SETUP}/{path}", data={"address": SITE, "route": "omeka", "show": "title"}
        )
        assert response.status_code == 403, path
    assert omeka.requests == []
    assert container.store.list_import_sources() == []
    assert not container.config_manager.config.mirror_mode


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_the_detection_shows_the_version_and_takes_the_api_address(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    page = client.get(f"{SETUP}/connect")
    assert page.status_code == 200
    assert 'name="address"' in page.text
    found = client.post(
        f"{SETUP}/connect/detect", data={"csrf_token": admin_ui_session, "address": SITE}
    )
    assert found.status_code == 200, found.text
    assert "4.2.1" in found.text
    assert f'action="{SETUP}/connect/source"' in found.text
    # The ``/api`` address the operator may copy is the same installation.
    via_api = client.post(
        f"{SETUP}/connect/detect",
        data={"csrf_token": admin_ui_session, "address": SITE + "/api"},
    )
    assert via_api.status_code == 200
    assert f'value="{SITE}"' in via_api.text
    # Detection read the anonymous API and wrote nothing.
    assert container.store.list_import_sources() == []
    assert not container.config_manager.config.mirror_mode


@pytest.mark.parametrize(
    ("answer", "route"),
    [
        (_search_engine, "expert"),
        (lambda request: httpx.Response(404, text="Not found"), "sheet"),
        (lambda request: httpx.Response(401, text="Login"), "sheet"),
    ],
    ids=["search-engine", "nothing", "password"],
)
def test_an_address_that_is_not_omeka_s_takes_another_route(
    client: TestClient,
    admin_ui_session: str,
    omeka: Omeka,
    monkeypatch: pytest.MonkeyPatch,
    answer: Any,
    route: str,
) -> None:
    monkeypatch.setattr(
        # Decision I-60 (lot L8-p): the probe client takes the host's perimeter.
        detect,
        "probe_client",
        lambda *_perimeter: httpx.Client(transport=httpx.MockTransport(answer)),
    )
    before = container.config_manager.config.model_dump()
    detected = client.post(
        f"{SETUP}/connect/detect", data={"csrf_token": admin_ui_session, "address": SITE}
    )
    # A route, never a failure (I-36): the expert configuration or the sheet.
    assert detected.status_code == 200
    assert f'action="{SETUP}/connect/source"' not in detected.text
    if route == "expert":
        assert 'href="/admin/ui/setup/backend"' in detected.text
    assert f'href="{SETUP}/support-sheet"' in detected.text
    # A forged next step is refused: detection is the gate.
    forged = client.post(
        f"{SETUP}/connect/source",
        data={"csrf_token": admin_ui_session, "address": SITE, "route": "omeka"},
        follow_redirects=False,
    )
    assert forged.status_code == 422
    assert 'class="error"' in forged.text
    assert container.store.list_import_sources() == []
    assert container.config_manager.config.model_dump() == before
    _assert_clean(detected, forged)


def test_an_omeka_s_outside_the_supported_versions_gets_the_support_sheet(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    omeka.version = "4.0.4"
    response = client.post(
        f"{SETUP}/connect/detect", data={"csrf_token": admin_ui_session, "address": SITE}
    )
    assert response.status_code == 200
    assert f'action="{SETUP}/connect/source"' not in response.text
    sheet = client.get(f"{SETUP}/support-sheet")
    assert "4.0.4" in sheet.text and "4.1, 4.2" in sheet.text
    assert container.store.list_import_sources() == []


def test_an_invalid_address_is_a_plain_message(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    response = client.post(
        f"{SETUP}/connect/detect",
        data={"csrf_token": admin_ui_session, "address": "https://user:secret@omeka.example.org"},
    )
    assert response.status_code == 400
    assert 'class="error"' in response.text
    assert "secret" not in response.text
    assert omeka.requests == []


# ---------------------------------------------------------------------------
# What is never replaced
# ---------------------------------------------------------------------------


def test_a_publication_served_from_a_search_engine_is_never_replaced(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    data = container.config_manager.config.model_dump(mode="python")
    data["publication"]["status"] = "public"
    container.config = AppConfig.model_validate(data)
    before = container.config_manager.config.model_dump()
    page = client.get(f"{SETUP}/connect")
    assert page.status_code == 200
    assert 'name="address"' not in page.text
    assert 'class="error"' in page.text
    refused = client.post(
        f"{SETUP}/connect/source",
        data={"csrf_token": admin_ui_session, "address": SITE, "route": "omeka"},
        follow_redirects=False,
    )
    assert refused.status_code == 409
    assert 'class="error"' in refused.text
    assert container.store.list_import_sources() == []
    assert container.config_manager.config.model_dump() == before


def test_other_sources_are_not_taken_over(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    container.store.add_import_source(label="CSV", kind="csv_file")
    refused = client.post(
        f"{SETUP}/connect/source",
        data={"csrf_token": admin_ui_session, "address": SITE, "route": "omeka"},
        follow_redirects=False,
    )
    assert refused.status_code == 409
    assert client.get(_path(sid, "records")).status_code == 409
    assert len(container.store.list_import_sources()) == 2


# ---------------------------------------------------------------------------
# The whole path
# ---------------------------------------------------------------------------


def test_the_whole_path_publishes_the_approved_fields_only(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    csrf = admin_ui_session
    pages = [client.get(f"{SETUP}/connect")]
    pages.append(client.post(f"{SETUP}/connect/detect", data={"csrf_token": csrf, "address": SITE}))
    sid = _connect(client, csrf, collections=False)

    # Set up: mirror mode, unpublished, Omeka's public API declared as the
    # public scope, nothing displayed and no collection published yet; one
    # source, no copy yet.
    live = container.config_manager.config
    assert live.mirror_mode
    assert live.publication.status == "unpublished"
    assert live.publication.scope.visibility.strategy == "verified_public_surface"
    assert live.publication.fields == {}
    assert live.publication.published_collections() == []
    [src] = container.store.list_import_sources()
    assert (src.id, src.kind, src.url) == (sid, "omeka_s", SITE)
    assert _jobs().repository.for_source(f"source-{sid}") == []

    collections = client.get(_path(sid, "collections"))
    pages.append(collections)
    assert collections.status_code == 200, collections.text
    assert f'value="{listing.ALL_ID}"' in collections.text
    assert "checked" not in collections.text  # nothing preselected (INS-05)
    assert (
        client.post(
            _path(sid, "collections"),
            data={"csrf_token": csrf, "collection": listing.ALL_ID},
            follow_redirects=False,
        ).status_code
        == 303
    )

    fields = client.get(_path(sid, "records"))
    pages.append(fields)
    assert fields.status_code == 200, fields.text
    assert 'name="show" value="title"' in fields.text
    assert 'name="show" value="creators"' in fields.text
    assert "checked" not in fields.text  # nothing approved by default (MAP-02)
    assert "Vue du port" in fields.text  # before/after on real records
    assert "Brouillon" not in fields.text  # a private item is never read

    chosen = _choose(client, csrf, sid, "title", "creators")
    assert chosen.status_code == 303, chosen.text
    assert chosen.headers["location"] == _path(sid, "copy")
    live = container.config_manager.config
    assert live.publication.displays("title") and live.publication.displays("creators")
    assert not live.publication.displays("description")
    assert live.publication.status == "unpublished"

    queued = client.get(_path(sid, "copy"))
    pages.append(queued)
    assert queued.status_code == 200
    assert RUNNING in queued.text
    # Nothing to publish while the copy runs.
    early = _publish(client, csrf, sid, "public")
    assert early.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"

    _run_jobs()
    done = client.get(_path(sid, "copy"))
    pages.append(done)
    assert RUNNING not in done.text
    assert f'href="{_path(sid, "publication")}"' in done.text

    summary = client.get(_path(sid, "publication"))
    pages.append(summary)
    assert summary.status_code == 200
    assert 'value="private" checked' in summary.text  # the safe default (INS-05)
    published = _publish(client, csrf, sid, "public")
    pages.append(published)
    assert published.status_code == 200, published.text
    assert "http://testserver/v1/records/1" in published.text
    assert container.config_manager.config.publication.status == "public"

    # The public API serves the copy, with the approved fields only.
    record = client.get("/v1/records/1")
    assert record.status_code == 200, record.text
    body = record.json()
    assert body["title"] == "Vue du port"
    assert body["creators"] == ["Nadar"]
    assert body.get("description") is None and (body.get("date") or {}).get("display") is None
    assert "Marseille" not in record.text and "1850" not in record.text
    found = client.get("/v1/search", params={"q": "carte"}).json()
    assert [r["id"] for r in found["results"]] == ["2"]
    assert client.get("/v1/records/3").status_code == 404
    pages.append(record)
    pages.append(client.get("/v1/search", params={"q": "port"}))
    _assert_clean(*pages)


def test_nothing_is_shown_before_the_operator_approves_it(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    none = _choose(client, admin_ui_session, sid)
    assert none.status_code == 400
    assert 'class="error"' in none.text
    unknown = _choose(client, admin_ui_session, sid, "rights.uri")
    assert unknown.status_code == 400
    live = container.config_manager.config
    assert live.publication.fields == {}
    assert _jobs().repository.for_source(f"source-{sid}") == []
    # Nothing copied yet: nothing to publish, and the screen says so.
    assert 'name="access"' not in client.get(_path(sid, "publication")).text
    refused = _publish(client, admin_ui_session, sid, "public")
    assert refused.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"


def test_coming_back_resumes_the_same_source(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    assert _choose(client, admin_ui_session, sid, "title").status_code == 303
    assert f'href="{_path(sid, "copy")}"' in client.get(SETUP).text
    assert f'href="{_path(sid, "copy")}"' in client.get(f"{SETUP}/connect").text
    assert _connect(client, admin_ui_session, collections=False) == sid
    page = client.get(_path(sid, "records"))
    # The operator's own approval is kept; it was never a default.
    assert 'name="show" value="title" checked' in page.text
    assert len(container.store.list_import_sources()) == 1


def test_the_pages_speak_french(client: TestClient, admin_ui_session: str, omeka: Omeka) -> None:
    page = client.get(f"{SETUP}/connect", params={"lang": "fr"})
    assert "Adresse de votre collection" in page.text
    sid = _connect(client, admin_ui_session)
    fields = client.get(_path(sid, "records"), params={"lang": "fr"})
    assert "Titre" in fields.text


def test_the_welcome_screen_leads_to_the_source(client: TestClient, admin_ui_session: str) -> None:
    welcome = client.get(SETUP)
    assert f'action="{SETUP}/welcome"' in welcome.text
    started = client.post(
        f"{SETUP}/welcome",
        data={"csrf_token": admin_ui_session, "deployment": "local"},
        follow_redirects=False,
    )
    assert started.status_code == 303
    assert started.headers["location"] == f"{SETUP}/connect"


# ---------------------------------------------------------------------------
# A failed copy
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure", ["source_changed", "unreachable"])
def test_a_failed_copy_is_a_plain_message_and_never_publishes(
    client: TestClient, admin_ui_session: str, omeka: Omeka, failure: str
) -> None:
    sid = _connect(client, admin_ui_session)
    assert _choose(client, admin_ui_session, sid, "title").status_code == 303
    if failure == "source_changed":
        omeka.lie_about_total = True
    else:
        omeka.unreachable = True
    _run_jobs()
    [job] = _jobs().repository.for_source(f"source-{sid}")
    expected = "source_changed" if failure == "source_changed" else "backend_unavailable"
    assert (job.state, job.error_code) == ("failed", expected)

    page = client.get(_path(sid, "copy"))
    assert page.status_code == 200
    assert RUNNING not in page.text
    assert 'class="error"' in page.text
    assert f'action="{_path(sid, "copy")}"' in page.text  # run it again
    assert f'href="{_path(sid, "publication")}"' not in page.text
    refused = _publish(client, admin_ui_session, sid, "public")
    assert refused.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"
    assert client.get("/v1/records/1").status_code == 503
    _assert_clean(page, refused)

    # Run again once the source is back: the copy succeeds.
    omeka.lie_about_total = omeka.unreachable = False
    again = client.post(
        _path(sid, "copy"), data={"csrf_token": admin_ui_session}, follow_redirects=False
    )
    assert again.status_code == 303
    _run_jobs()
    assert f'href="{_path(sid, "publication")}"' in client.get(_path(sid, "copy")).text


def test_an_unreachable_site_at_the_preview_is_a_plain_message(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    omeka.unreachable = True
    page = client.get(_path(sid, "records"))
    assert page.status_code in {502, 503}
    assert 'class="error"' in page.text
    _assert_clean(page)


# ---------------------------------------------------------------------------
# A suspension is lifted from the dashboard only (SEC-05)
# ---------------------------------------------------------------------------


def _published(client: TestClient, csrf: str, access: str = "public") -> int:
    sid = _connect(client, csrf)
    assert _choose(client, csrf, sid, "title").status_code == 303
    _run_jobs()
    response = _publish(client, csrf, sid, access)
    assert response.status_code == 200, response.text
    return sid


def test_the_assistant_never_lifts_a_suspension(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    from app.publication import service

    csrf = admin_ui_session
    sid = _published(client, csrf)
    service.suspend()
    suspended = container.config_manager.config.publication
    assert (suspended.status, suspended.resume_status) == ("suspended", "public")

    # The screens say why, and point to the dashboard's resume action.
    for screen in ("publication", "service"):
        summary = client.get(_path(sid, screen))
        assert summary.status_code == 409
        assert 'class="error"' in summary.text and "dashboard" in summary.text
        assert 'name="access"' not in summary.text
        assert 'href="/admin/ui"' in summary.text
    assert "dashboard" in client.get(f"{SETUP}/connect").text

    # Coming back with the same address and changing the fields keep the
    # suspension; publishing is refused.
    assert _connect(client, csrf, collections=False) == sid
    refused_fields = _choose(client, csrf, sid, "title", "creators")
    assert refused_fields.status_code == 409
    for access in ("public", "private"):
        refused = _publish(client, csrf, sid, access)
        assert refused.status_code == 409
        assert 'class="error"' in refused.text and 'name="access"' not in refused.text
    refused = client.post(_path(sid, "service"), data={"csrf_token": csrf})
    assert refused.status_code == 409
    after = container.config_manager.config.publication
    assert (after.status, after.resume_status) == ("suspended", "public")
    assert client.get("/v1/records/1").status_code == 503

    # The dashboard's resume action lifts it, then the assistant works again.
    service.resume()
    assert container.config_manager.config.publication.status == "public"
    assert 'name="access"' in client.get(_path(sid, "publication")).text


def test_go_live_refuses_a_suspension_directly(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    from app.publication import service

    sid = _published(client, admin_ui_session, "partners")
    service.suspend("level D")
    src = container.store.get_import_source(sid)
    with pytest.raises(AppError) as refused:
        golive.go_live(src, states.load())
    assert (refused.value.code, refused.value.status_code) == ("publication_in_service", 409)
    publication = container.config_manager.config.publication
    assert publication.status == "suspended"
    assert publication.suspension_reason == "level D"


# ---------------------------------------------------------------------------
# The copy: a change of fields while it runs, an activation that failed
# ---------------------------------------------------------------------------


def test_changing_the_fields_while_the_copy_runs_copies_again(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    csrf = admin_ui_session
    sid = _connect(client, csrf)
    assert _choose(client, csrf, sid, "title").status_code == 303
    [first] = _jobs().repository.for_source(f"source-{sid}")

    # While the copy reads the site, the operator shows one more field.
    handler = omeka.handler
    changed: list[httpx.Response] = []

    def during_copy(request: httpx.Request) -> httpx.Response:
        if (
            not changed
            and request.url.path == "/omeka/api/items"
            and _jobs().repository.get(first.id).state == "running"
        ):
            omeka.handler = handler  # the choice samples the site again
            changed.append(_choose(client, csrf, sid, "title", "description"))
        return handler(request)

    omeka.handler = during_copy  # type: ignore[method-assign]
    _run_jobs()
    assert [r.status_code for r in changed] == [303]
    # The copy built with the old choice stopped; it is no failure of the
    # operator's: a fresh copy follows, and the page never says "failed".
    assert _jobs().repository.get(first.id).error_code == "projection_changed"
    page = client.get(_path(sid, "copy"))
    assert 'class="error"' not in page.text
    assert RUNNING in page.text
    jobs = _jobs().repository.for_source(f"source-{sid}")
    assert len(jobs) == 2 and jobs[0].state == "queued"
    # Refreshing the page queues nothing more.
    client.get(_path(sid, "copy"))
    assert len(_jobs().repository.for_source(f"source-{sid}")) == 2

    _run_jobs()
    done = client.get(_path(sid, "copy"))
    assert f'href="{_path(sid, "publication")}"' in done.text
    assert _publish(client, csrf, sid, "public").status_code == 200
    assert client.get("/v1/records/1").json()["description"] == "Une vue du port de Marseille"


def test_a_cancelled_copy_is_not_restarted_on_its_own(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    assert _choose(client, admin_ui_session, sid, "title").status_code == 303
    [job] = _jobs().repository.for_source(f"source-{sid}")
    _jobs().cancel(job.id)
    page = client.get(_path(sid, "copy"))
    assert 'class="error"' in page.text
    assert f'action="{_path(sid, "copy")}"' in page.text
    assert len(_jobs().repository.for_source(f"source-{sid}")) == 1


def test_a_copy_that_could_not_be_put_in_service_is_not_shown_running(
    client: TestClient, admin_ui_session: str, omeka: Omeka, monkeypatch: pytest.MonkeyPatch
) -> None:
    csrf = admin_ui_session
    sid = _connect(client, csrf)
    assert _choose(client, csrf, sid, "title").status_code == 303

    def refuse(self: MirrorSyncTask, ctx: Any) -> None:
        raise AppError("mirror_unavailable", "disk full", status_code=503)

    monkeypatch.setattr(MirrorSyncTask, "activate", refuse)
    _run_jobs()
    [job] = _jobs().repository.for_source(f"source-{sid}")
    assert job.state == "ready"  # the executor keeps it for another activation

    page = client.get(_path(sid, "copy"))
    assert page.status_code == 200
    assert RUNNING not in page.text
    assert 'class="error"' in page.text
    assert f'action="{_path(sid, "copy")}"' in page.text
    assert f'href="{_path(sid, "publication")}"' not in page.text
    _assert_clean(page)

    # Running the copy again sets the stuck one aside and starts afresh.
    monkeypatch.undo()
    again = client.post(_path(sid, "copy"), data={"csrf_token": csrf}, follow_redirects=False)
    assert again.status_code == 303
    assert _jobs().repository.get(job.id).state == "cancelled"
    _run_jobs()
    assert f'href="{_path(sid, "publication")}"' in client.get(_path(sid, "copy")).text


# ---------------------------------------------------------------------------
# A refused choice does not read the site again
# ---------------------------------------------------------------------------


def _item_reads(omeka: Omeka) -> int:
    return sum(1 for url in omeka.requests if "/api/items" in url)


def test_a_refused_choice_reads_the_site_once(
    client: TestClient,
    admin_ui_session: str,
    omeka: Omeka,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.mapping import service as mapping_service

    sid = _connect(client, admin_ui_session)
    start = _item_reads(omeka)
    assert client.get(_path(sid, "records")).status_code == 200
    one_sample = _item_reads(omeka) - start
    assert one_sample > 0

    # A field the site does not offer: refused from the proposal just read.
    start = _item_reads(omeka)
    unknown = _choose(client, admin_ui_session, sid, "rights.uri")
    assert unknown.status_code == 400
    assert 'name="show" value="title"' in unknown.text
    assert _item_reads(omeka) - start == one_sample

    # A refusal from the mapping: the page shows the same proposal again.
    def refuse(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AppError("mapping_invalid", "no", status_code=400)

    monkeypatch.setattr(mapping_service, "apply_mapping", refuse)
    start = _item_reads(omeka)
    refused = _choose(client, admin_ui_session, sid, "title")
    assert refused.status_code == 400
    assert 'class="error"' in refused.text and 'name="show" value="title"' in refused.text
    assert _item_reads(omeka) - start == one_sample
    assert container.config_manager.config.publication.fields == {}

    # The site unreachable: a plain message and a way back, no second try.
    omeka.unreachable = True
    start = len(omeka.requests)
    down = _choose(client, admin_ui_session, sid, "title")
    assert down.status_code in {502, 503}
    assert 'class="error"' in down.text
    assert f'href="{_path(sid, "records")}"' in down.text
    assert len(omeka.requests) - start == 1
    _assert_clean(unknown, refused, down)


# ---------------------------------------------------------------------------
# Detection: one budget for every address tried
# ---------------------------------------------------------------------------


def test_detection_spends_one_budget_across_the_addresses_tried(
    omeka: Omeka, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = f"{SITE}/s/expo"
    assert detect.candidate_addresses(site) == [f"{SITE}/s/expo", SITE]
    found = detect.find_source(site, omeka.client)
    assert (found.route, found.address) == ("omeka", SITE)
    assert len(omeka.requests) <= 16

    # Fewer requests allowed than two addresses need: never more are sent.
    monkeypatch.setenv("SILENE_DISCOVERY_MAX_REQUESTS", "6")
    omeka.requests.clear()
    detect.find_source(site, omeka.client)
    assert len(omeka.requests) <= 6

    # The time budget is shared too: once spent, no other address is tried.
    monkeypatch.delenv("SILENE_DISCOVERY_MAX_REQUESTS")
    now = [0.0]
    sent: list[str] = []

    def slow(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        now[0] += 11.0  # past the 10 s budget at the first answer
        return httpx.Response(404, text="Not found")

    found = detect.find_source(
        site,
        lambda: httpx.Client(transport=httpx.MockTransport(slow)),
        clock=lambda: now[0],
    )
    assert found.route == "sheet"
    assert sent and all(url.startswith(f"{SITE}/s/expo") for url in sent)
