"""Apache Solr adapter (lot L2-S-a, decision D-7).

Reads one Solr core (standalone) or collection (SolrCloud), named by
``backend.index``, on the Solr server at ``backend.url``: the server URL
without the ``/solr`` context path, e.g. ``http://localhost:8983``, the
URL the registry detection probes (``/solr/admin/info/system``).
Supported lines: 9.x and 10.x (qualified on 9.11 and 10.1).

Read-only, always (decisions D-1, D-2): searches are ``POST`` requests
to the core's ``/select`` with a form body (``application/x-www-form-
urlencoded``), so that a long query or a wide publication scope does not
meet Jetty's 8 KiB request-line limit; the schema API, ``/admin/luke`` and
the admin information and status APIs are ``GET``. Never ``/update`` nor
any API that changes a core. Solr's ``read`` permission covers
``/select`` whatever the method.

What reaches Solr is built by Silene (see :mod:`app.adapters.solr.syntax`):
no Solr parameter is ever taken from the public, ``defType=edismax``,
``q.op=AND``, ``mm``, ``qf`` and ``uf`` are fixed on every query, macro
expansion is off (``expandMacros=false``), the user text is escaped, and
every restriction is a ``term`` filter query.

Solr has no ``index.max_result_window``: Silene applies its own,
:attr:`SolrAdapter.MAX_RESULT_WINDOW`, reported as ``max_depth`` and
enforced on every search. The OAI-PMH harvest pages with ``cursorMark``
on ``(datestamp, tie-breaker, uniqueKey)``, never with a deep ``start``.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx

from app.adapters.base import AliasLayout
from app.adapters.http_engine import (
    _DEFAULT_FAILURE_THRESHOLD,
    _DEFAULT_MAX_CONCURRENT_REQUESTS,
    _DEFAULT_OPEN_SECONDS,
    _DEFAULT_RETRY_CAP_SECONDS,
    _DEFAULT_RETRY_DEADLINE_SECONDS,
    HttpEngineAdapter,
    _parse_major_version,
    _record_backend_error,
)
from app.adapters.solr import schema as solr_schema
from app.adapters.solr.syntax import (
    MATCH_ALL,
    MATCH_NOTHING,
    SolrParams,
    any_term,
    at_least,
    at_most,
    checked_field,
    escape_text,
    exists,
    missing,
    period_end,
    period_start,
    prefix_query,
    prefix_text,
    scope_filters,
    term_query,
    window,
)
from app.config.models import (
    AppConfig,
    QueryFieldsConfig,
    check_backend_url,
    check_solr_name,
)
from app.connectors.contracts import (
    MAX_CHECKPOINT_TEXT,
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
from app.connectors.detection import solr_system_finding
from app.connectors.errors import ConnectorError
from app.errors import AppError
from app.mappers.schema_mapper import source_value
from app.network.egress import AddressScope, SourceClient
from app.publication.scope import AuthorizedQuery, AuthorizedSuggestion, PublicationScope

if TYPE_CHECKING:  # pragma: no cover
    from app.config.models import BackendAuthConfig

# Major versions this adapter speaks to (the registry qualifies 9.11 and
# 10.1, lot L2-S-b).
SUPPORTED_MAJOR_VERSIONS = frozenset({9, 10})
# Solr's internal fields, never part of a backend document.
_INTERNAL_FIELDS = frozenset({"_version_", "_root_", "_nest_path_", "_nest_parent_"})
# A cursorMark is base64 (Solr's "totem"); anything else is refused. Its
# length is bounded by what an OAI-PMH resumption token carries.
_CURSOR_CHARS = re.compile(r"[A-Za-z0-9+/=_-]+")
_FORM = "application/x-www-form-urlencoded"
# Solr's answers when a search is larger than it accepts: the form body
# over ``formdataUploadLimitInKB`` (2 MiB by default: 400 with this
# message, or 413 from a proxy), or more boolean clauses than
# ``maxBooleanClauses`` (1024 by default: a 500 naming ``maxClauseCount``).
_FORM_LIMIT_MARK = "exceeds upload limit"
_CLAUSE_LIMIT_MARK = "maxClauseCount"


def _valid_cursor(mark: Any) -> bool:
    return isinstance(mark, str) and (
        mark == "*" or (len(mark) <= MAX_CHECKPOINT_TEXT and bool(_CURSOR_CHARS.fullmatch(mark)))
    )


def _solr_name(name: str) -> bool:
    try:
        check_solr_name(name)
    except ValueError:
        return False
    return True


def _wire(payload: Any, *path: str) -> Any:
    """``payload[path[0]][path[1]]...``, ``None`` when a level is missing."""
    current = payload
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


class SolrAdapter(HttpEngineAdapter):
    """A Solr core or collection read directly (``backend.type: solr``)."""

    # Deepest ``start + rows`` Silene asks of Solr. Solr has no
    # ``max_result_window``: without a bound, a deep page costs the engine
    # a sort of every match. The same value Elasticsearch ships with.
    MAX_RESULT_WINDOW = 10_000
    _PRODUCT = "Solr"

    def __init__(
        self,
        base_url: str,
        index: str,
        client: SourceClient | None = None,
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
        max_concurrent_requests: int = _DEFAULT_MAX_CONCURRENT_REQUESTS,
        failure_threshold: int = _DEFAULT_FAILURE_THRESHOLD,
        open_seconds: float = _DEFAULT_OPEN_SECONDS,
        address_scope: AddressScope = "auto",
        live: bool = False,
    ) -> None:
        for name, check, value in (
            ("backend.url", check_backend_url, base_url),
            ("backend.index", check_solr_name, index),
        ):
            try:
                check(value)
            except ValueError as exc:
                raise AppError("invalid_parameter", str(exc), {"field": name}, 400) from exc
        if auth_config is not None and auth_config.mode == "api_key":
            raise AppError(
                "invalid_parameter",
                "Solr has no API-key scheme: use backend.auth basic or bearer",
                {"field": "backend.auth.mode"},
                400,
            )
        self.index = index
        self.query_fields = query_fields or QueryFieldsConfig()
        self.tiebreaker = self.query_fields.tiebreaker or "id"
        self.id_field = id_field
        self.search_fields = list(
            search_fields if search_fields is not None else AppConfig().effective_search_fields()
        )
        self.max_buckets_per_facet = max(1, int(max_buckets_per_facet))
        # Read from the schema on first use; ``""`` is "no uniqueKey".
        self._unique_key: str | None = None
        # Suggestion field -> matched whole (untokenized), read once.
        self._whole_value: dict[str, bool] = {}
        # Solr serves everything under its ``/solr`` context path.
        self.solr_url = base_url.rstrip("/") + "/solr"
        super().__init__(
            base_url,
            client,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            retry_backoff_seconds=retry_backoff_seconds,
            retry_backoff_cap_seconds=retry_backoff_cap_seconds,
            retry_deadline_seconds=retry_deadline_seconds,
            auth_config=auth_config,
            max_concurrent_requests=max_concurrent_requests,
            failure_threshold=failure_threshold,
            open_seconds=open_seconds,
            address_scope=address_scope,
            live=live,
        )

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------

    def _core_url(self, handler: str) -> str:
        return f"{self.solr_url}/{self.index}/{handler}"

    def _get(self, url: str, params: list[tuple[str, str]], message: str) -> Any:
        """``GET`` (probes: schema, Luke, admin information), checked, decoded."""
        response = self._request(
            "GET", url, params=[*params, ("wt", "json")], headers=self._outgoing_headers()
        )
        return self._object(response, message)

    def _object(self, response: httpx.Response, message: str) -> Any:
        self._ensure_ok(response, message)
        body = self._json(response)
        if not isinstance(body, dict):
            _record_backend_error("bad_gateway")
            raise ConnectorError("invalid_data", "Backend returned an unexpected answer")
        return body

    @staticmethod
    def _too_large(response: httpx.Response) -> str | None:
        """Which of Solr's size limits refused this search, if one did."""
        status = response.status_code
        if status == 413:
            return "request_size"
        if status not in {400, 500}:
            return None
        try:
            message = _wire(response.json(), "error", "msg")
        except ValueError:
            return None
        if not isinstance(message, str):
            return None
        if status == 400 and _FORM_LIMIT_MARK in message:
            return "request_size"
        if status == 500 and _CLAUSE_LIMIT_MARK in message:
            return "boolean_clauses"
        return None

    def _select(self, params: SolrParams, message: str = "Backend search failed") -> Any:
        """``POST /select`` with a form body: still a read (lot L2-S review).

        A ``GET`` puts every parameter in the request line, which Jetty
        caps at 8 KiB: ten filter values of 256 accented letters, or a
        publication scope of a hundred collections, were refused. The form
        body is bounded by ``formdataUploadLimitInKB`` (2 MiB by default),
        which Silene's own input limits stay far below.
        """
        response = self._request(
            "POST",
            self._core_url("select"),
            content=urlencode([*params.items, ("wt", "json")]).encode("ascii"),
            headers={**self._outgoing_headers(), "content-type": _FORM},
        )
        limit = self._too_large(response)
        if limit is not None:
            # The publication scope and the caller's values together are
            # larger than this Solr accepts: neither alone is to blame.
            _record_backend_error("backend_rejected_request")
            raise ConnectorError(
                "unsupported",
                "This request is larger than this source accepts "
                "(Solr's request size or boolean clause limit)",
                {"limit": limit, "status_code": response.status_code},
                code="unsupported_operation",
                status_code=400,
            )
        body = self._object(response, message)
        if _wire(body, "responseHeader", "partialResults"):
            # A shard or a time limit cut the answer short: totals, facets
            # and pages would be silently incomplete.
            _record_backend_error("backend_unavailable")
            raise ConnectorError("unavailable", "Backend returned partial results")
        return body

    @staticmethod
    def _docs(body: Any) -> list[dict[str, Any]]:
        docs = _wire(body, "response", "docs")
        if not isinstance(docs, list):
            _record_backend_error("bad_gateway")
            raise ConnectorError("invalid_data", "Backend returned no result list")
        return [d for d in docs if isinstance(d, dict)]

    @staticmethod
    def _num_found(body: Any) -> tuple[int, bool]:
        found = _wire(body, "response", "numFound")
        if not isinstance(found, int) or isinstance(found, bool):
            _record_backend_error("bad_gateway")
            raise ConnectorError("invalid_data", "Backend returned no result count")
        exact = _wire(body, "response", "numFoundExact")
        return found, exact is not False

    def _document(self, raw: dict[str, Any]) -> Document:
        """A Solr document as a backend document: internals out, ``_id`` in."""
        document = {k: v for k, v in raw.items() if k not in _INTERNAL_FIELDS}
        key = self._unique_key
        if key and document.get(key) is not None:
            document.setdefault("_id", document[key])
        return document

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------

    def unique_key(self) -> str | None:
        """The core's ``uniqueKey`` field (read once), ``None`` without one."""
        if self._unique_key is None:
            body = self._get(self._core_url("schema/uniquekey"), [], "Backend schema lookup failed")
            key = body.get("uniqueKey")
            self._unique_key = key if isinstance(key, str) and key else ""
        return self._unique_key or None

    def _field_types(self) -> dict[str, str]:
        body = self._get(self._core_url("schema/fieldtypes"), [], "Backend schema lookup failed")
        return solr_schema.field_types(body)

    def field_caps(self, fields: list[str]) -> dict[str, dict[str, Any]]:
        """Capabilities of ``fields`` read from the schema (types, doc values).

        ``{field: {"types", "searchable", "aggregatable", "multi_valued"}}``;
        a field the schema does not declare (nor match by a dynamic
        field) is absent.
        """
        wanted = sorted({f for f in fields if f})
        if not wanted:
            return {}
        body = self._get(
            self._core_url("schema/fields"),
            [
                ("fl", ",".join(wanted)),
                ("showDefaults", "true"),
                ("includeDynamic", "true"),
            ],
            "Backend field capabilities lookup failed",
        )
        classes = self._field_types()
        caps: dict[str, dict[str, Any]] = {}
        for entry in solr_schema.schema_fields(body):
            if entry["name"] in wanted:
                caps[entry["name"]] = solr_schema.field_capability(entry, classes)
        return caps

    def scan_fields(self) -> dict[str, Any]:
        """The core's fields, in the mapping shape the wizard reads.

        ``{core: {"mappings": {"properties": {field: {"type": ...}}}}}``:
        the declared fields, plus the fields present in the index (Luke),
        which covers dynamic fields. Dotted names stay flat.
        """
        classes = self._field_types()
        declared = self._get(self._core_url("schema/fields"), [], "Backend mapping lookup failed")
        types: dict[str, str] = {}
        for entry in solr_schema.schema_fields(declared):
            types[entry["name"]] = str(entry.get("type"))
        luke = self._get(
            self._core_url("admin/luke"), [("numTerms", "0")], "Backend mapping lookup failed"
        )
        present = luke.get("fields")
        if isinstance(present, dict):
            for name, info in present.items():
                if isinstance(info, dict) and isinstance(info.get("type"), str):
                    types.setdefault(str(name), info["type"])
        properties = {
            name: {"type": solr_schema.type_name(classes.get(type_, ""))}
            for name, type_ in sorted(types.items())
            if name not in _INTERNAL_FIELDS
        }
        return {self.index: {"mappings": {"properties": properties}}}

    def validate_mapping(self) -> dict[str, Any]:
        return {"status": "ok"}

    # ------------------------------------------------------------------
    # Identification and liveness
    # ------------------------------------------------------------------

    def system_info(self) -> dict[str, Any]:
        """``/solr/admin/info/system``; a URL that is not Solr is ``unsupported_backend``.

        The setup wizard reads it once and has the registry detector judge
        it (decision I-3), then :meth:`describe` checks the version.
        """
        response = self._request(
            "GET",
            f"{self.solr_url}/admin/info/system",
            params={"wt": "json"},
            headers=self._outgoing_headers(),
        )
        status = response.status_code
        if not 200 <= status < 300 and status not in {401, 403, 429} and status < 500:
            # Not found, refused as a bad request, redirected elsewhere:
            # nothing that answers like Solr at this path.
            _record_backend_error("unsupported_backend")
            raise ConnectorError(
                "unsupported",
                "The URL did not answer like Solr at /solr/admin/info/system: backend.url "
                "must be the Solr server URL, such as http://localhost:8983",
                {"expected": "solr", "status_code": status},
                code="unsupported_backend",
            )
        self._ensure_ok(response, "Could not detect backend")
        try:
            body = response.json()
        except ValueError:
            body = None
        self._identify(body)
        return dict(body)

    @staticmethod
    def _identify(body: Any) -> None:
        """The registry's own Solr check (``detect_solr``), or ``unsupported_backend``.

        The whole shape: ``responseHeader.status`` 0, ``mode`` ``std`` or
        ``solrcloud``, ``solr-spec-version`` and ``lucene-spec-version``;
        not any JSON that happens to carry a Solr version.
        """
        if solr_system_finding(body) is None:
            _record_backend_error("unsupported_backend")
            raise ConnectorError(
                "unsupported",
                "The URL did not answer like Solr: its system information is not Solr's",
                {"expected": "solr"},
                code="unsupported_backend",
            )

    def detect(self) -> dict[str, Any]:
        """Check that the URL is a Solr of a supported major version.

        The product check is the ``lucene.solr-spec-version`` of
        ``/solr/admin/info/system`` (decision D-7); a version outside the 9.x
        and 10.x lines is refused, as the Elasticsearch adapter refuses
        a version below its floor.
        """
        return self.describe(self.system_info())

    @classmethod
    def describe(cls, body: dict[str, Any]) -> dict[str, Any]:
        """:meth:`detect` of a system information already read."""
        cls._identify(body)
        number = str(_wire(body, "lucene", "solr-spec-version"))
        major = _parse_major_version(number)
        if major not in SUPPORTED_MAJOR_VERSIONS:
            _record_backend_error("unsupported_backend_version")
            raise ConnectorError(
                "unsupported",
                f"Solr {number} is not supported; supported lines are 9.x and 10.x",
                {"version": number, "supported": "9.x, 10.x"},
                code="unsupported_backend_version",
            )
        mode = body.get("mode")
        return {
            "detected": True,
            "distribution": "solr",
            "version": {
                "number": number,
                "distribution": "solr",
                "lucene": _wire(body, "lucene", "lucene-spec-version"),
                "mode": mode if isinstance(mode, str) else None,
            },
        }

    def _cloud(self) -> bool:
        return self.system_info().get("mode") == "solrcloud"

    def _mode(self) -> str | None:
        """``solrcloud`` or ``std``; ``None`` when the account may not read
        ``/solr/admin/info/system`` (no ``config-read``)."""
        try:
            return "solrcloud" if self._cloud() else "std"
        except ConnectorError as exc:
            if exc.kind == "access_denied":
                return None
            raise

    def health(self) -> dict[str, Any]:
        """The configured core's (or collection's) status, administrators only.

        Without ``config-read`` the node's mode is unknown: the health says
        so and whether the core answers a search, instead of failing.
        """
        mode = self._mode()
        if mode is None:
            return {
                "mode": None,
                "core": self.index,
                "ready": self.ready(),
                "note": "system information not readable by this account (config-read)",
            }
        if mode == "solrcloud":
            body = self._get(
                f"{self.solr_url}/admin/collections",
                [("action", "CLUSTERSTATUS"), ("collection", self.index)],
                "Backend is unavailable",
            )
            collection = _wire(body, "cluster", "collections", self.index)
            health = collection.get("health") if isinstance(collection, dict) else None
            return {"mode": "solrcloud", "collection": self.index, "health": health}
        body = self._get(
            f"{self.solr_url}/admin/cores",
            [("action", "STATUS"), ("core", self.index)],
            "Backend is unavailable",
        )
        status = _wire(body, "status", self.index)
        index = status.get("index") if isinstance(status, dict) else None
        return {
            "mode": "std",
            "core": self.index,
            "loaded": bool(status),
            "num_docs": index.get("numDocs") if isinstance(index, dict) else None,
        }

    def probe_scope(self, scope: PublicationScope) -> None:
        """One scoped ``rows=0`` search, before publication (lot L2-S review).

        Solr counts every term of a query against ``maxBooleanClauses``
        (1024 by default) and caps the form body: a scope of many
        collections and values can be valid for Silene and refused by
        Solr on every request. Raises the adapter's typed error, so the
        capability check refuses to publish what Solr cannot serve.
        """
        params = SolrParams()
        self._base_query(params, None)
        for fq in scope_filters(params, scope):
            params.add("fq", fq)
        params.add("rows", "0")
        self._select(params, "Backend scope check failed")

    def ready(self) -> bool:
        """Can the configured core answer a search now? (empty search)."""
        params = SolrParams()
        self._base_query(params, None)
        params.add("rows", "0")
        try:
            self._select(params, "Backend is unavailable")
        except AppError:
            return False
        return True

    def list_sources(self) -> list[str]:
        """Cores (standalone) or collections and aliases (SolrCloud)."""
        if self._cloud():
            listed = self._get(
                f"{self.solr_url}/admin/collections",
                [("action", "LIST")],
                "Backend collection list failed",
            )
            names = {str(c) for c in listed.get("collections") or [] if isinstance(c, str)}
            aliases = self._get(
                f"{self.solr_url}/admin/collections",
                [("action", "LISTALIASES")],
                "Backend alias list failed",
            )
            found = aliases.get("aliases")
            names |= {str(a) for a in found} if isinstance(found, dict) else set()
            return sorted(names)
        body = self._get(
            f"{self.solr_url}/admin/cores",
            [("action", "STATUS"), ("indexInfo", "false")],
            "Backend core list failed",
        )
        status = body.get("status")
        return sorted(str(name) for name in status) if isinstance(status, dict) else []

    def alias_layout(self, identifier_field: str | None) -> AliasLayout:
        """Collections behind the configured name (DP-10).

        A standalone core is a single index: Solr has no alias outside
        SolrCloud. In SolrCloud, a collection alias may route to several
        collections; those without the identifier field are named. An
        account that may not list aliases gets "not verified".
        """
        mode = self._mode()
        if mode is None:
            return AliasLayout(indices=None)
        if mode == "std":
            return AliasLayout(indices=(self.index,))
        response = self._request(
            "GET",
            f"{self.solr_url}/admin/collections",
            params={"action": "LISTALIASES", "wt": "json"},
            headers=self._outgoing_headers(),
        )
        if response.status_code in {401, 403}:
            return AliasLayout(indices=None)
        self._ensure_ok(response, "Backend alias lookup failed")
        target = _wire(self._json(response), "aliases", self.index)
        if not isinstance(target, str) or not target:
            return AliasLayout(indices=(self.index,))
        indices = tuple(sorted({t.strip() for t in target.split(",") if t.strip()}))
        if not all(_solr_name(name) for name in indices):
            # A name Silene would not write into a URL itself: nothing
            # behind the alias is read, and it is "not verified".
            return AliasLayout(indices=None)
        if not identifier_field or len(indices) < 2:
            return AliasLayout(indices=indices)
        checked_field(identifier_field)
        missing_identifier: list[str] = []
        for collection in indices:
            body = self._get(
                f"{self.solr_url}/{collection}/schema/fields",
                [("fl", identifier_field), ("includeDynamic", "true")],
                "Backend field capabilities lookup failed",
            )
            if not any(e["name"] == identifier_field for e in solr_schema.schema_fields(body)):
                missing_identifier.append(collection)
        return AliasLayout(indices=indices, missing_identifier=tuple(missing_identifier))

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def _field(self, public_name: str) -> str:
        return checked_field(self.query_fields.backend_field(public_name))

    @staticmethod
    def _base_query(
        params: SolrParams, text: str | None, query_fields: list[str] | None = None
    ) -> None:
        """``q`` and the parser settings Silene fixes on every query (D-7).

        User text goes to ``edismax``; ``mm=100%`` and an explicit ``qf``
        override whatever the core's ``/select`` handler declares as
        defaults, and ``uf=-*`` forbids field qualifiers even if escaping
        missed one. Without text, the query is the standard parser's
        match-all, ``*:*``, written by Silene alone.
        """
        if text:
            params.add("q", text)
            params.add("defType", "edismax")
            params.add("q.op", "AND")
            params.add("mm", "100%")
            params.add("uf", "-*")
            params.add("qf", " ".join(query_fields or ()))
        else:
            params.add("q", MATCH_ALL)
            params.add("defType", "lucene")
            if text is not None:
                # Only whitespace: nothing to search for, nothing matches.
                params.add("fq", MATCH_NOTHING)
        params.add("echoParams", "none")
        # Solr expands ``${name}`` and ``${name:default}`` in every request
        # parameter before parsing it (macro expansion, on by default): a
        # filter value or a record id such as ``${x:other-id}`` would be
        # rewritten by Solr, not taken literally (lot L2-S-c).
        params.add("expandMacros", "false")

    def _search_fields(self) -> list[str]:
        if not self.search_fields:
            raise ConnectorError(
                "invalid_configuration",
                "No field is approved for search (publication.fields).",
                status_code=500,
            )
        out: list[str] = []
        for raw in self.search_fields:
            name, _, boost = raw.partition("^")
            if boost and not re.fullmatch(r"[0-9]+(\.[0-9]+)?", boost):
                raise ConnectorError(
                    "invalid_configuration",
                    "A search field boost cannot be used with Solr",
                    {"field": raw},
                    status_code=500,
                )
            out.append(checked_field(name) + (f"^{boost}" if boost else ""))
        return out

    def _sort(self, sort_name: str | None) -> str:
        """Sort clause ending with the tie-breaker, so pages stay stable."""
        tiebreak = checked_field(self.tiebreaker)
        resolved = self.query_fields.sort_backend_field(sort_name)
        if resolved is None:
            return f"score desc,{tiebreak} asc"
        backend, order = resolved
        backend = checked_field(backend)
        if backend == tiebreak:
            return f"{backend} {order}"
        return f"{backend} {order},{tiebreak} asc"

    def _check_depth(self, start: int, rows: int) -> None:
        if start + rows > self.MAX_RESULT_WINDOW:
            raise ConnectorError(
                "unsupported",
                "Deep pagination is not supported by this source",
                {"max_depth": self.MAX_RESULT_WINDOW, "requested": start + rows},
                code="unsupported_operation",
                status_code=400,
            )

    def _translate(
        self, authorized: AuthorizedQuery, *, rows: int | None = None, facets: bool = True
    ) -> SolrParams:
        query = authorized.query
        params = SolrParams()
        if query.q:
            self._base_query(params, escape_text(query.q), self._search_fields())
        else:
            self._base_query(params, None)
        # The publication scope first, never optional (SEC-04).
        for fq in scope_filters(params, authorized.scope):
            params.add("fq", fq)
        for name, values in query.filters.items():
            params.add("fq", any_term(params, self._field(name), values))
        if query.has_digital is not None:
            params.add("fq", term_query(self._field("has_digital"), query.has_digital))
        if query.has_iiif is not None:
            params.add("fq", term_query(self._field("has_iiif"), query.has_iiif))
        # Interval overlap on the normalized date fields, as in the
        # Elasticsearch adapter: [start, end] meets [date_from, date_to].
        if query.date_to:
            params.add("fq", at_most(self.query_fields.date_start, period_end(query.date_to)))
        if query.date_from:
            params.add("fq", at_least(self.query_fields.date_end, period_start(query.date_from)))
        size = query.page_size if rows is None else rows
        start = (query.page - 1) * query.page_size
        self._check_depth(start, size)
        params.add("sort", self._sort(query.sort))
        params.add("start", str(start))
        params.add("rows", str(size))
        params.add("fl", "*")
        if facets and query.facets:
            limit = self.max_buckets_per_facet
            facet_block = {
                facet: {
                    "type": "terms",
                    "field": self._field(facet),
                    "limit": max(1, int(limit)),
                    "mincount": 1,
                    "sort": {"count": "desc"},
                    # SolrCloud: exact counts across shards (a no-op on a
                    # single core).
                    "refine": True,
                }
                for facet in query.facets
            }
            # The JSON Request API's ``json`` parameter, not ``json.facet``:
            # Solr reads the ``json.*`` shorthands only with macro
            # expansion on, and ignores them silently with it off.
            params.add("json", json.dumps({"facet": facet_block}, separators=(",", ":")))
        return params

    def translate_query(self, query: AuthorizedQuery) -> dict[str, Any]:
        """The Solr request for ``query`` (admin debugging only)."""
        return {
            "handler": f"/{self.index}/select",
            "params": self._translate(query).as_dict(),
        }

    @staticmethod
    def _facet_counts(body: Any, names: list[str]) -> dict[str, dict[str, int]]:
        """``{facet: {value: count}}`` from a JSON Facet API answer."""
        facets = body.get("facets") if isinstance(body, dict) else None
        out: dict[str, dict[str, int]] = {}
        for name in names:
            block = facets.get(name) if isinstance(facets, dict) else None
            buckets = block.get("buckets") if isinstance(block, dict) else None
            counts: dict[str, int] = {}
            for bucket in buckets or []:
                if not isinstance(bucket, dict) or "val" not in bucket:
                    continue
                value = bucket["val"]
                key = ("true" if value else "false") if isinstance(value, bool) else str(value)
                counts[key] = int(bucket.get("count") or 0)
            out[name] = counts
        return out

    def search(self, query: AuthorizedQuery) -> SearchPage:
        self.unique_key()
        body = self._select(self._translate(query))
        documents = tuple(self._document(d) for d in self._docs(body))
        total, exact = self._num_found(body)
        facets = self._facet_counts(body, query.query.facets) if query.query.facets else {}
        return SearchPage(documents=documents, total=total, total_exact=exact, facets=facets)

    def get_facets(self, query: AuthorizedQuery) -> FacetCounts:
        """Facet counts only (``rows=0``): the ``/v1/facets`` endpoint."""
        body = self._select(self._translate(query, rows=0), "Backend facet lookup failed")
        return self._facet_counts(body, query.query.facets)

    def _matches_whole_value(self, field: str) -> bool:
        """Is ``field`` untokenized (a string), so a prefix is of its whole value?"""
        if field not in self._whole_value:
            cap = self.field_caps([field]).get(field)
            self._whole_value[field] = bool(cap and cap.get("exact"))
        return self._whole_value[field]

    def suggest(self, suggestion: AuthorizedSuggestion) -> list[Document]:
        """Documents whose suggestion field starts with the prefix.

        On an untokenized field (``StrField``...), the whole value starts
        with the prefix as typed, spaces included (the ``prefix`` parser,
        literal): Elasticsearch's ``match_phrase_prefix`` on a ``keyword``.
        On tokenized text, every word of the prefix is required, the last
        one as a prefix (``edismax`` on that field only, words escaped):
        unlike Elasticsearch's phrase prefix, the words need not be
        adjacent nor in order. Only the field itself leaves Solr; the
        caller maps the public value.
        """
        text = prefix_text(suggestion.prefix)
        if not text:
            return []
        field = checked_field(suggestion.backend_field)
        params = SolrParams()
        if self._matches_whole_value(field):
            self._base_query(params, None)
            params.add("fq", prefix_query(field, suggestion.prefix))
        else:
            self._base_query(params, text, [field])
        for fq in scope_filters(params, suggestion.scope):
            params.add("fq", fq)
        params.add("rows", str(max(1, min(int(suggestion.limit) * 2, 50))))
        params.add("fl", field)
        body = self._select(params, "Backend suggest failed")
        return [self._document(d) for d in self._docs(body)]

    # ------------------------------------------------------------------
    # Record lookup
    # ------------------------------------------------------------------

    def _lookup(self, field: str, value: str, scope: PublicationScope, rows: int) -> list[Any]:
        params = SolrParams()
        self._base_query(params, None)
        params.add("fq", term_query(field, value))
        for fq in scope_filters(params, scope):
            params.add("fq", fq)
        params.add("rows", str(rows))
        params.add("fl", "*")
        return self._docs(self._select(params, "Backend record lookup failed"))

    def get_record(self, record_id: str, scope: PublicationScope) -> Document | None:
        """The record published under ``record_id`` within ``scope``, or ``None``.

        Looked up on ``id_field`` first, then on the core's ``uniqueKey``
        for records without an ``id_field`` value, so one record never
        answers under two identifiers. Both lookups carry the scope
        (SEC-03): out of scope and missing are the same ``None``.
        """
        key = self.unique_key()
        if self.id_field:
            docs = self._lookup(self.id_field, record_id, scope, rows=2)
            if len(docs) > 1:
                _record_backend_error("bad_gateway")
                raise ConnectorError(
                    "invalid_data", "Several backend documents share this record id"
                )
            if docs:
                return self._document(docs[0])
            if not key or key == self.id_field:
                return None
        if not key:
            return None
        docs = self._lookup(key, record_id, scope, rows=1)
        if not docs:
            return None
        document = self._document(docs[0])
        if self.id_field and source_value(document, self.id_field, None) not in (None, ""):
            return None  # published under its own id, which did not match
        return document

    # ------------------------------------------------------------------
    # Harvest (OAI-PMH): cursorMark, never a deep start
    # ------------------------------------------------------------------

    def begin(
        self, scope: PublicationScope, window: SyncWindow, *, datestamp_field: str, page_size: int
    ) -> HarvestSession:
        return HarvestSession(
            scope=scope,
            window=window,
            datestamp_field=datestamp_field,
            page_size=max(1, int(page_size)),
        )

    def _harvest_params(self, session: HarvestSession, mark: str, rows: int, fl: str) -> SolrParams:
        key = self.unique_key()
        if not key:
            raise ConnectorError(
                "invalid_configuration",
                "OAI-PMH over Solr needs a uniqueKey in the schema (cursorMark).",
                status_code=500,
            )
        stamp = checked_field(session.datestamp_field)
        tiebreak = checked_field(self.tiebreaker)
        params = SolrParams()
        self._base_query(params, None)
        params.add("fq", exists(stamp))
        # A record without a tie-breaker has no place in the total order
        # (review, finding 2): not harvestable (DP-4).
        params.add("fq", exists(tiebreak))
        params.add(
            "fq",
            window(stamp, session.window.from_inclusive, session.window.until_exclusive),
        )
        for fq in scope_filters(params, session.scope):
            params.add("fq", fq)
        sort = [f"{stamp} asc", f"{tiebreak} asc"]
        if key not in {stamp, tiebreak}:
            sort.append(f"{checked_field(key)} asc")
        params.add("sort", ",".join(sort))
        params.add("rows", str(rows))
        params.add("cursorMark", mark)
        params.add("fl", fl)
        return params

    def _cursor_page(
        self, session: HarvestSession, mark: str, rows: int, fl: str
    ) -> tuple[list[dict[str, Any]], str, int]:
        """``(docs, nextCursorMark, numFound)`` of one cursor request."""
        body = self._select(self._harvest_params(session, mark, rows, fl), "Backend harvest failed")
        following = body.get("nextCursorMark")
        if isinstance(following, str) and len(following) > MAX_CHECKPOINT_TEXT:
            # Solr encodes the sort values of the last record: datestamp,
            # tie-breaker and uniqueKey. Long identifiers (URIs, ARKs) can
            # make it longer than a resumption token carries.
            raise ConnectorError(
                "invalid_configuration",
                "A record's harvest position is too long for an OAI-PMH resumption token: "
                "its tie-breaker or uniqueKey value is too long (use the uniqueKey as "
                "tie-breaker, or a shorter identifier field)",
                {"cursor_length": len(following), "max_length": MAX_CHECKPOINT_TEXT},
                status_code=500,
            )
        if not _valid_cursor(following):
            _record_backend_error("bad_gateway")
            raise ConnectorError("invalid_data", "Backend returned no nextCursorMark")
        total, _exact = self._num_found(body)
        return self._docs(body), following, total

    @staticmethod
    def _rejected_checkpoint() -> ConnectorError:
        return ConnectorError(
            "invalid_configuration",
            "The harvest position is not valid for this source",
            code="backend_rejected_request",
        )

    def _resume_mark(self, session: HarvestSession, checkpoint: Checkpoint | None) -> str:
        """The cursorMark a checkpoint stands for.

        A checkpoint is ``(cursorMark, skip)``: resume after the ``skip``-th
        record read from ``cursorMark``. ``skip`` is at most one page, and
        is walked with the cursor too (unique keys only), never ``start``.
        """
        if checkpoint is None:
            return "*"
        if (
            len(checkpoint) != 2
            or not _valid_cursor(checkpoint[0])
            or not isinstance(checkpoint[1], int)
            or isinstance(checkpoint[1], bool)
            or not 0 <= checkpoint[1] <= session.page_size
        ):
            raise self._rejected_checkpoint()
        mark, skip = checkpoint[0], checkpoint[1]
        if skip == 0:
            return mark
        key = self.unique_key() or "id"
        docs, following, _ = self._cursor_page(session, mark, skip, checked_field(key))
        if len(docs) < skip:
            raise self._rejected_checkpoint()
        return following

    def next(self, session: HarvestSession, checkpoint: Checkpoint | None) -> HarvestPage:
        """The page after ``checkpoint``, by ``cursorMark``.

        Records are ordered by ``(datestamp, tie-breaker, uniqueKey)`` and
        filtered on the datestamp window in Solr. The page is read as
        ``page_size - 1`` records and then one more, so the last two
        records carry a cursorMark of their own: resuming after either
        (the OAI provider reads one record ahead) costs no extra request.
        Any other record resumes from the page's mark plus its position.
        """
        mark = self._resume_mark(session, checkpoint)
        stamp = session.datestamp_field
        fl = f"*,{checked_field(stamp)}"
        size = session.page_size
        head_rows = size - 1 if size > 1 else size
        docs, following, total = self._cursor_page(session, mark, head_rows, fl)
        checkpoints: list[Checkpoint] = [(mark, i + 1) for i in range(len(docs))]
        if docs:
            checkpoints[-1] = (following, 0)
        if size > 1 and len(docs) == head_rows and following != mark:
            more, after, _ = self._cursor_page(session, following, 1, fl)
            docs += more
            checkpoints += [(after, 0)] * len(more)
        items: list[HarvestItem] = []
        for doc, position in zip(docs, checkpoints, strict=True):
            datestamp = source_value(doc, stamp)
            if not isinstance(datestamp, str):
                _record_backend_error("bad_gateway")
                raise ConnectorError("invalid_data", "Backend returned a record without datestamp")
            items.append(
                HarvestItem(document=self._document(doc), datestamp=datestamp, checkpoint=position)
            )
        return HarvestPage(items=tuple(items), total=total)

    def datestamp_stats(self, datestamp_field: str, scope: PublicationScope) -> dict[str, Any]:
        """Earliest datestamp (ISO instant) and count of records without one, in scope."""
        stamp = checked_field(datestamp_field)
        earliest_params = SolrParams()
        self._base_query(earliest_params, None)
        earliest_params.add("fq", exists(stamp))
        for fq in scope_filters(earliest_params, scope):
            earliest_params.add("fq", fq)
        earliest_params.add("sort", f"{stamp} asc")
        earliest_params.add("rows", "1")
        earliest_params.add("fl", stamp)
        docs = self._docs(self._select(earliest_params))
        earliest = source_value(docs[0], stamp) if docs else None
        missing_params = SolrParams()
        self._base_query(missing_params, None)
        missing_params.add("fq", missing(stamp))
        for fq in scope_filters(missing_params, scope):
            missing_params.add("fq", fq)
        missing_params.add("rows", "0")
        count, _exact = self._num_found(self._select(missing_params))
        return {"earliest": earliest if isinstance(earliest, str) else None, "missing": count}

    def record_datestamp(self, document: dict[str, Any], datestamp_field: str) -> Any | None:
        """The datestamp the lists announce for ``document`` (its stored value).

        Read again from Solr by ``uniqueKey`` when the document does not
        carry it (a doc-values-only field is not returned by ``fl=*``).
        """
        value = source_value(document, datestamp_field)
        if isinstance(value, str):
            return value
        key = self.unique_key()
        doc_id = document.get("_id")
        if not key or not isinstance(doc_id, str):
            return None
        stamp = checked_field(datestamp_field)
        params = SolrParams()
        self._base_query(params, None)
        params.add("fq", term_query(key, doc_id))
        params.add("rows", "1")
        params.add("fl", stamp)
        docs = self._docs(self._select(params, "Backend datestamp lookup failed"))
        found = source_value(docs[0], stamp) if docs else None
        return found if isinstance(found, str) else None

    # ------------------------------------------------------------------
    # Capabilities (CON-06)
    # ------------------------------------------------------------------

    def capabilities(self) -> Capabilities:
        """What the core can serve, read from its schema (CON-06).

        Enumeration needs a ``uniqueKey`` (``cursorMark`` sorts on it);
        totals are exact (``numFoundExact``); the depth is Silene's own
        :attr:`MAX_RESULT_WINDOW`, Solr having none.
        """
        key = self.unique_key()
        return Capabilities(
            text_search=True,
            lookup=True,
            filters=True,
            facets=True,
            sorts=True,
            suggest=True,
            date_range=True,
            enumeration=key is not None,
            exact_totals=True,
            deletions=False,
            max_depth=self.MAX_RESULT_WINDOW,
            visibility="predicate",
            evidence=(
                "product=solr",
                f"unique_key={key or 'none'}",
                f"max_depth={self.MAX_RESULT_WINDOW} (Silene limit; Solr has no result window)",
            ),
        )
