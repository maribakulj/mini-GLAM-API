from __future__ import annotations

import os
import re
from collections.abc import Iterable
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.env import env_str
from app.network.address import (
    check_allowed_host,
    check_trusted_proxy,
    host_allowed,
    loopback_exception,
    parse_public_base_url,
    public_host,
    public_scheme,
)
from app.publication.models import (
    FIELD_USES,
    FILTER_PARAM_FIELDS,
    FLAG_PARAM_FIELDS,
    STRUCTURAL_FIELDS,
    PublicationConfig,
)

# Type aliases: drive OpenAPI enums and narrow mypy's view of the value.
Criticality = Literal["required", "recommended", "optional"]
CorsMode = Literal["off", "allowlist", "wide_open"]
SameSite = Literal["strict", "lax", "none"]
MappingMode = Literal[
    "direct",
    "constant",
    "split_list",
    "first_non_empty",
    "template",
    "nested_object",
    "date_parser",
    "boolean_cast",
    "url_passthrough",
]
# ``mirror``: the public surfaces read the store Silene owns (decision
# I-15); the engines are read directly, never mirrored (I-5). ``solr``
# reads one Solr core or collection directly (decision D-7, lot L2-S).
BackendType = Literal["elasticsearch", "opensearch", "solr", "mirror"]
BackendAuthMode = Literal["none", "basic", "bearer", "api_key"]
# Sprint 23: deployment shape hint. Pivots default mappings, wizard
# hints, and which optional Record sub-blocks (museum) the mapper
# may populate. ``custom`` means "operator knows what they're doing,
# don't apply any heuristic".
SchemaProfile = Literal["library", "museum", "archive", "custom"]


# Reject typos and stale fields everywhere in the config tree.  Silently
# dropping an unknown key (Pydantic's default) turned renames into latent
# bugs: operators kept editing a field the model no longer read.  "forbid"
# fails config-load fast and makes the mistake visible at ``silene
# check-config`` time.
_StrictModel: ConfigDict = ConfigDict(extra="forbid")


class SecurityProfile(BaseModel):
    model_config = _StrictModel

    allow_empty_query: bool = False
    page_size_default: int = 20
    page_size_max: int = 50
    max_facets: int = 3
    max_buckets_per_facet: int = 20
    max_depth: int = 2000


# Audit 2026-12 (D-3): ``password_env`` / ``token_env`` may only name
# variables meant for backend credentials — otherwise an admin could make
# the service send any process secret (cloud keys, Silene's own signing key)
# to the backend as its password. Allowed: ``SILENE_BACKEND_*`` plus names
# listed at startup in ``SILENE_SECRET_ENV_ALLOWLIST`` (comma-separated).
SECRET_ENV_PREFIX = "SILENE_BACKEND_"  # noqa: S105 - name prefix
_ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]{0,127}$")


def _check_secret_env_name(name: str | None) -> str | None:
    if name is None or name == "":
        return None
    if not _ENV_NAME_RE.match(name):
        raise ValueError(f"invalid environment variable name {name!r}")
    extra = {n.strip() for n in env_str("SECRET_ENV_ALLOWLIST", "").split(",") if n.strip()}
    if not name.startswith(SECRET_ENV_PREFIX) and name not in extra:
        raise ValueError(
            f"{name!r} is not allowed as a backend secret variable: use a name starting "
            f"with {SECRET_ENV_PREFIX} or list it in SILENE_SECRET_ENV_ALLOWLIST"
        )
    return name


_SECRET_FILE_PATTERN = r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}$"  # noqa: S105 - regex


def _read_secret_file(name: str | None) -> str | None:
    if not name:
        return None
    from app.runtime_paths import get_secrets_dir

    try:
        value = (get_secrets_dir() / name).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


class BackendAuthConfig(BaseModel):
    """How the adapter authenticates to the search backend.

    Never store the raw secret in YAML: use an environment variable and
    reference it via ``*_env``. ``ConfigManager.save()`` strips the
    inline ``password``/``token`` fields before writing, so if they
    appear in the in-memory config they never reach disk.
    """

    model_config = _StrictModel

    mode: BackendAuthMode = "none"
    username: str | None = None
    # Inline secrets are accepted (e.g. during a ``PUT /admin/v1/config``
    # round-trip in memory) but always redacted by the manager on save.
    password: str | None = None
    token: str | None = None
    # Preferred indirection: the adapter reads the secret from these env
    # vars at build time.  Values are the *variable name*, not the secret.
    password_env: str | None = Field(default=None, description="Env var name holding the password")
    token_env: str | None = Field(
        default=None, description="Env var name holding the bearer/api_key"
    )
    # Audit 2026-12 (D-5): inline secrets are never written to the YAML,
    # so ``ConfigManager.save`` stores them in a 0600 file under
    # ``SILENE_HOME/secrets`` and references it here. Bare file names only:
    # an admin cannot point the backend credentials at an arbitrary file.
    password_file: str | None = Field(default=None, pattern=_SECRET_FILE_PATTERN)
    token_file: str | None = Field(default=None, pattern=_SECRET_FILE_PATTERN)

    @field_validator("password_env", "token_env")
    @classmethod
    def _restrict_env_names(cls, value: str | None) -> str | None:
        return _check_secret_env_name(value)

    @model_validator(mode="after")
    def _validate_mode(self) -> BackendAuthConfig:
        if self.mode == "basic":
            if not self.username:
                raise ValueError("backend.auth.mode='basic' requires a username")
            if not (self.password or self.password_env or self.password_file):
                raise ValueError(
                    "backend.auth.mode='basic' requires password, password_env or password_file"
                )
        elif self.mode in {"bearer", "api_key"} and not (
            self.token or self.token_env or self.token_file
        ):
            raise ValueError(
                f"backend.auth.mode={self.mode!r} requires token, token_env or token_file"
            )
        return self

    def resolve_password(self) -> str | None:
        if self.password_env:
            return os.getenv(self.password_env)
        return self.password or _read_secret_file(self.password_file)

    def resolve_token(self) -> str | None:
        if self.token_env:
            return os.getenv(self.token_env)
        return self.token or _read_secret_file(self.token_file)


# One index, alias or wildcard pattern per comma-separated part, in the
# characters Elasticsearch accepts and none that could leave the
# ``/{index}/`` path segment (``/``, ``?``, ``#``, ``%``, ``..``,
# whitespace): the name is interpolated into every backend URL (review,
# finding 6).
_INDEX_PART = re.compile(r"[a-z0-9*][a-z0-9._+*-]*")


def check_index_name(value: str) -> str:
    """Return ``value`` if it is a safe index expression, else ``ValueError``."""
    if not value or len(value.encode()) > 255:
        raise ValueError("backend.index must be 1 to 255 bytes long")
    for part in value.split(","):
        if not _INDEX_PART.fullmatch(part):
            raise ValueError(
                "backend.index must be lowercase index, alias or pattern names "
                "(a-z, 0-9, '.', '_', '-', '+', '*'), separated by commas"
            )
    return value


# A Solr core or collection name (Solr's own identifier rule): letters,
# digits, '.', '_' and '-', not starting with '-'. One name, no list or
# pattern: Silene reads one core, or one SolrCloud alias.
_SOLR_NAME = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._-]*")


def check_solr_name(value: str) -> str:
    """Return ``value`` if it is a safe Solr core or collection name, else ``ValueError``."""
    if not value or len(value.encode()) > 255:
        raise ValueError("backend.index must be 1 to 255 bytes long")
    if not _SOLR_NAME.fullmatch(value) or set(value) == {"."}:
        raise ValueError(
            "backend.index must name one Solr core or collection (letters, digits, "
            "'.', '_', '-', not starting with '-')"
        )
    return value


def check_backend_url(value: str) -> str:
    """Return ``value`` if it is a credential-free http(s) URL, else ``ValueError``.

    Credentials in the URL (``https://user:pass@host``) would be exported
    with the configuration and shown in the admin UI (review, finding 14):
    they belong in ``backend.auth``, which is masked and stored apart.
    """
    try:
        parts = urlsplit(value)
        port_ok = parts.port is None or parts.port > 0
    except ValueError as exc:
        raise ValueError(f"backend.url is not a valid URL: {exc}") from None
    if parts.scheme not in {"http", "https"} or not parts.hostname or not port_ok:
        raise ValueError("backend.url must be an http:// or https:// URL with a host")
    if parts.username is not None or parts.password is not None:
        raise ValueError(
            "backend.url must not hold credentials: set them in backend.auth "
            "(basic or bearer), which is masked and stored apart"
        )
    if parts.query or parts.fragment:
        raise ValueError("backend.url must not have a query string or fragment")
    return value


class CircuitBreakerConfig(BaseModel):
    """The breaker towards the source in direct mode (decision I-53, SEC-13).

    Opens after ``failure_threshold`` consecutive unavailable outcomes
    (transport, time-out, 5xx and 429 after retries); refuses every call
    for ``open_seconds``, then lets one trial through.
    """

    model_config = _StrictModel

    failure_threshold: int = Field(default=5, ge=1, le=100)
    open_seconds: float = Field(default=30.0, ge=1, le=600)


class BackendConfig(BaseModel):
    model_config = _StrictModel

    type: BackendType = "elasticsearch"
    # Elasticsearch/OpenSearch: the cluster URL. Solr: the server URL,
    # without the ``/solr`` context path (``http://localhost:8983``).
    url: str = "http://localhost:9200"
    # Elasticsearch/OpenSearch: index, alias or pattern. Solr: the core
    # (standalone) or collection or alias (SolrCloud).
    index: str = "records"
    # Bounded (second review of L8, F4): a zero or negative time-out or
    # deadline would reach the socket as an error, never as a time-out.
    timeout_seconds: float = Field(default=15.0, gt=0, le=600)
    max_retries: int = Field(default=2, ge=0, le=10)
    retry_backoff_seconds: float = Field(default=0.2, ge=0, le=60)
    retry_backoff_cap_seconds: float = Field(default=5.0, ge=0, le=60)
    retry_deadline_seconds: float = Field(default=30.0, gt=0, le=600)
    # Direct mode (decision I-53): calls at the source at once, per process
    # (the effective ceiling is workers x this value), and the breaker.
    max_concurrent_requests: int = Field(default=5, ge=1, le=50)
    circuit_breaker: CircuitBreakerConfig = Field(default_factory=CircuitBreakerConfig)
    # Decision I-60: ``internal`` once the administrator confirmed that a
    # qualified name of the source leads to the institution's network
    # (intranet with split DNS). ``auto``: the class comes from the name
    # (literal address, localhost, no dot, .local, .internal, .home.arpa:
    # internal; any other name: public).
    address_scope: Literal["auto", "internal"] = "auto"
    auth: BackendAuthConfig = Field(default_factory=BackendAuthConfig)

    @model_validator(mode="after")
    def _mirror_reads_no_engine(self) -> BackendConfig:
        """``mirror`` has no URL, index, credentials nor source load: refuse them (I-15, I-53).

        Compared with the defaults, not with the keys given: a saved
        configuration writes every field back.
        """
        if self.type == "mirror":
            given = [
                name
                for name in ("url", "index", "max_concurrent_requests", "address_scope")
                if getattr(self, name) != type(self).model_fields[name].default
            ]
            # The store is local: no source to protect (I-53).
            if self.circuit_breaker != CircuitBreakerConfig():
                given.append("circuit_breaker")
            if self.auth.mode != "none":
                given.append("auth")
            if given:
                raise ValueError(
                    "backend.type 'mirror' reads Silene's own store: remove backend."
                    + ", backend.".join(given)
                )
        return self

    @model_validator(mode="after")
    def _declared_perimeter(self) -> BackendConfig:
        """A literal address is its own class (decision I-60).

        A reserved one (cloud metadata, link-local...) is refused here,
        before any connection; ``internal`` with a public literal address
        contradicts itself.
        """
        if self.type == "mirror":
            return self
        from app.network.egress import classify, host_of, literal_address

        literal = literal_address(host_of(self.url))
        if literal is None:
            return self
        found = classify(literal)
        if found == "refused":
            raise ValueError(
                "backend.url is a reserved address (link-local, cloud metadata, "
                "multicast...): Silene never connects to it"
            )
        if self.address_scope == "internal" and found == "public":
            raise ValueError(
                "backend.address_scope 'internal' contradicts backend.url, a public "
                "address: remove address_scope or correct the address"
            )
        return self

    @model_validator(mode="after")
    def _credentials_only_over_tls(self) -> BackendConfig:
        """CON-05 / I-3: no credentials over plain HTTP, except to loopback."""
        if self.auth.mode != "none":
            from app.connectors.detection import credential_transport_problem

            problem = credential_transport_problem(self.url)
            if problem is not None:
                raise ValueError(f"backend.auth: {problem}")
        return self

    @model_validator(mode="after")
    def _safe_index(self) -> BackendConfig:
        """``index`` is interpolated into every backend URL (review, finding 6)."""
        if self.type == "solr":
            check_solr_name(self.index)
            if urlsplit(self.url).path.rstrip("/").endswith("/solr"):
                raise ValueError(
                    "backend.url for Solr is the server URL without the /solr context "
                    "path, such as http://localhost:8983"
                )
            if self.auth.mode == "api_key":
                raise ValueError(
                    "backend.auth.mode 'api_key' does not exist in Solr: use basic or bearer"
                )
        else:
            check_index_name(self.index)
        return self

    @field_validator("url")
    @classmethod
    def _safe_url(cls, value: str) -> str:
        return check_backend_url(value)


class CacheConfig(BaseModel):
    model_config = _StrictModel

    public_max_age_seconds: int = 60
    enabled: bool = True


class RateLimitConfig(BaseModel):
    model_config = _StrictModel

    public_max_requests: int = 60
    public_window_seconds: int = 60
    # Public requests one subject may have open at once (decision I-61,
    # spec V1 §9.2): past it, 429 concurrency_exceeded at once. Per
    # process, like the ceiling of calls to the source; in direct mode it
    # leaves at least one place of that ceiling to the others.
    public_max_inflight: int = Field(default=2, ge=1, le=20)
    admin_login_max_requests: int = 10
    admin_login_window_seconds: int = 300


class AuthConfig(BaseModel):
    model_config = _StrictModel

    bootstrap_admin_key: str = ""
    admin_cookie_secure: bool = True
    admin_cookie_samesite: SameSite = "strict"
    admin_session_ttl_hours: int = 12
    # Idle timeout: kick admin UI sessions that have not seen any
    # request for ``admin_session_idle_timeout_minutes``. 0 disables
    # the check (legacy behaviour). Sprint 18 default: 15 minutes.
    admin_session_idle_timeout_minutes: int = 15
    # Max sequential 401s a public-API caller may trigger before Silene
    # starts refusing *every* subsequent request from the same IP
    # with 429 for ``public_401_lockout_window_seconds``. Set to 0
    # to disable the lockout entirely.
    public_401_lockout_threshold: int = 20
    public_401_lockout_window_seconds: int = 300


class NetworkConfig(BaseModel):
    """Network publication of a server install (spec V1 §4.2, I-13, I-16).

    Edited by the network assistant (``/admin/ui/network``) or by hand.
    """

    model_config = _StrictModel

    # The address the public reaches Silene at: ``scheme://host[:port]``,
    # no path. Once set, every generated link (OAI-PMH baseURL, links shown
    # by the console) is built on it, never on the request's Host header;
    # only its host and ``allowed_hosts`` are answered, plus a loopback
    # name from the machine itself without relay headers (I-17);
    # ``400 invalid_host`` otherwise. HSTS is sent when it is https and
    # the request arrived over https (I-18). Silene does not terminate TLS
    # (I-13): https requires a reverse proxy declared in ``trusted_proxies``.
    public_base_url: str | None = None
    # Trust X-Forwarded-For / X-Forwarded-Proto only from these hops: IP
    # addresses or networks (CIDR). Empty (the default) ignores them from
    # everyone; ["*"] only when nothing but the proxy can reach Silene.
    # ``Forwarded`` (RFC 7239) is never read.
    trusted_proxies: list[str] = Field(default_factory=list)
    # Further host names answered from any peer (wildcards allowed, e.g.
    # ``*.example.org``; ``localhost`` too, for a published Docker port).
    # Empty with no ``public_base_url``: any Host is answered, fine on a
    # workstation only.
    allowed_hosts: list[str] = Field(default_factory=list)

    @field_validator("public_base_url")
    @classmethod
    def _check_public_base_url(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        return parse_public_base_url(value)

    @field_validator("trusted_proxies")
    @classmethod
    def _check_trusted_proxies(cls, value: list[str]) -> list[str]:
        checked = [check_trusted_proxy(v) for v in value if v.strip()]
        if "*" in checked and len(checked) > 1:
            raise ValueError("network.trusted_proxies: '*' trusts every peer and stands alone")
        return list(dict.fromkeys(checked))

    @field_validator("allowed_hosts")
    @classmethod
    def _check_allowed_hosts(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(check_allowed_host(v) for v in value if v.strip()))

    @property
    def public_scheme(self) -> str | None:
        return public_scheme(self.public_base_url) if self.public_base_url else None

    def effective_allowed_hosts(self) -> list[str]:
        """The ``Host`` values answered from any peer; empty means every one."""
        if not self.public_base_url:
            return list(self.allowed_hosts)
        names = [public_host(self.public_base_url), *self.allowed_hosts]
        return list(dict.fromkeys(names))

    def admits_host(
        self, host_header: str | None, peer: str | None, header_names: Iterable[str]
    ) -> bool:
        """Whether a request with this ``Host``, raw TCP peer and headers is answered.

        ``peer`` is the TCP peer before any ``X-Forwarded-For`` rewrite.
        The loopback exception (I-17) applies only once a public address
        is declared: without one, nothing changes.
        """
        allowed = self.effective_allowed_hosts()
        if not allowed or host_allowed(host_header, allowed):
            return True
        return bool(self.public_base_url) and loopback_exception(host_header, peer, header_names)


class CorsConfig(BaseModel):
    model_config = _StrictModel

    mode: CorsMode = "off"
    allow_origins: list[str] = Field(default_factory=list)

    @field_validator("mode", mode="before")
    @classmethod
    def _yaml_off_is_a_string(cls, value: object) -> object:
        # YAML 1.1 (PyYAML) reads a bare ``mode: off`` as boolean False,
        # which every shipped example used to do. Map exactly that case
        # back to the literal; ``True`` stays an error.
        return "off" if value is False else value

    allow_methods: list[str] = Field(default_factory=lambda: ["GET"])
    allow_headers: list[str] = Field(default_factory=lambda: ["x-api-key", "content-type"])


class MirrorConfig(BaseModel):
    """The store Silene owns (decisions D-1, D-2), read when ``backend.type: mirror``.

    ``visibility_max_age_hours``: a full reconciliation of identifiers and
    visibility must succeed at least this often, or the publication is
    suspended (I-6, SEC-05); it can only be lowered from 24.
    """

    model_config = ConfigDict(extra="forbid")

    max_records: int = Field(default=300_000, ge=1, le=5_000_000)
    visibility_max_age_hours: int = Field(default=24, ge=1, le=24)
    # Re-read this much before the previous harvest's responseDate (SYN-04).
    overlap_seconds: int = Field(default=300, ge=0, le=86_400)
    page_size: int = Field(default=200, ge=1, le=1_000)


class StorageConfig(BaseModel):
    model_config = _StrictModel

    sqlite_path: str = "data/silene_state.sqlite3"
    # Retention knobs for the background purge task. Set to 0 to disable.
    usage_events_retention_days: int = 30
    purge_interval_seconds: int = 3600


class FieldMapping(BaseModel):
    model_config = _StrictModel

    source: str | None = None
    mode: MappingMode = "direct"
    constant: str | None = None
    sources: list[str] = Field(default_factory=list)
    separator: str = ";"
    template: str | None = None
    # Mode ``template`` only. Explicit allowlist of backend field names
    # the Python ``Template`` may substitute. When empty the mapper
    # falls back to the names literally referenced by the template
    # string itself, which keeps legacy configs working while still
    # refusing to echo any other backend field (Sprint 18 hardening).
    allowed_fields: list[str] = Field(default_factory=list)
    criticality: Criticality = "optional"


class MaintenanceConfig(BaseModel):
    """Day-to-day operation switches (decision D-8)."""

    model_config = _StrictModel

    # Outbound call to GitHub's release API. Off by default: Silene makes
    # no external connection the operator did not turn on (spec V1 §9.3).
    release_check: bool = False


class OaiConfig(BaseModel):
    """Outbound OAI-PMH provider (``/v1/oai``).

    Off by default (audit 2026-12, C3): when enabled the endpoint needs
    the ``oai`` capability (a harvester key, or ``oai`` in
    ``publication.anonymous_capabilities``), serves the publication scope
    only and shares the public rate limit (lot L1).
    """

    model_config = _StrictModel

    enabled: bool = False
    # Backend date field that carries each record's OAI datestamp. Used
    # for from/until filtering, harvest ordering and the <datestamp>
    # element alike (phase 2, R2.4). ``None`` → the direct source of the
    # ``timestamps.updated_at`` mapping rule.
    datestamp_field: str | None = None
    # Identify (phase 2, R2.8). ``repository_identifier`` is the domain-like
    # name used in ``oai:<repository_identifier>:<local id>`` identifiers
    # (oai-identifier scheme); ``admin_email`` is mandatory in OAI-PMH.
    # Both are required once ``enabled`` is true (decision DP-8).
    repository_name: str | None = Field(default=None, max_length=200)
    repository_identifier: str | None = None
    admin_email: str | None = None
    # Decision DP-9. Over a search engine read directly, an incremental
    # harvest is complete only if the indexer stamps each record when it
    # becomes visible (or refreshes before stamping): Silene cannot see a
    # record that is written with an older datestamp after a harvest
    # passed it. Enabling OAI-PMH in direct mode requires the operator to
    # acknowledge that; the mirror (lot L3) will not need it.
    direct_completeness_acknowledged: bool = False

    @model_validator(mode="before")
    @classmethod
    def _refuse_base_url(cls, data: Any) -> Any:
        # Decision I-16: one public address, declared once.
        if isinstance(data, dict) and "base_url" in data:
            raise ValueError(
                "oai.base_url was removed (decision I-16): the OAI-PMH baseURL is "
                "network.public_base_url followed by /v1/oai. Delete oai.base_url and "
                "declare the public address in network.public_base_url"
            )
        return data

    @field_validator("repository_identifier")
    @classmethod
    def _check_repository_identifier(cls, value: str | None) -> str | None:
        pattern = r"^[A-Za-z][A-Za-z0-9-]*(\.[A-Za-z][A-Za-z0-9-]*)+$"
        if value is not None and (len(value) > 253 or not re.match(pattern, value)):
            raise ValueError(
                "oai.repository_identifier must be a domain-like name such as "
                "'collections.example.org' (OAI identifier scheme)"
            )
        return value

    @field_validator("admin_email")
    @classmethod
    def _check_admin_email(cls, value: str | None) -> str | None:
        if value is not None and not re.match(
            r"^[^@\s<>]{1,64}@[^@\s<>]{1,190}\.[^@\s<>]+$", value
        ):
            raise ValueError("oai.admin_email is not a valid e-mail address")
        return value

    @model_validator(mode="after")
    def _require_identity_when_enabled(self) -> OaiConfig:
        if self.enabled:
            missing = [
                name for name in ("repository_identifier", "admin_email") if not getattr(self, name)
            ]
            if missing:
                raise ValueError(f"oai.enabled requires oai.{' and oai.'.join(missing)}")
        return self

    @field_validator("datestamp_field")
    @classmethod
    def _check_datestamp_field(cls, value: str | None) -> str | None:
        if value is not None and not re.match(r"^[A-Za-z0-9@][A-Za-z0-9_.@-]{0,127}$", value):
            raise ValueError(f"oai.datestamp_field: invalid backend field name {value!r}")
        return value


# Public filter parameters accepted by ``QueryPolicyEngine``.
_BACKEND_FIELD_RE = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9_.@-]{0,127}$")


class QueryFieldsConfig(BaseModel):
    """How public query parameters translate into backend field names.

    Audit 2026-12 (P3.1): public names (``type``, ``subject``,
    ``title_asc`` …) used to reach Elasticsearch verbatim, so a filter or
    sort only worked when the index used exactly the public schema, and
    ``simple_query_string`` searched ``*`` (every field, including
    internal ones). Every backend field name is now declared here.
    """

    model_config = _StrictModel

    # Public filter / facet / sort field → backend field. Identity when
    # absent (e.g. map ``title`` → ``title.keyword`` for sorting on ES 8).
    fields: dict[str, str] = Field(default_factory=dict)
    # Interval-overlap date filtering targets these two fields; the
    # ``date_asc`` / ``date_desc`` sorts use ``date_sort``.
    date_start: str = "date.start"
    date_end: str = "date.end"
    date_sort: str = "date.start"
    # Unique keyword field appended to every sort (``search_after``
    # needs a total order). ``None`` → the backend source of the public
    # ``id``. Never ``_id``: ES 8 rejects fielddata on it by default.
    tiebreaker: str | None = None

    def backend_field(self, public_name: str) -> str:
        """Backend field for a public filter / facet / sort name."""
        return self.fields.get(public_name, public_name)

    def sort_backend_field(self, sort_name: str | None) -> tuple[str, str] | None:
        """``(backend field, order)`` of a symbolic sort; ``None`` for relevance.

        ``<field>_asc`` / ``<field>_desc``; any other allowlisted name is a
        bare field sorted ascending. ``date`` uses ``date_sort`` unless
        ``fields`` maps it explicitly.
        """
        if not sort_name or sort_name == "relevance":
            return None
        if sort_name.endswith("_desc"):
            name, order = sort_name[:-5], "desc"
        elif sort_name.endswith("_asc"):
            name, order = sort_name[:-4], "asc"
        else:
            name, order = sort_name, "asc"
        if name == "date" and name not in self.fields:
            return self.date_sort, order
        return self.backend_field(name), order

    @model_validator(mode="after")
    def _validate_names(self) -> QueryFieldsConfig:
        single = [self.date_start, self.date_end, self.date_sort]
        single += [self.tiebreaker] if self.tiebreaker else []
        single += list(self.fields.values())
        bad = [name for name in single if not _BACKEND_FIELD_RE.match(name)]
        if bad:
            raise ValueError(f"query_fields: invalid backend field name(s): {bad}")
        return self


def search_fields_from_mapping(mapping: dict[str, FieldMapping]) -> list[str]:
    """Backend sources referenced by ``mapping`` — the default ``q`` targets."""
    out: list[str] = []
    for rule in mapping.values():
        names = [rule.source] if rule.source else []
        names += list(rule.sources)
        if rule.mode == "template":
            names += list(rule.allowed_fields)
        for name in names:
            if name and name not in out and _BACKEND_FIELD_RE.match(name):
                out.append(name)
    return out


class AppConfig(BaseModel):
    model_config = _StrictModel

    @model_validator(mode="before")
    @classmethod
    def _refuse_proxy_block(cls, data: Any) -> Any:
        # Decision I-16: no silent migration of a renamed block.
        if isinstance(data, dict) and "proxy" in data:
            raise ValueError(
                "the 'proxy' block was renamed 'network' (decision I-16): rename the "
                "key to network (public_base_url, trusted_proxies and allowed_hosts "
                "keep their names)"
            )
        return data

    backend: BackendConfig = Field(default_factory=BackendConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    # Sprint 23: selects the default mapping heuristic and which
    # optional sub-blocks of Record the mapper is allowed to populate.
    # "library" keeps the pre-S23 behaviour.
    schema_profile: SchemaProfile = "library"
    # Sprint 30: deployment-wide default language for the admin UI and
    # public landing page. Individual visitors can still override via
    # the ``?lang=`` query, ``silene_lang`` cookie or ``Accept-Language``
    # header; this field only kicks in when none of those express a
    # preference. ``None`` → fall back to ``SILENE_DEFAULT_LANG`` env →
    # English (the historical behaviour).
    default_language: Literal["en", "fr"] | None = None
    security_profile: str = "prudent"
    profiles: dict[str, SecurityProfile] = Field(
        default_factory=lambda: {
            "prudent": SecurityProfile(),
            "standard": SecurityProfile(page_size_max=100, max_facets=5, max_buckets_per_facet=50),
        }
    )
    auth: AuthConfig = Field(default_factory=AuthConfig)
    network: NetworkConfig = Field(default_factory=NetworkConfig)
    cors: CorsConfig = Field(default_factory=CorsConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)
    oai: OaiConfig = Field(default_factory=OaiConfig)
    mirror: MirrorConfig = Field(default_factory=MirrorConfig)
    maintenance: MaintenanceConfig = Field(default_factory=MaintenanceConfig)
    # What leaves Silene, for whom and how (spec V1 §8, lot L1).
    publication: PublicationConfig = Field(default_factory=PublicationConfig)
    query_fields: QueryFieldsConfig = Field(default_factory=QueryFieldsConfig)
    mapping: dict[str, FieldMapping] = Field(
        default_factory=lambda: {
            "id": FieldMapping(source="id", mode="direct", criticality="required"),
            "type": FieldMapping(source="type", mode="direct", criticality="required"),
            "title": FieldMapping(source="title", mode="direct"),
            "description": FieldMapping(source="description", mode="direct"),
            "creators": FieldMapping(source="creator_csv", mode="split_list", separator=";"),
        }
    )

    @model_validator(mode="after")
    def _share_leaves_a_place(self) -> AppConfig:
        # Decision I-61: one subject alone never fills the ceiling of calls
        # to the source, save a ceiling of one.
        if self.backend.type != "mirror":
            ceiling = self.backend.max_concurrent_requests
            bound = max(1, ceiling - 1)
            if self.rate_limit.public_max_inflight > bound:
                raise ValueError(
                    f"rate_limit.public_max_inflight ({self.rate_limit.public_max_inflight}) "
                    f"must stay at most {bound}: one caller must leave a place of "
                    f"backend.max_concurrent_requests ({ceiling}) to the others"
                )
        return self

    @property
    def mirror_mode(self) -> bool:
        """The public surfaces read Silene's own store (decision I-15)."""
        return self.backend.type == "mirror"

    def effective_tiebreaker(self) -> str:
        if self.query_fields.tiebreaker:
            return self.query_fields.tiebreaker
        rule = self.mapping.get("id")
        if rule is not None and rule.mode == "direct" and rule.source:
            return rule.source
        return "id"

    def effective_id_field(self) -> str | None:
        """Backend field holding the published record id, if one can be named.

        ``None`` when the ``id`` rule is not a plain field copy (template,
        literal...) or reads ``_id``: records are then looked up by ``_id``.
        """
        rule = self.mapping.get("id")
        if rule is None:
            return "id"
        if rule.mode == "direct" and rule.source and not rule.source.startswith("_"):
            return rule.source
        return None

    def effective_oai_datestamp_field(self) -> str | None:
        if self.oai.datestamp_field:
            return self.oai.datestamp_field
        rule = self.mapping.get("timestamps.updated_at")
        if rule is not None and rule.mode == "direct" and rule.source:
            return rule.source
        return None

    def effective_search_fields(self) -> list[str]:
        """Backend sources of the fields approved for ``search`` (never ``*``).

        A field that is not published must not influence results (SEC-03):
        only the sources of search-approved fields are queried.
        """
        approved = set(self.publication.uses("search"))
        return search_fields_from_mapping(
            {name: rule for name, rule in self.mapping.items() if name in approved}
        )

    def mapped_source(self, public_field: str) -> str | None:
        """Backend field a public field is a plain copy of, if any."""
        rule = self.mapping.get(public_field)
        if rule is None or not rule.source:
            return None
        if rule.mode in {"direct", "split_list", "boolean_cast", "date_parser"}:
            return rule.source
        return None

    def suggest_source(self) -> tuple[str, str] | None:
        """``(public field, backend field)`` read by ``/v1/suggest``, if one is approved."""
        for name in self.publication.uses("suggest"):
            source = self.mapped_source(name)
            if source:
                return name, source
        return None

    def resolved_query_fields(self) -> QueryFieldsConfig:
        """``query_fields`` with every approved filter/facet/sort name resolved.

        Public names used to fall back to themselves as backend field names,
        so a default facet aggregated an unpublished backend field (audit V1).
        Every approved name now has an explicit backend field: a declared
        translation or the source of its mapping rule.
        """
        fields = dict(self.query_fields.fields)
        for param in self._approved_params():
            if param not in fields:
                source = self._param_source(param)
                if source:
                    fields[param] = source
        return self.query_fields.model_copy(
            update={"fields": fields, "tiebreaker": self.effective_tiebreaker()}
        )

    def _param_source(self, param: str) -> str | None:
        record_field = FILTER_PARAM_FIELDS.get(param) or FLAG_PARAM_FIELDS.get(param) or param
        return self.mapped_source(record_field)

    def _approved_params(self) -> list[str]:
        return self.publication.approved_params()

    @property
    def allowed_sorts(self) -> list[str]:
        """Derived from ``publication.fields`` (sort)."""
        return self.publication.allowed_sorts()

    @property
    def allowed_facets(self) -> list[str]:
        """Derived from ``publication.fields`` (facet)."""
        return self.publication.allowed_facets()

    @property
    def allowed_include_fields(self) -> list[str]:
        """Derived from ``publication.fields`` (display)."""
        names = self.publication.uses("display")
        return list(dict.fromkeys([*sorted(STRUCTURAL_FIELDS), *names]))

    @model_validator(mode="after")
    def _validate_cross_references(self) -> AppConfig:
        # Security profile must exist in the profiles dict. Pydantic handles
        # the token-level validation (publication.status, cors.mode, samesite,
        # criticality, mapping mode) via Literal aliases; this validator
        # covers the constraints that span multiple fields.
        # In direct mode only (DP-9): on the mirror the datestamp is the
        # commit time in Silene's store (I-7, I-15).
        if self.oai.enabled and not self.mirror_mode:
            if self.effective_oai_datestamp_field() is None:
                raise ValueError(
                    "oai.enabled requires a datestamp field: set oai.datestamp_field or map "
                    "timestamps.updated_at directly to a backend date field"
                )
            if not self.oai.direct_completeness_acknowledged:
                raise ValueError(
                    "oai.enabled over a search engine read directly requires "
                    "oai.direct_completeness_acknowledged: true. Incremental harvests are "
                    "complete only if your indexer stamps each record when it becomes "
                    "visible; see 'OAI-PMH in direct mode' in the README."
                )
        if self.security_profile not in self.profiles:
            raise ValueError(
                f"security_profile {self.security_profile!r} is not defined in "
                f"profiles (known: {sorted(self.profiles)})"
            )
        # Browsers ignore `SameSite=None` unless the cookie is also marked
        # Secure. Accepting the combination `none` + secure=false silently
        # leaves the admin session cookie unusable in real browsers — refuse
        # it up-front so the operator finds out at config-load time.
        if self.auth.admin_cookie_samesite == "none" and not self.auth.admin_cookie_secure:
            raise ValueError(
                "auth.admin_cookie_samesite='none' requires admin_cookie_secure=true; "
                "set both or pick 'lax'/'strict'"
            )
        self._validate_network()
        self._validate_publication_fields()
        # Required/recommended mapping rules must declare a source (or sources
        # for first_non_empty, or a constant/template) — otherwise they can
        # never succeed.
        for name, rule in self.mapping.items():
            if rule.criticality in {"required", "recommended"}:
                has_source = bool(rule.source)
                has_sources = bool(rule.sources)
                has_constant = rule.constant is not None
                has_template = rule.template is not None
                if not (has_source or has_sources or has_constant or has_template):
                    raise ValueError(
                        f"mapping[{name!r}] is {rule.criticality} but declares "
                        "no source/sources/constant/template"
                    )
        return self

    def _validate_network(self) -> None:
        """An https public address needs its proxy and secure cookies (I-13)."""
        if self.network.public_scheme != "https":
            return
        if not self.network.trusted_proxies:
            raise ValueError(
                "network.public_base_url is https, but Silene does not terminate TLS "
                "(decision I-13): declare the reverse proxy that does in "
                "network.trusted_proxies"
            )
        if not self.auth.admin_cookie_secure:
            raise ValueError(
                "network.public_base_url is https: auth.admin_cookie_secure must be true "
                "so the console session cookie never travels in clear"
            )

    def _validate_publication_fields(self) -> None:
        """Every approved use must be one Silene can honour (spec V1 §8.2)."""
        pub = self.publication
        mapped = STRUCTURAL_FIELDS | set(self.mapping)
        heads = {k.split(".", 1)[0] for k in self.mapping if "." in k}
        unknown = sorted(n for n in pub.fields if n not in mapped and n not in heads)
        if unknown:
            raise ValueError(f"publication.fields names fields absent from mapping: {unknown}")
        problems: list[str] = []
        for param in self._approved_params():
            if not (self.query_fields.fields.get(param) or self._param_source(param)):
                problems.append(
                    f"{param!r} needs a backend field: map it directly or declare "
                    f"query_fields.fields.{param}"
                )
        for name in pub.uses("search"):
            rule = self.mapping.get(name)
            if rule is None or not search_fields_from_mapping({name: rule}):
                problems.append(f"{name!r} is approved for search but has no backend source")
        suggest = pub.uses("suggest")
        if suggest and self.suggest_source() is None:
            problems.append(f"{suggest[0]!r} is approved for suggest but is not a plain copy")
        # A field that is not published serves no other use either (plan
        # V1, L1): a facet, a filter, a sort or a search on it would reveal
        # its values through buckets, counts or order, and suggestions
        # publish them outright.
        for name, usage in pub.fields.items():
            extra = [u for u in FIELD_USES if u != "display" and getattr(usage, u)]
            if extra and not usage.display:
                problems.append(f"{name!r} is approved for {', '.join(extra)} but not for display")
        if problems:
            raise ValueError("publication.fields: " + "; ".join(problems))
        known = set(self._approved_params())
        if "date" in pub.uses("sort"):
            # ``date_asc``/``date_desc`` may name their field explicitly.
            known.add("date")
        stray = sorted(set(self.query_fields.fields) - known)
        if stray:
            raise ValueError(
                f"query_fields.fields translates names no approved use needs: {stray} "
                f"(approved: {sorted(known)})"
            )
