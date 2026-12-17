# Adding a search backend

Silene treats the backend as a pluggable read-only index. Every consumer
route talks to the search store through :class:`app.adapters.base.BackendAdapter`,
a runtime-checkable :class:`typing.Protocol`. Adding support for a new
backend (Meilisearch, Typesense, a custom REST API) means
implementing that Protocol and registering a branch in the factory.

## 1) Understand the contract

Read `app/connectors/contracts.py` and `app/adapters/base.py` (lot L2,
spec V1 §3). The contracts are typed; routes never see an engine's wire
format:

- `ReadAdapter`: `search(AuthorizedQuery) -> SearchPage` (documents, total,
  whether the total is exact, facets), `get_record(id, scope)`,
  `get_facets`, `suggest`, and `capabilities() -> Capabilities`, measured
  on the source (depth limit, exact totals, deletions, visibility
  mechanism). A capability the source lacks is declared, never faked.
- `HarvestAdapter`: `begin(scope, SyncWindow, ...) -> HarvestSession`, then
  `next(session, checkpoint) -> HarvestPage`; each item carries its
  document, datestamp and an opaque checkpoint to resume after it.
- `BackendAdapter` adds the administration probes (`detect`, `health`,
  `ready`, `scan_fields`, `field_caps`, `alias_layout` (DP-10), `translate_query`).
- Direct engines are **read-only**: there is no write method (decision
  D-2). Only Silene's own store implements `OwnedIndexWriter`.

Errors: raise `app.connectors.errors.ConnectorError(kind, message)` with
one of the seven kinds (`access_denied`, `unsupported`, `unavailable`,
`invalid_configuration`, `invalid_data`, `quota`,
`security_undetermined`). The kind fixes the public code and status; a
code foreign to the kind is refused. Record the
`silene_backend_errors_total{error_code=...}` counter as the
Elasticsearch adapter does.

Every connector also gets a **registry profile**:
`app/connectors/registry/profiles/<id>.yaml`, validated by
`RegistryEntry` (closed, justified version ranges; tested versions with
date, CI job and dataset). Regenerate the public page with
`python -m app.connectors.registry`; a test fails when
`docs/compatibility.md` is out of date.

## 2) Implement the adapter

Create a module under `app/adapters/<name>/adapter.py`. Two patterns:

**Fork-and-extend** (same REST surface with tweaks). The `OpenSearchAdapter`
subclasses `ElasticsearchAdapter` and only sets `_PRODUCT`, the version
floor and `_is_expected_distribution()` (which `detect()` uses to refuse
the other distribution). Total diff: ~20 lines.

**From scratch** (different REST surface). Subclass
`app.adapters.http_engine.HttpEngineAdapter`, which holds the retry loop,
the `httpx.Client` with `follow_redirects=False`, the authentication
headers, the `X-Opaque-Id` propagation and the client lease, and write
the requests and their translation. `SolrAdapter` (`app/adapters/solr/`)
is the example: its query syntax and escaping live in `syntax.py`, its
schema reading in `schema.py`. Take `retry_backoff_*` +
`retry_deadline_seconds` parameters so the operator can tune them via
`backend.*` config, and `max_concurrent_requests`, `failure_threshold`
and `open_seconds` (decision I-53): every call through
`HttpEngineAdapter._request` then holds a place of the ceiling and goes
through the circuit breaker.

Either way, the adapter instance must expose a `client` attribute (the
`httpx.Client`) so `Container.reload()` can close the old client when
configuration changes — see `app/dependencies.py`.

## 3) Register it in the factory

`app/adapters/factory.py` dispatches on `backend.type`. Add a branch:

```python
if backend.type == "mynew":
    return MyNewAdapter(backend.url, backend.index, **kwargs)
```

And extend the `BackendType` Literal in `app/config/models.py`:

```python
BackendType = Literal["elasticsearch", "opensearch", "solr", "mirror", "mynew"]
```

The Pydantic validator will now accept `type: mynew` in operator configs
and reject anything else with a clear 400.

## 4) Ship tests

Every new backend must ship:

- **Protocol conformance**:

  ```python
  from app.adapters.base import BackendAdapter
  adapter = MyNewAdapter("http://x", "idx")
  assert isinstance(adapter, BackendAdapter)
  ```

- **Unit tests** behind `httpx.MockTransport`: at minimum `detect()`,
  `search()`, `get_record()`, `get_facets()`, `capabilities()`, and one
  failure case per error kind the adapter can produce. Follow the
  pattern in `tests/security/test_v1_l2_contracts.py`.
- **Real-engine tests** in `tests/real_backend`, run in the CI matrix for
  every version the registry calls qualified. The suite is engine-neutral:
  add a `Harness` for your engine in `tests/real_backend/_engines.py`
  (create, seed and drop a test index: the test writes, never Silene),
  and mark a test that cannot apply with `only_on(..., reason=...)`.

- **Factory wiring**: a test that `build_adapter` returns your class
  when `backend.type == "mynew"`.

## 5) Documentation

Update `README.md` to mention the new backend in the supported list.
If the operator experience differs (e.g. different auth flow, optional
headers) add a note to `INSTALL.md` and — if it affects observability —
to `ops/RUNBOOK.md`.

## Out of scope for a new backend

- The HTTP layer (FastAPI routes, CORS, rate limiter, middleware) is
  backend-agnostic. Don't touch it.
- The schema mapper (`app/mappers/schema_mapper.py`) already handles
  any document shape via the `MappingMode` dispatch dict. Add a new
  mapping mode there, not in the adapter.
- Admin UI, CSV export, OpenAPI contract: stable, no per-backend changes.

If you find yourself wanting to extend any of the above for a specific
backend, it's a sign the Protocol is leaking — talk to the maintainers
before landing the change.
