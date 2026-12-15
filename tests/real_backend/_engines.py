"""Per-engine test harness of the real-backend suites (lot L2-S-a).

Silene never writes to an engine it reads (decisions D-1, D-2): the test
fixtures create, fill, change and delete their disposable indices or
cores themselves, through this harness. The suites stay engine-neutral:
they call :func:`harness` and describe documents the Elasticsearch way
(nested objects, ``YYYY-MM-DD`` dates, offsets); the Solr harness turns
them into what a Solr indexer would send.

Environment (see ``test_real_backend.py``):

- ``SILENE_IT_BACKEND_URL``: the engine (Solr: the server URL, without
  ``/solr``, as in ``backend.url``).
- ``SILENE_IT_BACKEND_TYPE``: ``elasticsearch`` (default), ``opensearch``
  or ``solr``.
- ``SILENE_IT_SOLR_CONFIGSET``: the configset the test cores are created
  from (default ``silene-it``, shipped in ``tests/real_backend/solr``);
  it must be installed in the Solr home's ``configsets`` directory.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx
import pytest

from tests._seed import seed

BACKEND_URL = (os.getenv("SILENE_IT_BACKEND_URL") or os.getenv("SILENE_IT_ES_URL") or "").rstrip(
    "/"
)
BACKEND_TYPE = os.getenv("SILENE_IT_BACKEND_TYPE", "elasticsearch")
SOLR_CONFIGSET = os.getenv("SILENE_IT_SOLR_CONFIGSET", "silene-it")
SEARCH_ENGINES = ("elasticsearch", "opensearch")


def only_on(*engines: str, reason: str) -> pytest.MarkDecorator:
    """Mark a test that exercises a behaviour only ``engines`` have."""
    return pytest.mark.skipif(
        BACKEND_TYPE not in engines,
        reason=f"{'/'.join(engines)} only: {reason}",
    )


def pending_on_solr(reason: str) -> pytest.MarkDecorator:
    """A contract Solr meets in a later sub-lot: a strict expected failure."""
    return pytest.mark.xfail(BACKEND_TYPE == "solr", reason=reason, strict=True)


def disposable_name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


class Harness(Protocol):
    def create(self, name: str, mapping: dict[str, Any]) -> None:
        """An empty index or core (Elasticsearch: with ``mapping``)."""
        ...

    def seed(self, name: str, docs: list[dict[str, Any]]) -> None:
        """Index ``docs`` under their ``id``, then make them visible."""
        ...

    def put(self, name: str, doc_id: str, doc: dict[str, Any]) -> None:
        """Index ``doc`` under ``doc_id`` (not yet visible: :meth:`refresh`)."""
        ...

    def refresh(self, name: str) -> None: ...

    def update(self, name: str, doc_id: str, changes: dict[str, Any]) -> None:
        """Change some fields of one document and make it visible."""
        ...

    def delete(self, name: str) -> None: ...

    def query_count(self, name: str) -> int:
        """Searches the engine served on ``name`` so far."""
        ...


class SearchEngineHarness:
    """Elasticsearch and OpenSearch: index APIs."""

    def __init__(self, url: str) -> None:
        self.url = url

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.url, timeout=120)

    def create(self, name: str, mapping: dict[str, Any]) -> None:
        with self._client() as es:
            es.put(f"/{name}", json=mapping).raise_for_status()

    def seed(self, name: str, docs: list[dict[str, Any]]) -> None:
        with self._client() as es:
            for start in range(0, len(docs), 5_000):
                seed(es, name, docs[start : start + 5_000])

    def put(self, name: str, doc_id: str, doc: dict[str, Any]) -> None:
        with self._client() as es:
            es.put(f"/{name}/_doc/{doc_id}", json=doc).raise_for_status()

    def refresh(self, name: str) -> None:
        with self._client() as es:
            es.post(f"/{name}/_refresh").raise_for_status()

    def update(self, name: str, doc_id: str, changes: dict[str, Any]) -> None:
        with self._client() as es:
            es.post(
                f"/{name}/_update/{doc_id}", params={"refresh": "true"}, json={"doc": changes}
            ).raise_for_status()

    def delete(self, name: str) -> None:
        with self._client() as es:
            es.delete(f"/{name}")

    def query_count(self, name: str) -> int:
        with self._client() as es:
            stats = es.get(f"/{name}/_stats/search").json()
        return int(stats["indices"][name]["total"]["search"]["query_total"])


# Date fields of the shipped Solr schema: Solr takes full UTC instants.
_SOLR_DATE_FIELDS = frozenset({"date.start", "date.end", "modified"})
_DAY_RE = re.compile(r"^-?\d{4}-\d{2}-\d{2}$")


def _solr_date(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    if _DAY_RE.match(value):
        return f"{value}T00:00:00Z"
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def solr_document(doc: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """``doc`` as a Solr indexer sends it: nested objects flattened, UTC dates."""
    out: dict[str, Any] = {}
    for key, value in doc.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(solr_document(value, prefix=f"{name}."))
        elif name in _SOLR_DATE_FIELDS:
            out[name] = _solr_date(value)
        else:
            out[name] = value
    return out


class SolrHarness:
    """Solr standalone: Core Admin and update APIs, explicit commits."""

    def __init__(self, url: str) -> None:
        self.url = f"{url}/solr"

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.url, timeout=120)

    def _mode(self, solr: httpx.Client) -> str:
        info = solr.get("/admin/info/system", params={"wt": "json"})
        info.raise_for_status()
        return str(info.json().get("mode"))

    def create(self, name: str, mapping: dict[str, Any]) -> None:
        # ``mapping`` is Elasticsearch's: the configset's static schema
        # declares the union of the suites' fields instead.
        del mapping
        with self._client() as solr:
            if self._mode(solr) != "std":
                pytest.fail("the Solr harness needs a standalone Solr (bin/solr --user-managed)")
            response = solr.get(
                "/admin/cores",
                params={
                    "action": "CREATE",
                    "name": name,
                    "instanceDir": name,
                    "configSet": SOLR_CONFIGSET,
                    "wt": "json",
                },
            )
            assert response.status_code == 200, response.text[:500]

    def _post(self, name: str, docs: list[dict[str, Any]], *, commit: bool) -> None:
        with self._client() as solr:
            response = solr.post(
                f"/{name}/update",
                params={"commit": "true" if commit else "false", "wt": "json"},
                content=json.dumps(docs),
                headers={"content-type": "application/json"},
            )
            assert response.status_code == 200, response.text[:500]

    def seed(self, name: str, docs: list[dict[str, Any]]) -> None:
        for doc in docs:
            if doc.get("id") in (None, ""):
                pytest.fail("a Solr document needs its uniqueKey (id)")
        for start in range(0, len(docs), 5_000):
            batch = [solr_document(d) for d in docs[start : start + 5_000]]
            self._post(name, batch, commit=False)
        self.refresh(name)

    def put(self, name: str, doc_id: str, doc: dict[str, Any]) -> None:
        if doc.get("id") not in (None, doc_id):
            pytest.fail("Solr indexes a document under its uniqueKey (id) only")
        self._post(name, [solr_document({**doc, "id": doc_id})], commit=False)

    def refresh(self, name: str) -> None:
        self._post(name, [], commit=True)

    def update(self, name: str, doc_id: str, changes: dict[str, Any]) -> None:
        atomic = {key: {"set": value} for key, value in solr_document(changes).items()}
        self._post(name, [{"id": doc_id, **atomic}], commit=True)

    def delete(self, name: str) -> None:
        with self._client() as solr:
            solr.get(
                "/admin/cores",
                params={
                    "action": "UNLOAD",
                    "core": name,
                    "deleteInstanceDir": "true",
                    "wt": "json",
                },
            )

    def query_count(self, name: str) -> int:
        """``/select`` requests served by the core (9.x JSON, 10.x Prometheus metrics)."""
        with self._client() as solr:
            response = solr.get(
                "/admin/metrics",
                params={"group": "core", "prefix": "QUERY./select.requests", "wt": "json"},
            )
            if response.status_code == 200 and "json" in response.headers.get("content-type", ""):
                core = response.json()["metrics"].get(f"solr.core.{name}", {})
                return int(core.get("QUERY./select.requests", 0))
            text = solr.get("/admin/metrics").text
        total = 0.0
        for line in text.splitlines():
            if (
                line.startswith("solr_core_requests_total{")
                and f'core="{name}"' in line
                and 'handler="/select"' in line
            ):
                total += float(line.rsplit(" ", 1)[1])
        return int(total)


def harness() -> Harness:
    if BACKEND_TYPE == "solr":
        return SolrHarness(BACKEND_URL)
    return SearchEngineHarness(BACKEND_URL)


@contextlib.contextmanager
def disposable(prefix: str, mapping: dict[str, Any], docs: list[dict[str, Any]]) -> Iterator[str]:
    """A new index or core holding ``docs``, deleted afterwards."""
    engine = harness()
    name = disposable_name(prefix)
    engine.create(name, mapping)
    try:
        engine.seed(name, docs)
        yield name
    finally:
        engine.delete(name)
