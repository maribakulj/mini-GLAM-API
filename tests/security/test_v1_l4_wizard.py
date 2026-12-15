"""Lot L4-d: the simple Omeka S assistant (spec V1 §5, MAP-02, I-15).

Address → detection → information to show → copy → publication, in the
admin web UI:

* every step needs a signed-in operator, and every POST its CSRF token;
* an address that does not answer as Omeka S is refused, with nothing
  created and the configuration unchanged (no fallback to another kind);
* a live publication read from a search engine is never replaced;
* nothing is shown before the operator approves it (MAP-02);
* the happy path ends with the public API serving the approved fields
  only, from Silene's own store (``backend.type: mirror``);
* a failed copy shows a plain message and never publishes;
* no private Omeka value, and no ``SILENECANARY`` marker, reaches a page.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.admin_ui import omeka_wizard
from app.config.models import AppConfig
from app.dependencies import container
from app.jobs.executor import JobExecutor, JobRepository
from app.mapping import sample as sampling
from app.sync.task import MirrorSyncTask

SITE = "https://omeka.example.org/omeka"
CANARY = "SILENECANARY0123456789ab"
PREFIX = "/admin/ui/setup/omeka"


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


def _unpublished() -> None:
    """A fresh install: nothing published, the engine settings untouched."""
    data = container.config_manager.config.model_dump(mode="python")
    data["publication"]["status"] = "unpublished"
    container.config = AppConfig.model_validate(data)


@pytest.fixture
def omeka(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Omeka]:
    """A fake Omeka S behind detection, sampling and the copy job."""
    source = Omeka(_items())
    monkeypatch.setenv("SILENE_MIRROR_DB_PATH", str(tmp_path / "mirror.sqlite3"))
    monkeypatch.setattr(omeka_wizard, "probe_client", source.client)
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


def _connect(client: TestClient, csrf: str) -> int:
    response = client.post(
        f"{PREFIX}/connect",
        data={"csrf_token": csrf, "address": SITE},
        follow_redirects=False,
    )
    assert response.status_code == 303, response.text
    found = re.fullmatch(rf"{PREFIX}/(\d+)/fields", response.headers["location"])
    assert found is not None, response.headers["location"]
    return int(found.group(1))


def _choose(client: TestClient, csrf: str, sid: int, *fields: str) -> httpx.Response:
    return client.post(
        f"{PREFIX}/{sid}/fields",
        data={"csrf_token": csrf, "show": list(fields)},
        follow_redirects=False,
    )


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
        ("get", PREFIX),
        ("post", f"{PREFIX}/detect"),
        ("post", f"{PREFIX}/connect"),
        ("get", f"{PREFIX}/1/fields"),
        ("post", f"{PREFIX}/1/fields"),
        ("get", f"{PREFIX}/1/copy"),
        ("post", f"{PREFIX}/1/copy"),
        ("get", f"{PREFIX}/1/publish"),
        ("post", f"{PREFIX}/1/publish"),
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
    for path in ("detect", "connect", "1/fields", "1/copy", "1/publish"):
        response = client.post(f"{PREFIX}/{path}", data={"address": SITE, "show": "title"})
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
    page = client.get(PREFIX)
    assert page.status_code == 200
    assert 'name="address"' in page.text
    found = client.post(f"{PREFIX}/detect", data={"csrf_token": admin_ui_session, "address": SITE})
    assert found.status_code == 200, found.text
    assert "4.2.1" in found.text
    assert f'action="{PREFIX}/connect"' in found.text
    # The ``/api`` address the operator may copy is the same installation.
    via_api = client.post(
        f"{PREFIX}/detect", data={"csrf_token": admin_ui_session, "address": SITE + "/api"}
    )
    assert via_api.status_code == 200
    assert f'value="{SITE}"' in via_api.text
    # Detection read the anonymous API and wrote nothing.
    assert container.store.list_import_sources() == []
    assert not container.config_manager.config.mirror_mode


@pytest.mark.parametrize(
    "answer",
    [
        _search_engine,
        lambda request: httpx.Response(404, text="Not found"),
        lambda request: httpx.Response(401, text="Login"),
    ],
    ids=["search-engine", "nothing", "password"],
)
def test_an_address_that_is_not_omeka_s_is_refused(
    client: TestClient,
    admin_ui_session: str,
    omeka: Omeka,
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[[httpx.Request], httpx.Response],
) -> None:
    monkeypatch.setattr(
        omeka_wizard,
        "probe_client",
        lambda: httpx.Client(transport=httpx.MockTransport(answer)),
    )
    before = container.config_manager.config.model_dump()
    detected = client.post(
        f"{PREFIX}/detect", data={"csrf_token": admin_ui_session, "address": SITE}
    )
    assert detected.status_code == 422
    assert f'action="{PREFIX}/connect"' not in detected.text
    assert 'class="error"' in detected.text
    # A forged next step is refused the same way: detection is the gate.
    forged = client.post(
        f"{PREFIX}/connect",
        data={"csrf_token": admin_ui_session, "address": SITE},
        follow_redirects=False,
    )
    assert forged.status_code == 422
    assert container.store.list_import_sources() == []
    assert container.config_manager.config.model_dump() == before
    _assert_clean(detected, forged)


def test_an_omeka_s_outside_the_supported_versions_is_refused(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    omeka.version = "4.0.4"
    response = client.post(
        f"{PREFIX}/detect", data={"csrf_token": admin_ui_session, "address": SITE}
    )
    assert response.status_code == 422
    assert "4.0.4" in response.text and "4.1, 4.2" in response.text
    assert f'action="{PREFIX}/connect"' not in response.text
    assert container.store.list_import_sources() == []


def test_an_invalid_address_is_a_plain_message(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    response = client.post(
        f"{PREFIX}/detect",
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
    page = client.get(PREFIX)
    assert page.status_code == 200
    assert 'name="address"' not in page.text
    assert 'class="error"' in page.text
    refused = client.post(
        f"{PREFIX}/connect",
        data={"csrf_token": admin_ui_session, "address": SITE},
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
        f"{PREFIX}/connect",
        data={"csrf_token": admin_ui_session, "address": SITE},
        follow_redirects=False,
    )
    assert refused.status_code == 409
    assert client.get(f"{PREFIX}/{sid}/fields").status_code == 409
    assert len(container.store.list_import_sources()) == 2


# ---------------------------------------------------------------------------
# The whole path
# ---------------------------------------------------------------------------


def test_the_whole_path_publishes_the_approved_fields_only(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    csrf = admin_ui_session
    pages = [client.get(PREFIX)]
    pages.append(client.post(f"{PREFIX}/detect", data={"csrf_token": csrf, "address": SITE}))
    sid = _connect(client, csrf)

    # Set up: mirror mode, unpublished, Omeka's public API declared as the
    # public scope, nothing displayed yet; one source, no copy yet.
    live = container.config_manager.config
    assert live.mirror_mode
    assert live.publication.status == "unpublished"
    assert live.publication.scope.visibility.strategy == "verified_public_surface"
    assert live.publication.fields == {}
    [src] = container.store.list_import_sources()
    assert (src.id, src.kind, src.url) == (sid, "omeka_s", SITE)
    assert _jobs().repository.for_source(f"source-{sid}") == []

    fields = client.get(f"{PREFIX}/{sid}/fields")
    pages.append(fields)
    assert fields.status_code == 200, fields.text
    assert 'name="show" value="title"' in fields.text
    assert 'name="show" value="creators"' in fields.text
    assert "checked" not in fields.text  # nothing approved by default (MAP-02)
    assert "Vue du port" in fields.text  # before/after on real records
    assert "Brouillon" not in fields.text  # a private item is never read

    chosen = _choose(client, csrf, sid, "title", "creators")
    assert chosen.status_code == 303, chosen.text
    assert chosen.headers["location"] == f"{PREFIX}/{sid}/copy"
    live = container.config_manager.config
    assert live.publication.displays("title") and live.publication.displays("creators")
    assert not live.publication.displays("description")
    assert live.publication.status == "unpublished"

    queued = client.get(f"{PREFIX}/{sid}/copy")
    pages.append(queued)
    assert queued.status_code == 200
    assert 'http-equiv="refresh"' in queued.text
    # Nothing to publish while the copy runs.
    early = client.post(
        f"{PREFIX}/{sid}/publish",
        data={"csrf_token": csrf, "access": "public"},
        follow_redirects=False,
    )
    assert early.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"

    _run_jobs()
    done = client.get(f"{PREFIX}/{sid}/copy")
    pages.append(done)
    assert 'http-equiv="refresh"' not in done.text
    assert f'href="{PREFIX}/{sid}/publish"' in done.text

    summary = client.get(f"{PREFIX}/{sid}/publish")
    pages.append(summary)
    assert summary.status_code == 200
    assert 'value="private" checked' in summary.text  # the safe default (INS-05)
    published = client.post(
        f"{PREFIX}/{sid}/publish", data={"csrf_token": csrf, "access": "public"}
    )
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
    # Nothing copied yet: nothing to publish, and the step says so.
    assert client.get(f"{PREFIX}/{sid}/publish", follow_redirects=False).status_code == 303
    refused = client.post(
        f"{PREFIX}/{sid}/publish",
        data={"csrf_token": admin_ui_session, "access": "public"},
        follow_redirects=False,
    )
    assert refused.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"


def test_coming_back_resumes_the_same_source(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    assert _choose(client, admin_ui_session, sid, "title").status_code == 303
    assert f'href="{PREFIX}/{sid}/copy"' in client.get(PREFIX).text
    assert _connect(client, admin_ui_session) == sid
    page = client.get(f"{PREFIX}/{sid}/fields")
    # The operator's own approval is kept; it was never a default.
    assert 'name="show" value="title" checked' in page.text
    assert len(container.store.list_import_sources()) == 1


def test_the_pages_speak_french(client: TestClient, admin_ui_session: str, omeka: Omeka) -> None:
    page = client.get(PREFIX, params={"lang": "fr"})
    assert "Adresse de votre site Omeka S" in page.text
    sid = _connect(client, admin_ui_session)
    fields = client.get(f"{PREFIX}/{sid}/fields", params={"lang": "fr"})
    assert "Titre" in fields.text


def test_the_setup_landing_links_the_omeka_path(client: TestClient, admin_ui_session: str) -> None:
    assert f'href="{PREFIX}"' in client.get("/admin/ui/setup").text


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

    page = client.get(f"{PREFIX}/{sid}/copy")
    assert page.status_code == 200
    assert 'http-equiv="refresh"' not in page.text
    assert 'class="error"' in page.text
    assert f'action="{PREFIX}/{sid}/copy"' in page.text  # run it again
    assert f'href="{PREFIX}/{sid}/publish"' not in page.text
    refused = client.post(
        f"{PREFIX}/{sid}/publish",
        data={"csrf_token": admin_ui_session, "access": "public"},
        follow_redirects=False,
    )
    assert refused.status_code == 409
    assert container.config_manager.config.publication.status == "unpublished"
    assert client.get("/v1/records/1").status_code == 503
    _assert_clean(page, refused)

    # Run again once the source is back: the copy succeeds.
    omeka.lie_about_total = omeka.unreachable = False
    again = client.post(
        f"{PREFIX}/{sid}/copy", data={"csrf_token": admin_ui_session}, follow_redirects=False
    )
    assert again.status_code == 303
    _run_jobs()
    assert f'href="{PREFIX}/{sid}/publish"' in client.get(f"{PREFIX}/{sid}/copy").text


def test_an_unreachable_site_at_the_preview_is_a_plain_message(
    client: TestClient, admin_ui_session: str, omeka: Omeka
) -> None:
    sid = _connect(client, admin_ui_session)
    omeka.unreachable = True
    page = client.get(f"{PREFIX}/{sid}/fields")
    assert page.status_code in {502, 503}
    assert 'class="error"' in page.text
    _assert_clean(page)
