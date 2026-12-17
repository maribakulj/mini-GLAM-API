"""HTTP plumbing shared by the direct search-engine adapters.

Elasticsearch, OpenSearch and Solr are all read over HTTP with the same
rules, so they share this base class:

- an ``httpx.Client`` with ``follow_redirects=False`` (a backend redirect
  must not send Silene, or its credentials, to another host);
- bounded retries with jitter on transient failures, 5xx and 429, and a
  typed :class:`~app.connectors.errors.ConnectorError` on exhaustion; a
  read or write time-out is never retried (the source may still be
  working on the request, decision I-53), and each attempt gets at most
  what is left of the global deadline;
- the load sent to the source (decision I-53, SEC-13): at most
  ``max_concurrent_requests`` calls at once per adapter, a place awaited
  one second at most (then ``503 backend_saturated``), and a circuit
  breaker (:mod:`app.adapters.circuit`) that stops calling a failing
  source for a while;
- the classification of an HTTP answer into the closed connector error
  kinds (:meth:`HttpEngineAdapter._ensure_ok`), with the backend URL and
  body kept out of the error payload;
- in-flight accounting so a retired adapter closes its client only once
  no request uses it any more (decision DP-12).

What each engine sends and reads stays in its own module.
"""

from __future__ import annotations

import math
import random
import threading
import time
from typing import TYPE_CHECKING, Any

import httpx
import structlog

from app.adapters.circuit import CircuitBreaker, Outcome, State, Ticket
from app.auth.subject import current_subject
from app.connectors.errors import ConnectorError
from app.logging import get_logger
from app.metrics import backend_circuit_open, backend_errors, backend_inflight, backend_refusals
from app.network.egress import AddressScope, Perimeter, SourceClient, source_client

if TYPE_CHECKING:  # pragma: no cover
    from app.config.models import BackendAuthConfig

logger = get_logger("silene.adapter")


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
    with its downstream ES work. Other engines ignore the header.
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


# Transport failures reported as ``unavailable`` (503).
_TRANSIENT_HTTP_EXCEPTIONS: tuple[type[BaseException], ...] = (
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    httpx.ReadError,
    httpx.WriteError,
)
# A time-out at the source itself, not on the way to it (decision I-61).
_SOURCE_TIMEOUTS: tuple[type[BaseException], ...] = (httpx.ReadTimeout, httpx.WriteTimeout)
# Those retried: the request never reached the source, or the connection
# broke without a time-out. A read or write time-out (and a write error)
# is not: the source may have the request and keep working on it, so a
# new attempt would add a search to one it never abandoned (I-53).
_RETRIED_HTTP_EXCEPTIONS: tuple[type[BaseException], ...] = (
    httpx.ConnectTimeout,
    httpx.ConnectError,
    httpx.PoolTimeout,
    httpx.RemoteProtocolError,
    httpx.ReadError,
)


# Default caps on the retry loop. With retry_backoff_seconds=0.2 and
# max_retries=2, uncapped exponential would peak at 0.8 s. With higher
# retries these constants keep the worst case bounded.
_DEFAULT_RETRY_CAP_SECONDS = 5.0
_DEFAULT_RETRY_DEADLINE_SECONDS = 30.0
_JITTER_RATIO = 0.25  # ±25% of the nominal sleep
# Defaults of the load sent to a source (decision I-53, BackendConfig).
_DEFAULT_MAX_CONCURRENT_REQUESTS = 5
_DEFAULT_FAILURE_THRESHOLD = 5
_DEFAULT_OPEN_SECONDS = 30.0
# Longest a call waits for a place under max_concurrent_requests.
SLOT_WAIT_SECONDS = 1.0


def _live_breaker_moved(state: State) -> None:
    backend_circuit_open.set(0 if state == "closed" else 1)
    logger.warning("backend_circuit_breaker", state=state)


def _probe_breaker_moved(state: State) -> None:
    # A probe's breaker is its own: the gauge belongs to the live source.
    logger.warning("backend_circuit_breaker", state=state, probe=True)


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


class HttpEngineAdapter:
    """Retries, error classification and lifecycle of an engine read over HTTP."""

    # Minimum time a retired adapter stays open. It covers the window
    # between a handler reading ``container.adapter`` and entering
    # ``_request`` (which increments the in-flight counter).
    RETIRE_GRACE_SECONDS = 1.0
    # Longest a retired adapter is kept for requests still holding it
    # (decision DP-12): closed after this even if one is still running.
    RETIRE_MAX_SECONDS = 30.0

    def __init__(
        self,
        base_url: str,
        client: SourceClient | None = None,
        *,
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        retry_backoff_seconds: float = 0.2,
        retry_backoff_cap_seconds: float = _DEFAULT_RETRY_CAP_SECONDS,
        retry_deadline_seconds: float = _DEFAULT_RETRY_DEADLINE_SECONDS,
        auth_config: BackendAuthConfig | None = None,
        max_concurrent_requests: int = _DEFAULT_MAX_CONCURRENT_REQUESTS,
        failure_threshold: int = _DEFAULT_FAILURE_THRESHOLD,
        open_seconds: float = _DEFAULT_OPEN_SECONDS,
        address_scope: AddressScope = "auto",
        live: bool = False,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff_seconds = max(0.0, float(retry_backoff_seconds))
        self.retry_backoff_cap_seconds = max(0.0, float(retry_backoff_cap_seconds))
        self.retry_deadline_seconds = max(0.0, float(retry_deadline_seconds))
        self._auth_headers, basic_auth = _build_auth_headers_and_basic(auth_config)
        # follow_redirects=False blocks SSRF via backend redirects to untrusted
        # hosts; the destination is checked at each connection against the
        # perimeter the configuration declares (I-58, I-60).
        self.client = client or source_client(
            perimeter=Perimeter.of(self.base_url, address_scope),
            timeout=float(timeout_seconds),
            auth=basic_auth,
        )
        # The load sent to the source (decision I-53): one ceiling and one
        # breaker per adapter, so per source and active revision; a new
        # revision builds a new adapter, its breaker closed. Only the live
        # adapter (``live``) publishes the gauges: a probe of the console
        # never says the live source is open, closed or busy (second
        # review of L8, F3). A preview of the live source shares its
        # ceiling (:meth:`share_ceiling`).
        self.live = live
        self.max_concurrent_requests = max(1, int(max_concurrent_requests))
        self._places = threading.BoundedSemaphore(self.max_concurrent_requests)
        self.breaker = CircuitBreaker(
            failure_threshold,
            open_seconds,
            on_change=_live_breaker_moved if live else _probe_breaker_moved,
        )
        if live:
            backend_circuit_open.set(0)
        # In-flight accounting for retire() (phase 2, R2.14).
        self._inflight = 0
        self._inflight_lock = threading.Lock()
        self._retired_at: float | None = None

    def go_live(self) -> None:
        """Become the adapter the public surfaces read: publish the gauges (F3)."""
        self.live = True
        self.breaker.on_change = _live_breaker_moved
        backend_circuit_open.set(0 if self.breaker.state == "closed" else 1)

    def share_ceiling(self, other: object) -> bool:
        """Take the places of ``other`` when it reads the same server.

        The ceiling protects a source server: a console preview of the
        live source waits for a place among the live adapter's, never
        beside them (second review of L8, F3). ``True`` when shared.
        """
        if not isinstance(other, HttpEngineAdapter) or other is self:
            return False
        if other.base_url != self.base_url:
            return False
        self._places = other._places
        self.max_concurrent_requests = other.max_concurrent_requests
        return True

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

        Kept as an instance method so subclasses inherit the same policy
        and so tests can swap ``_auth_headers`` on a fixture.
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
            return self._guarded(method, url, **kwargs)
        finally:
            with self._inflight_lock:
                self._inflight -= 1
            if self._retired_at is not None:
                self._close_if_idle()

    def _circuit_open(self, seconds: float) -> ConnectorError:
        backend_refusals.labels(reason="circuit_open").inc()
        return ConnectorError(
            "unavailable",
            "Backend is unavailable",
            {"reason": "circuit_open"},
            headers={"Retry-After": str(max(1, math.ceil(seconds)))},
        )

    def _guarded(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """One call under the ceiling and the breaker (decision I-53).

        An open breaker refuses at once; otherwise the call waits for a
        place at most :data:`SLOT_WAIT_SECONDS`, then asks the breaker
        again (it may have opened meanwhile). The place is held for the
        whole call, retries and their waits included, and the outcome is
        counted before the place is given back.
        """
        blocked = self.breaker.blocked_for()
        if blocked is not None:
            raise self._circuit_open(blocked)
        if not self._places.acquire(timeout=SLOT_WAIT_SECONDS):
            backend_refusals.labels(reason="saturated").inc()
            raise ConnectorError(
                "saturated",
                "Too many calls to the backend at once",
                {"max_concurrent_requests": self.max_concurrent_requests},
                headers={"Retry-After": "1"},
            )
        if self.live:
            backend_inflight.inc()
        try:
            ticket = self.breaker.admit()
            if not ticket.allowed:
                raise self._circuit_open(ticket.retry_after)
            return self._counted(ticket, method, url, **kwargs)
        finally:
            if self.live:
                backend_inflight.dec()
            self._places.release()

    def _counted(self, ticket: Ticket, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """The call, its outcome and its subject told to the breaker.

        A failure is an ``unavailable`` outcome: transport, connection, and
        a 5xx or 429 still there after the retries; a read or write
        time-out is a ``timeout`` (decision I-61). A 4xx is an answer of a
        source that works: never a failure. The subject is the public
        caller the call is made for (:func:`app.auth.subject.current_subject`).
        """
        outcome: Outcome = "neutral"
        try:
            response = self._request_with_retries(method, url, **kwargs)
        except ConnectorError as exc:
            if exc.kind == "unavailable":
                outcome = "timeout" if exc.timed_out else "failure"
            raise
        else:
            outcome = "failure" if _is_transient(response.status_code) else "success"
            return response
        finally:
            self.breaker.record(ticket, outcome, current_subject())

    def _attempt_timeout(self, deadline: float | None) -> httpx.Timeout | None:
        """The client's time-outs, each cut to what is left of the deadline.

        What is left is read once: a deadline spent before the attempt
        (a long wait for a place, a pause of the process) is an explicit
        ``unavailable``, never a zero or negative time-out handed to the
        socket, which would fail as a 500 (second review of L8, F4).
        """
        if deadline is None:
            return None
        left = deadline - time.monotonic()
        if left <= 0:
            _record_backend_error("backend_unavailable")
            raise ConnectorError(
                "unavailable", "Backend is unavailable", {"reason": "deadline_spent"}
            )
        base = self.client.timeout

        def cut(value: float | None) -> float:
            return left if value is None else min(value, left)

        return httpx.Timeout(
            connect=cut(base.connect),
            read=cut(base.read),
            write=cut(base.write),
            pool=cut(base.pool),
        )

    def _request_with_retries(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """Issue a request with bounded retries on transient failures/5xx.

        Retries are capped by ``max_retries`` *and* by ``retry_deadline_seconds``:
        whichever ceiling hits first terminates the loop. Raises a
        ``ConnectorError`` (``unavailable``, 503) after exhaustion.
        """
        attempts = self.max_retries + 1
        last_exc: BaseException | None = None
        deadline = (
            time.monotonic() + self.retry_deadline_seconds
            if self.retry_deadline_seconds > 0
            else None
        )

        def spent() -> bool:
            return deadline is not None and time.monotonic() >= deadline

        def pause(attempt: int) -> None:
            # Never sleep past the deadline: no attempt starts with it spent.
            nap = self._compute_sleep(attempt)
            if deadline is not None:
                nap = min(nap, max(0.0, deadline - time.monotonic()))
            time.sleep(nap)

        for attempt in range(attempts):
            # Each attempt gets at most what is left of the budget (I-53).
            timeout = self._attempt_timeout(deadline)
            try:
                if timeout is None:
                    response = self.client.request(method, url, **kwargs)
                else:
                    response = self.client.request(method, url, timeout=timeout, **kwargs)
            except _TRANSIENT_HTTP_EXCEPTIONS as exc:
                last_exc = exc
                retried = isinstance(exc, _RETRIED_HTTP_EXCEPTIONS)
                logger.warning(
                    "backend_transient_error",
                    attempt=attempt + 1,
                    attempts=attempts,
                    method=method,
                    url=url,
                    error=str(exc),
                    retried=retried,
                )
                if not retried or attempt + 1 >= attempts or spent():
                    _record_backend_error("backend_unavailable")
                    error = ConnectorError(
                        "unavailable", "Backend is unavailable", {"reason": str(exc)}
                    )
                    error.timed_out = isinstance(exc, _SOURCE_TIMEOUTS)
                    raise error from exc
                pause(attempt)
                if spent():
                    break
                continue

            if _is_transient(response.status_code) and attempt + 1 < attempts:
                if spent():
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
                pause(attempt)
                if spent():
                    break
                continue
            return response

        _record_backend_error("backend_unavailable")
        raise ConnectorError(
            "unavailable",
            "Backend is unavailable",
            {"reason": str(last_exc) if last_exc else "exhausted"},
        )

    @staticmethod
    def _ensure_ok(response: httpx.Response, message: str) -> None:
        """Raise a typed, URL-free :class:`ConnectorError` for a non-2xx response.

        A 4xx means the backend rejected the query we built (bad field type,
        unsortable field, missing index or core…): that is a gateway problem,
        not an outage, so it surfaces as 502 ``backend_rejected_request``
        instead of a 503 that invites retries. ``429`` (backend overloaded)
        is the exception: it is an outage, so an OAI-PMH token is not
        declared bad for it (review, finding 5). The backend URL and body
        never reach the error payload (audit 2026-12, P2.2); a truncated
        body goes to the log.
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
