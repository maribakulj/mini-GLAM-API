"""Elasticsearch adapter.

Wraps an ``httpx.Client`` (with ``follow_redirects=False`` to block SSRF via
backend redirects) and centralizes retry + typed-error behavior: transient
httpx failures and 5xx responses are retried with exponential backoff, and
exhaustion surfaces as :class:`AppError` (``backend_unavailable``, 503).
``translate_query`` builds the ES DSL in a single pass so ``search()`` and
``get_facets()`` never round-trip twice for the same call. Minor version
gating blocks Elasticsearch < 7.
"""

from __future__ import annotations

import random
import threading
import time
from typing import TYPE_CHECKING, Any

import httpx
import structlog

from app.adapters.base import AliasLayout
from app.config.models import (
    AppConfig,
    QueryFieldsConfig,
    check_backend_url,
    check_index_name,
)
from app.connectors.contracts import (
    Capabilities,
    Checkpoint,
    Document,
    FacetCounts,
    HarvestItem,
    HarvestPage,
    HarvestSession,
    SearchPage,
    SyncWindow,
)
from app.connectors.errors import ConnectorError
from app.errors import AppError
from app.logging import get_logger
from app.mappers.schema_mapper import source_value
from app.metrics import backend_errors
from app.publication.scope import (
    AuthorizedQuery,
    AuthorizedSuggestion,
    PublicationScope,
    compile_scope,
)

if TYPE_CHECKING:  # pragma: no cover
    from app.config.models import BackendAuthConfig

logger = get_logger("silene.adapter.es")


def hit_document(hit: dict[str, Any]) -> Document:
    """The document a hit carries, with its ``_id`` (R2.15).

    Only adapters read ``_source``: an index whose identifier exists only
    in ``_id`` still maps (the mapper falls back to ``_id``).
    """
    source = hit.get("_source") if isinstance(hit, dict) else None
    document = dict(source) if isinstance(source, dict) else {}
    hit_id = hit.get("_id") if isinstance(hit, dict) else None
    if hit_id is not None:
        document.setdefault("_id", hit_id)
    return document


def _hits(payload: Any) -> list[dict[str, Any]]:
    block = payload.get("hits") if isinstance(payload, dict) else None
    hits = block.get("hits") if isinstance(block, dict) else None
    return [h for h in hits or [] if isinstance(h, dict)]


def _total(payload: Any, default: int) -> tuple[int, bool]:
    """``(total, exact)`` of a search response."""
    block = payload.get("hits") if isinstance(payload, dict) else None
    raw = block.get("total") if isinstance(block, dict) else None
    if isinstance(raw, dict):
        return int(raw.get("value", default) or 0), raw.get("relation", "eq") == "eq"
    if isinstance(raw, int):
        return raw, True
    return default, True


def _default_search_fields() -> list[str]:
    return AppConfig().effective_search_fields()


def _dotted_get(source: Any, path: str) -> Any:
    current = source
    for part in path.split("."):
        if not isinstance(current, dict):
            return None
        current = current.get(part)
    return current


def _current_request_id() -> str | None:
    """Return the current request_id bound in the structlog contextvars, if any.

    The audit middleware binds ``request_id`` per request; adapter callers
    inside the same thread can surface it to the backend as ``X-Opaque-Id``
    without threading the value through every call site.
    """
    ctx = structlog.contextvars.get_contextvars()
    rid = ctx.get("request_id")
    return rid if isinstance(rid, str) and rid else None


def _tracing_headers() -> dict[str, str]:
    """Build the outgoing header dict for a backend call.

    Elasticsearch honors ``X-Opaque-Id`` natively: it is echoed in slow logs
    and task-management APIs, which lets operators correlate a Silene request
    with its downstream ES work.
    """
    rid = _current_request_id()
    return {"X-Opaque-Id": rid} if rid else {}


def _record_backend_error(error_code: str) -> None:
    backend_errors.labels(error_code=error_code).inc()


def _parse_major_version(version: str) -> int | None:
    if not version:
        return None
    head = version.split(".", 1)[0]
    try:
        return int(head)
    except ValueError:
        return None


_TRANSIENT_HTTP_EXCEPTIONS: tuple[type[BaseException], ...] = (
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.WriteError,
)


# Default caps on the retry loop. With retry_backoff_seconds=0.2 and
# max_retries=2, uncapped exponential would peak at 0.8 s. With higher
# retries these constants keep the worst case bounded.
_DEFAULT_RETRY_CAP_SECONDS = 5.0
_DEFAULT_RETRY_DEADLINE_SECONDS = 30.0
_JITTER_RATIO = 0.25  # ±25% of the nominal sleep


def _build_auth_headers_and_basic(
    auth_config: BackendAuthConfig | None,
) -> tuple[dict[str, str], tuple[str, str] | None]:
    """Resolve a :class:`BackendAuthConfig` into httpx-ready auth material.

    Returns ``(headers, basic_auth_tuple)``: ``headers`` holds the
    ``Authorization`` header for bearer/api_key modes (empty for
    basic/none), ``basic_auth_tuple`` is the ``(user, password)`` pair
    httpx accepts directly in ``auth=``. The split lets callers pass
    basic credentials through httpx's native handler (which masks them
    in repr/logs) instead of manually encoding them.
    """
    if auth_config is None or auth_config.mode == "none":
        return {}, None
    if auth_config.mode == "basic":
        password = auth_config.resolve_password() or ""
        username = auth_config.username or ""
        return {}, (username, password)
    if auth_config.mode == "bearer":
        token = auth_config.resolve_token() or ""
        if not token:
            return {}, None
        return {"Authorization": f"Bearer {token}"}, None
    if auth_config.mode == "api_key":
        # Elasticsearch/OpenSearch recognize ``Authorization: ApiKey <base64>``
        # for their native API-key primitive. The token is already the
        # base64-encoded ``id:api_key`` string when created via ES.
        token = auth_config.resolve_token() or ""
        if not token:
            return {}, None
        return {"Authorization": f"ApiKey {token}"}, None
    return {}, None


def _is_transient(status: int) -> bool:
    """5xx and ``429 Too Many Requests``: retry, then report an outage."""
    return status >= 500 or status == 429


class ElasticsearchAdapter:
    def __init__(
        self,
        base_url: str,
        index: str,
        client: httpx.Client | None = None,
        *,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.2,
        retry_backoff_cap_seconds: float = _DEFAULT_RETRY_CAP_SECONDS,
        retry_deadline_seconds: float = _DEFAULT_RETRY_DEADLINE_SECONDS,
        max_buckets_per_facet: int = 20,
        auth_config: BackendAuthConfig | None = None,
        query_fields: QueryFieldsConfig | None = None,
        search_fields: list[str] | None = None,
        id_field: str | None = "id",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        # Audit 2026-12 (P3.1): every backend field name comes from config.
        self.query_fields = query_fields or QueryFieldsConfig()
        # Without an explicit list, fall back to the default mapping's
        # sources (never ``*``); the factory passes the live config's.
        self.tiebreaker = self.query_fields.tiebreaker or "id"
        # Field holding the published record id (review, finding 4); None
        # when the id is computed or read from ``_id``.
        self.id_field = id_field
        self.search_fields = list(
            search_fields if search_fields is not None else _default_search_fields()
        )
        # Wizard probes build adapters from a draft, not a validated config.
        for field, check, value in (
            ("backend.url", check_backend_url, base_url),
            ("backend.index", check_index_name, index),
        ):
            try:
                check(value)
            except ValueError as exc:
                raise AppError("invalid_parameter", str(exc), {"field": field}, 400) from exc
        self.index = index
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self.retry_backoff_cap_seconds = max(0.0, float(retry_backoff_cap_seconds))
        self.retry_deadline_seconds = max(0.0, float(retry_deadline_seconds))
        self.max_buckets_per_facet = max(1, int(max_buckets_per_facet))
        self._auth_headers, basic_auth = _build_auth_headers_and_basic(auth_config)
        # follow_redirects=False blocks SSRF via backend redirects to untrusted hosts.
        self.client = client or httpx.Client(
            timeout=float(timeout_seconds),
            follow_redirects=False,
            auth=basic_auth,
        )
        # In-flight accounting for retire() (phase 2, R2.14).
        self._inflight = 0
        self._inflight_lock = threading.Lock()
        self._retired_at: float | None = None

    # Minimum time a retired adapter stays open. It covers the window
    # between a handler reading ``container.adapter`` and entering
    # ``_request`` (which increments the in-flight counter).
    RETIRE_GRACE_SECONDS = 1.0
    # Longest a retired adapter is kept for requests still holding it
    # (decision DP-12): closed after this even if one is still running.
    RETIRE_MAX_SECONDS = 30.0

    def lease(self) -> None:
        """A request holds this adapter for its whole duration (DP-12)."""
        with self._inflight_lock:
            self._inflight += 1

    def release(self) -> None:
        """The request that leased the adapter is done with it."""
        with self._inflight_lock:
            self._inflight = max(0, self._inflight - 1)
        if self._retired_at is not None:
            self._close_if_idle()

    def retire(self) -> None:
        """Stop being the live adapter; close once no request uses it.

        A config reload used to close the old ``httpx.Client`` at once,
        failing every request still waiting on the backend through it.
        The client is now closed by the last in-flight request to finish
        (a request leases its adapter for its whole duration, DP-12), or
        by a timer once the adapter has been idle for the grace period,
        and in any case :attr:`RETIRE_MAX_SECONDS` after retirement.
        """
        with self._inflight_lock:
            if self._retired_at is not None:
                return
            self._retired_at = time.monotonic()
        timer = threading.Timer(self.RETIRE_GRACE_SECONDS, self._close_if_idle)
        timer.daemon = True
        timer.start()
        deadline = threading.Timer(self.RETIRE_MAX_SECONDS, self._close_now)
        deadline.daemon = True
        deadline.start()

    def _close_now(self) -> None:
        """Close a retired adapter whatever still holds it (30 s at most)."""
        with self._inflight_lock:
            if self.client.is_closed:
                return
            if self._inflight > 0:
                logger.warning("retired_adapter_closed_while_in_use", inflight=self._inflight)
        try:
            self.client.close()
        except Exception:  # pragma: no cover - best effort
            logger.exception("adapter_close_failed")

    def _close_if_idle(self) -> None:
        with self._inflight_lock:
            if self._retired_at is None or self._inflight > 0 or self.client.is_closed:
                return
            if time.monotonic() - self._retired_at < self.RETIRE_GRACE_SECONDS:
                return
        try:
            self.client.close()
        except Exception:  # pragma: no cover - best effort
            logger.exception("adapter_close_failed")

    def _outgoing_headers(self) -> dict[str, str]:
        """Merge tracing + configured backend auth headers for one request.

        Kept as an instance method so subclasses (OpenSearch) inherit the
        same policy and so tests can swap ``_auth_headers`` on a fixture.
        """
        headers = _tracing_headers()
        if self._auth_headers:
            headers.update(self._auth_headers)
        return headers

    def _compute_sleep(self, attempt: int) -> float:
        """Exponential backoff with jitter, bounded by ``retry_backoff_cap_seconds``.

        ``attempt`` is zero-based for the first retry, so the nominal backoff
        is ``base * 2**attempt``. Jitter is ±25% uniform to spread retries
        across parallel callers and avoid synchronized thundering herd.
        """
        if self.retry_backoff_seconds <= 0:
            return 0.0
        nominal = self.retry_backoff_seconds * (2**attempt)
        capped = min(nominal, self.retry_backoff_cap_seconds)
        jitter = capped * _JITTER_RATIO
        # Non-cryptographic jitter: only spreads retry scheduling across
        # parallel callers to avoid a thundering herd.
        return max(0.0, capped + random.uniform(-jitter, jitter))  # noqa: S311

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        with self._inflight_lock:
            self._inflight += 1
        try:
            return self._request_with_retries(method, url, **kwargs)
        finally:
            with self._inflight_lock:
                self._inflight -= 1
            if self._retired_at is not None:
                self._close_if_idle()

    def _request_with_retries(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Issue a request with bounded retries on transient failures/5xx.

        Retries are capped by ``max_retries`` *and* by ``retry_deadline_seconds``:
        whichever ceiling hits first terminates the loop. Raises
        :class:`AppError` ("backend_unavailable", 503) after exhaustion.
        """
        attempts = self.max_retries + 1
        last_exc: BaseException | None = None
        deadline = (
            time.monotonic() + self.retry_deadline_seconds
            if self.retry_deadline_seconds > 0
            else None
        )
        for attempt in range(attempts):
            try:
                response = self.client.request(method, url, **kwargs)
            except _TRANSIENT_HTTP_EXCEPTIONS as exc:
                last_exc = exc
                logger.warning(
                    "backend_transient_error",
                    attempt=attempt + 1,
                    attempts=attempts,
                    method=method,
                    url=url,
                    error=str(exc),
                )
                if attempt + 1 >= attempts or (
                    deadline is not None and time.monotonic() >= deadline
                ):
                    _record_backend_error("backend_unavailable")
                    raise ConnectorError(
                        "unavailable", "Backend is unavailable", {"reason": str(exc)}
                    ) from exc
                time.sleep(self._compute_sleep(attempt))
                continue

            if _is_transient(response.status_code) and attempt + 1 < attempts:
                if deadline is not None and time.monotonic() >= deadline:
                    # Overall deadline reached; surface the last 5xx rather
                    # than retrying into certain timeout.
                    break
                logger.warning(
                    "backend_5xx",
                    attempt=attempt + 1,
                    attempts=attempts,
                    method=method,
                    url=url,
                    status_code=response.status_code,
                )
                time.sleep(self._compute_sleep(attempt))
                continue
            return response

        _record_backend_error("backend_unavailable")
        raise ConnectorError(
            "unavailable",
            "Backend is unavailable",
            {"reason": str(last_exc) if last_exc else "exhausted"},
        )

    _MIN_SUPPORTED_MAJOR_VERSION = 7

    @staticmethod
    def _ensure_ok(response: httpx.Response, message: str) -> None:
        """Raise a typed, URL-free :class:`AppError` for a non-2xx response.

        A 4xx means the backend rejected the query we built (bad field type,
        unsortable field, …): that is a gateway problem, not an outage, so
        it surfaces as 502 ``backend_rejected_request`` instead of a 503 that
        invites retries. ``429`` (backend overloaded) is the exception: it is
        an outage, so an OAI-PMH token is not declared bad for it (review,
        finding 5). The backend URL and body never reach the error
        payload (audit 2026-12, P2.2); a truncated body goes to the log.
        """
        status = response.status_code
        if 200 <= status < 300:
            return
        logger.warning(
            "backend_error_response",
            status_code=status,
            message=message,
            body=response.text[:500],
        )
        details: dict[str, object] = {"status_code": status}
        if status in {401, 403}:
            _record_backend_error("backend_access_denied")
            raise ConnectorError("access_denied", message, details)
        if status == 429:
            _record_backend_error("backend_quota_exceeded")
            raise ConnectorError("quota", message, details)
        if 400 <= status < 500 and not _is_transient(status):
            _record_backend_error("backend_rejected_request")
            raise ConnectorError(
                "invalid_configuration", message, details, code="backend_rejected_request"
            )
        _record_backend_error("backend_unavailable")
        raise ConnectorError("unavailable", message, details)

    @staticmethod
    def _json(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError as exc:
            _record_backend_error("bad_gateway")
            raise ConnectorError("invalid_data", "Backend returned a non-JSON response") from exc

    # Product label used in messages and ``detect()`` output.
    _PRODUCT = "Elasticsearch"

    def _is_expected_distribution(self, version_info: dict[str, Any]) -> bool:
        """Elasticsearch never reports ``version.distribution``; OpenSearch does."""
        return "distribution" not in version_info

    def detect(self) -> dict[str, Any]:
        """Check that the URL answers like the configured search engine.

        Any JSON used to pass (audit V1): a root document without a
        parsable ``version.number``, or one from the other distribution
        (OpenSearch behind ``type: elasticsearch`` or the reverse), is
        refused with ``unsupported_backend`` before any version floor.
        """
        response = self._request("GET", f"{self.base_url}", headers=self._outgoing_headers())
        self._ensure_ok(response, "Could not detect backend")

        body = self._json(response)
        version_info = body.get("version") if isinstance(body, dict) else None
        version_number = (
            str(version_info.get("number", "")) if isinstance(version_info, dict) else ""
        )
        major = _parse_major_version(version_number)
        if not isinstance(version_info, dict) or major is None:
            _record_backend_error("unsupported_backend")
            raise ConnectorError(
                "unsupported",
                f"The URL did not answer like {self._PRODUCT}: no version number in its root document",
                {"expected": self._PRODUCT.lower()},
                code="unsupported_backend",
            )
        if not self._is_expected_distribution(version_info):
            found = str(version_info.get("distribution") or "elasticsearch")
            _record_backend_error("unsupported_backend")
            raise ConnectorError(
                "unsupported",
                f"The URL answers as {found}, not {self._PRODUCT}: check the backend type",
                {"expected": self._PRODUCT.lower(), "found": found},
                code="unsupported_backend",
            )
        if major < self._MIN_SUPPORTED_MAJOR_VERSION:
            _record_backend_error("unsupported_backend_version")
            raise ConnectorError(
                "unsupported",
                f"{self._PRODUCT} {version_number} is not supported; "
                f"requires {self._MIN_SUPPORTED_MAJOR_VERSION}+",
                {"version": version_number, "minimum_major": self._MIN_SUPPORTED_MAJOR_VERSION},
                code="unsupported_backend_version",
            )
        return {
            "detected": True,
            "distribution": self._PRODUCT.lower(),
            "version": version_info,
        }

    def health(self) -> dict[str, Any]:
        response = self._request(
            "GET", f"{self.base_url}/_cluster/health", headers=self._outgoing_headers()
        )
        self._ensure_ok(response, "Backend is unavailable")
        return self._json(response)

    def ready(self) -> bool:
        """Can the configured index answer a search now?

        Readiness is about Silene's own index, not the whole cluster: a red
        index of another application must not take Silene out of service,
        and a backend user without the cluster ``monitor`` privilege must
        still be able to report ready (L0-bis review). An empty search
        needs only the read privilege Silene already has, and fails when
        the index's shards cannot serve.
        """
        try:
            response = self._request(
                "POST",
                f"{self.base_url}/{self.index}/_search",
                json={"size": 0, "track_total_hits": False},
                headers=self._outgoing_headers(),
            )
            self._ensure_ok(response, "Backend is unavailable")
        except AppError:
            return False
        return True

    def list_sources(self) -> list[str]:
        return [self.index]

    def scan_fields(self) -> dict[str, Any]:
        response = self._request(
            "GET", f"{self.base_url}/{self.index}/_mapping", headers=self._outgoing_headers()
        )
        self._ensure_ok(response, "Backend mapping lookup failed")
        return self._json(response)

    def validate_mapping(self) -> dict[str, Any]:
        return {"status": "ok"}

    def _field(self, public_name: str) -> str:
        """Backend field for a public filter / facet / sort name."""
        return self.query_fields.backend_field(public_name)

    def _parse_sort(self, sort_name: str | None) -> list[dict[str, Any]]:
        """Translate a symbolic sort name into an ES sort clause.

        Accepts the ``<field>_asc`` / ``<field>_desc`` convention used in
        ``config.allowed_sorts`` (e.g. ``date_desc``, ``title_asc``), plus
        the reserved ``relevance`` alias → ``_score desc``. ``None`` falls
        back to relevance. The public field is translated through
        ``query_fields`` (``date`` → ``query_fields.date_sort``).

        A tie-breaker is appended so ex-aequo keep a stable order across
        ``page``/``page_size`` requests. It is a keyword field from config
        (default: the source of the public ``id``): ES 8 refuses to sort on
        ``_id`` unless the cluster enables ``indices.id_field_data`` (audit
        2026-12, P4.1). ``unmapped_type`` keeps the search working on an
        index whose identifier lives only in ``_id`` (DP-4, R2.15): the
        tie-breaker is then a no-op and ex-aequo order is not guaranteed.
        """
        tiebreak: dict[str, Any] = {self.tiebreaker: {"order": "asc", "unmapped_type": "keyword"}}
        resolved = self.query_fields.sort_backend_field(sort_name)
        if resolved is None:
            return [{"_score": "desc"}, tiebreak]
        backend, order = resolved
        return [{backend: order}, tiebreak]

    def translate_query(
        self,
        authorized: AuthorizedQuery,
        *,
        include_aggs: bool = True,
        size_override: int | None = None,
        max_buckets_per_facet: int | None = None,
    ) -> dict[str, Any]:
        bucket_size_default = (
            self.max_buckets_per_facet if max_buckets_per_facet is None else max_buckets_per_facet
        )
        query = authorized.query
        must: list[dict[str, Any]] = []
        # The publication scope comes first and is never optional (SEC-04):
        # it runs in the backend, before scoring, pagination and aggregation.
        filter_clauses: list[dict[str, Any]] = compile_scope(authorized.scope)
        if query.q:
            sqs: dict[str, Any] = {"query": query.q, "lenient": True}
            if self.search_fields:
                sqs["fields"] = list(self.search_fields)
            else:
                # No declared source at all: refuse rather than let ES
                # fall back to ``index.query.default_field`` (``*``).
                raise ConnectorError(
                    "invalid_configuration",
                    "No field is approved for search (publication.fields).",
                    status_code=500,
                )
            must.append({"simple_query_string": sqs})
        for field, values in query.filters.items():
            filter_clauses.append({"terms": {self._field(field): values}})
        # Like every other public name, the flags go through query_fields
        # (review, finding 13): they used to reach the backend verbatim.
        if query.has_digital is not None:
            filter_clauses.append({"term": {self._field("has_digital"): query.has_digital}})
        if query.has_iiif is not None:
            filter_clauses.append({"term": {self._field("has_iiif"): query.has_iiif}})
        # Interval-overlap semantics on ``date.start`` / ``date.end``:
        # a record whose own [start, end] window intersects the caller's
        # [date_from, date_to] is a match. Patrimonial records carry
        # messy free-form ``date`` strings ("vers 1880", "XVIIIe siècle")
        # that a flat ``range`` on ``date`` cannot query correctly, so
        # we target the normalized sub-fields of the public
        # :class:`~app.schemas.record.DateInfo`. Backends whose index
        # only carries a scalar ``date`` field need a one-line ES
        # mapping alias (``date.start``/``date.end`` pointing at their
        # existing field) to participate. Two clauses let ES optimize
        # each range independently.
        if query.date_to:
            filter_clauses.append({"range": {self.query_fields.date_start: {"lte": query.date_to}}})
        if query.date_from:
            filter_clauses.append({"range": {self.query_fields.date_end: {"gte": query.date_from}}})

        size = size_override if size_override is not None else query.page_size
        bucket_size = max(1, int(bucket_size_default))
        body: dict[str, Any] = {
            "size": size,
            "query": {"bool": {"must": must or [{"match_all": {}}], "filter": filter_clauses}},
            # Sort always ends with the tie-breaker so equal-score hits keep
            # a stable order from one page to the next.
            "sort": self._parse_sort(query.sort),
            "from": (query.page - 1) * query.page_size,
            # Without it Elasticsearch/OpenSearch stop counting at 10 000
            # and ``total`` silently became 10 000 for larger result sets
            # (phase 2, R2.20). Exact counts are affordable at GLAM scale.
            "track_total_hits": True,
        }
        if include_aggs and query.facets:
            body["aggs"] = {
                facet: {"terms": {"field": self._field(facet), "size": bucket_size}}
                for facet in query.facets
            }
        return body

    def search(self, query: AuthorizedQuery) -> SearchPage:
        payload = self.translate_query(query)
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json=payload,
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend search failed")
        raw = self._json(response)
        documents = tuple(hit_document(h) for h in _hits(raw))
        total, exact = _total(raw, len(documents))
        facets = self.extract_facets(raw) if query.query.facets else {}
        return SearchPage(documents=documents, total=total, total_exact=exact, facets=facets)

    def begin(
        self, scope: PublicationScope, window: SyncWindow, *, datestamp_field: str, page_size: int
    ) -> HarvestSession:
        return HarvestSession(
            scope=scope,
            window=window,
            datestamp_field=datestamp_field,
            page_size=max(1, int(page_size)),
        )

    def next(self, session: HarvestSession, checkpoint: Checkpoint | None) -> HarvestPage:
        """The page after ``checkpoint``. Internal: never reachable publicly.

        Records are ordered by ``(datestamp, tie-breaker)`` and filtered on
        the datestamp in the backend (phase 2, R2.3/R2.4): no page is
        filtered in Python, so every non-final page is full and the total
        is the exact window size. Records without a datestamp are excluded
        (decision DP-2). A checkpoint only ever comes from a server-issued
        resumption token.
        """
        field_name = session.datestamp_field
        bounds: dict[str, Any] = {
            "lt": session.window.until_exclusive,
            "format": "strict_date_optional_time",
        }
        if session.window.from_inclusive:
            bounds["gte"] = session.window.from_inclusive
        body: dict[str, Any] = {
            "size": session.page_size,
            "track_total_hits": True,
            "query": {
                "bool": {
                    "filter": [
                        {"exists": {"field": field_name}},
                        # A record without a tie-breaker value sorts with a
                        # null key: ``search_after`` cannot page past it and
                        # later records were silently lost (review, finding
                        # 2). Such records are not harvestable (DP-4).
                        {"exists": {"field": self.tiebreaker}},
                        {"range": {field_name: bounds}},
                        *compile_scope(session.scope),
                    ]
                }
            },
            "sort": [{field_name: "asc"}, {self.tiebreaker: "asc"}],
        }
        if checkpoint:
            body["search_after"] = list(checkpoint)
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json=body,
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend search failed")
        raw = self._json(response)
        items: list[HarvestItem] = []
        for hit in _hits(raw):
            sort_values = hit.get("sort")
            if not isinstance(sort_values, list) or not sort_values:
                raise ConnectorError("invalid_data", "Backend returned no sort values")
            items.append(
                HarvestItem(
                    document=hit_document(hit),
                    datestamp=sort_values[0],
                    checkpoint=tuple(sort_values),
                )
            )
        total, _exact = _total(raw, len(items))
        return HarvestPage(items=tuple(items), total=total)

    def capabilities(self) -> Capabilities:
        """What the index can serve, measured on it (CON-06).

        A search engine answers every read the contract names; what is
        measured is the deepest offset (``index.max_result_window``, the
        smallest over an alias's indices). Totals are exact because every
        search asks ``track_total_hits``. Deletions are not reported: a
        deleted document is simply gone.
        """
        response = self._request(
            "GET",
            f"{self.base_url}/{self.index}/_settings/index.max_result_window",
            params={"include_defaults": "true"},
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend settings are unavailable")
        windows: list[int] = []
        for entry in (self._json(response) or {}).values():
            if not isinstance(entry, dict):
                continue
            for block in ("settings", "defaults"):
                value = ((entry.get(block) or {}).get("index") or {}).get("max_result_window")
                if value is not None:
                    try:
                        windows.append(int(value))
                    except (TypeError, ValueError) as exc:
                        raise ConnectorError(
                            "invalid_data", "Backend returned a malformed max_result_window"
                        ) from exc
                    break
        max_depth = min(windows) if windows else None
        return Capabilities(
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
            max_depth=max_depth,
            visibility="predicate",
            evidence=(
                f"product={self._PRODUCT.lower()}",
                f"max_result_window={max_depth if max_depth is not None else 'unknown'}",
            ),
        )

    def index_creation(self) -> tuple[list[object], bool]:
        """``index.version.created`` of each index behind the name (I-2).

        Read when the cluster root is refused (no ``monitor`` privilege):
        the same ``_settings`` call and privilege (``view_index_metadata``)
        as :meth:`capabilities`. Returns the raw ids and whether the
        response carried ``X-Elastic-Product: Elasticsearch``; the body is
        not kept (I-3).
        """
        response = self._request(
            "GET",
            f"{self.base_url}/{self.index}/_settings/index.version.created",
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend index settings are unavailable")
        created: list[object] = []
        for entry in (self._json(response) or {}).values():
            if not isinstance(entry, dict):
                continue
            version = (((entry.get("settings") or {}).get("index") or {}).get("version") or {}).get(
                "created"
            )
            if version is not None:
                created.append(version)
        header = response.headers.get("x-elastic-product", "")
        return created, header.strip().lower() == "elasticsearch"

    def datestamp_stats(self, datestamp_field: str, scope: PublicationScope) -> dict[str, Any]:
        """Earliest datestamp (epoch ms) and count of records without one, in scope."""
        body = {
            "size": 0,
            "track_total_hits": True,
            "query": {"bool": {"filter": compile_scope(scope)}},
            "aggs": {
                "earliest": {"min": {"field": datestamp_field}},
                "missing": {"missing": {"field": datestamp_field}},
            },
        }
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json=body,
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend search failed")
        aggs = (self._json(response) or {}).get("aggregations", {}) or {}
        return {
            "earliest": (aggs.get("earliest") or {}).get("value"),
            "missing": int((aggs.get("missing") or {}).get("doc_count", 0) or 0),
        }

    def alias_layout(self, identifier_field: str | None) -> AliasLayout:
        """Indices behind the configured name, and those lacking the identifier.

        Decision DP-10: an alias or pattern over several indices is
        reported at the publication check (administration only, never on a
        public request). A 401/403 on ``_alias`` (an account without
        ``view_index_metadata``) is "not verified", not an error.
        """
        response = self._request(
            "GET", f"{self.base_url}/{self.index}/_alias", headers=self._outgoing_headers()
        )
        if response.status_code in {401, 403}:
            return AliasLayout(indices=None)
        self._ensure_ok(response, "Backend alias lookup failed")
        body = self._json(response) or {}
        indices = tuple(sorted(str(name) for name in body)) if isinstance(body, dict) else ()
        if not identifier_field or len(indices) < 2:
            return AliasLayout(indices=indices)
        caps = self._request(
            "GET",
            f"{self.base_url}/{self.index}/_field_caps",
            params={"fields": identifier_field, "include_unmapped": "true"},
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(caps, "Backend field capabilities lookup failed")
        by_type = ((self._json(caps) or {}).get("fields") or {}).get(identifier_field)
        if not isinstance(by_type, dict) or not by_type:
            return AliasLayout(indices=indices, missing_identifier=indices)
        unmapped = by_type.get("unmapped")
        if not isinstance(unmapped, dict):
            return AliasLayout(indices=indices)
        listed = unmapped.get("indices")
        # Without ``indices`` the field is unmapped everywhere.
        missing = tuple(sorted(str(i) for i in listed)) if isinstance(listed, list) else indices
        return AliasLayout(indices=indices, missing_identifier=missing)

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        """Effective capabilities of ``fields`` in the configured index.

        ``{field: {"types": [...], "searchable": bool, "aggregatable": bool}}``;
        a field absent from every mapping is absent from the result. Over
        an alias spanning several indices a field is searchable/aggregatable
        only if it is in every index (``_field_caps`` reports each type).
        """
        wanted = sorted({f for f in fields if f})
        if not wanted:
            return {}
        response = self._request(
            "GET",
            f"{self.base_url}/{self.index}/_field_caps",
            params={"fields": ",".join(wanted)},
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend field capabilities lookup failed")
        raw = (self._json(response) or {}).get("fields", {}) or {}
        caps: dict[str, dict[str, Any]] = {}
        for name in wanted:
            by_type = raw.get(name)
            if not isinstance(by_type, dict) or not by_type:
                continue
            entries = [v for v in by_type.values() if isinstance(v, dict)]
            types = sorted(str(t) for t in by_type)
            if types == ["unmapped"]:
                continue
            caps[name] = {
                "types": types,
                "searchable": all(
                    bool(e.get("searchable")) and not e.get("non_searchable_indices")
                    for e in entries
                ),
                "aggregatable": "unmapped" not in types
                and all(
                    bool(e.get("aggregatable")) and not e.get("non_aggregatable_indices")
                    for e in entries
                ),
            }
        return caps

    def get_record(self, record_id: str, scope: PublicationScope) -> Document | None:
        """The record published under ``record_id`` within ``scope``, or ``None``.

        Search results publish the id read from ``id_field``, which an
        external indexer need not copy into ``_id`` (review, finding 4).
        The record is therefore searched on that field first; ``_id`` is
        only consulted for records that have no value there, so one record
        never answers under two identifiers. Both lookups are searches
        carrying the publication scope (SEC-03): a record out of scope is
        indistinguishable from a missing one. A search also works on an
        alias over several indices, where ``GET _doc`` is refused.
        """
        scope_filter = compile_scope(scope)
        if self.id_field:
            hits = self._lookup([{"term": {self.id_field: record_id}}, *scope_filter], size=2)
            if len(hits) > 1:
                _record_backend_error("bad_gateway")
                raise ConnectorError(
                    "invalid_data", "Several backend documents share this record id"
                )
            if hits:
                return hit_document(self._with_source(hits[0]))
        hits = self._lookup([{"ids": {"values": [record_id]}}, *scope_filter], size=1)
        if not hits:
            return None
        document = hit_document(self._with_source(hits[0]))
        if self.id_field and source_value(document, self.id_field, None) not in (None, ""):
            return None  # published under its own id, which did not match
        return document

    def _lookup(self, filters: list[dict[str, Any]], *, size: int) -> list[dict[str, Any]]:
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json={"size": size, "query": {"bool": {"filter": filters}}},
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend record lookup failed")
        hits = (self._json(response).get("hits", {}) or {}).get("hits", []) or []
        return [h for h in hits if isinstance(h, dict)]

    @staticmethod
    def _with_source(hit: dict[str, Any]) -> dict[str, Any]:
        """``hit`` if it carries its ``_source``, else an explicit 502.

        An index with ``_source`` disabled finds the record but cannot
        return it: that is a backend configuration problem, not a missing
        record (review, finding 16).
        """
        if not isinstance(hit.get("_source"), dict):
            _record_backend_error("bad_gateway")
            raise ConnectorError("invalid_data", "Backend found the record but returned no _source")
        return hit

    def record_datestamp(self, document: dict[str, Any], datestamp_field: str) -> Any | None:
        """Sort value of the datestamp, read by the backend (review, finding 8).

        Reading ``_source`` disagreed with lists for any non-ISO date format
        (``epoch_second``, custom patterns): the lists show the value the
        backend parsed, so GetRecord asks the backend for that same value.
        """
        doc_id = document.get("_id")
        if not isinstance(doc_id, str):
            return None
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json={
                "size": 1,
                "_source": False,
                "query": {
                    "bool": {
                        "filter": [
                            {"ids": {"values": [doc_id]}},
                            {"exists": {"field": datestamp_field}},
                        ]
                    }
                },
                "sort": [{datestamp_field: {"order": "asc"}}],
            },
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend datestamp lookup failed")
        hits = (self._json(response).get("hits", {}) or {}).get("hits", []) or []
        sort_values = hits[0].get("sort") if hits else None
        return sort_values[0] if isinstance(sort_values, list) and sort_values else None

    @staticmethod
    def extract_facets(payload: dict[str, Any]) -> dict[str, dict[str, int]]:
        """Extract facet counts from a raw search payload's ``aggregations``."""
        aggs = payload.get("aggregations", {}) or {}
        result: dict[str, dict[str, int]] = {}
        for facet, values in aggs.items():
            buckets = values.get("buckets", []) if isinstance(values, dict) else []
            result[facet] = {b["key"]: b["doc_count"] for b in buckets}
        return result

    def suggest(self, suggestion: AuthorizedSuggestion) -> list[Document]:
        """Documents whose ``suggestion.backend_field`` starts with the prefix, in scope.

        A ``match_phrase_prefix`` query (no dedicated ``completion``
        mapping needed). The documents are returned, not the field values:
        the caller reads the public value through the mapper, so a
        suggestion is exactly what a published record would show.
        """
        if not suggestion.prefix:
            return []
        body = {
            # Several records can share a value: read a few more than asked.
            "size": max(1, min(int(suggestion.limit) * 2, 50)),
            # Only the suggested field leaves the backend.
            "_source": [suggestion.backend_field],
            "query": {
                "bool": {
                    "must": [
                        {"match_phrase_prefix": {suggestion.backend_field: suggestion.prefix}}
                    ],
                    "filter": compile_scope(suggestion.scope),
                }
            },
        }
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json=body,
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend suggest failed")
        return [hit_document(h) for h in _hits(self._json(response))]

    def get_facets(self, query: AuthorizedQuery) -> FacetCounts:
        """Aggregations-only search (size=0) — use for the /v1/facets endpoint."""
        payload = self.translate_query(query, size_override=0)
        response = self._request(
            "POST",
            f"{self.base_url}/{self.index}/_search",
            json=payload,
            headers=self._outgoing_headers(),
        )
        self._ensure_ok(response, "Backend facet lookup failed")
        return self.extract_facets(self._json(response))
