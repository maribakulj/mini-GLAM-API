from __future__ import annotations

import logging
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from fastapi import Request

from app.adapters.base import BackendAdapter
from app.adapters.factory import build_adapter
from app.auth.api_keys import ApiKeyManager
from app.config.credential_binding import bind_backend_credentials
from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.connectors.contracts import Capabilities
from app.errors import AppError
from app.mappers.schema_mapper import MappingHealthService, SchemaMapper
from app.publication.policy import PublicationPolicy
from app.publication.revision import with_revision
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.limiter import InMemoryRateLimiter
from app.rate_limit.lockout import PublicAuthLockout
from app.rate_limit.redis_limiter import RedisRateLimiter, build_rate_limiter
from app.runtime_paths import get_state_db_path, resolve_bootstrap_admin_key
from app.storage.sqlite_store import SQLiteStore

if TYPE_CHECKING:  # pragma: no cover - type-only
    from app.publication.level_check import AssessmentRecord

logger = logging.getLogger(__name__)


# Type alias shared with the factory: both rate-limiter flavors expose
# ``allow(subject)`` + ``max_requests`` + ``window_seconds`` but have no
# common superclass.
_RateLimiter = InMemoryRateLimiter | RedisRateLimiter


@dataclass(frozen=True)
class ContainerState:
    """Immutable snapshot of every service the request path depends on.

    ``Container.reload()`` builds a new ``ContainerState`` in full, then
    swaps the reference under a lock. Readers who follow the
    ``Container.state`` pointer see either the old snapshot or the new
    one — never a half-applied mix of both. Pre-Sprint-10 the fields
    were mutated one by one on the ``Container`` itself, which let a
    lock-free reader observe e.g. ``new_store`` + ``old_api_keys``.
    """

    config_manager: ConfigManager
    store: SQLiteStore
    api_keys: ApiKeyManager
    rate_limiter: _RateLimiter
    login_rate_limiter: _RateLimiter
    mapper: SchemaMapper
    mapping_health: MappingHealthService
    policy: QueryPolicyEngine
    adapter: BackendAdapter
    # Background-purge snapshot. Lives on the container so /admin/v1/storage/stats
    # never reaches back into ``app.main`` (Sprint 10 cleanup).
    last_purge_state: dict[str, Any] = field(
        default_factory=lambda: {
            "last_run_at": None,
            "sessions_purged": 0,
            "events_purged": 0,
            "errors": 0,
        }
    )


def _inherit_limiter(new: object, old: object) -> None:
    inherit = getattr(new, "inherit", None)
    if callable(inherit):
        inherit(old)


def _build_state(
    config_manager: ConfigManager,
    *,
    config: AppConfig | None = None,
    previous: ContainerState | None = None,
) -> ContainerState:
    """Compose a fresh state snapshot from ``config`` (default: the manager's)."""
    config = config if config is not None else config_manager.config
    store = SQLiteStore(get_state_db_path(config.storage.sqlite_path))
    store.initialize()

    bootstrap_key, generated = resolve_bootstrap_admin_key(config.auth.bootstrap_admin_key)
    if generated and previous is None:
        # Only emit on the initial boot — reloads never re-generate.
        sys.stderr.write(
            "[Silene] Generated a bootstrap admin key (saved to the sidecar file). "
            "Set SILENE_BOOTSTRAP_ADMIN_KEY to pin it across restarts.\n"
        )
    rate_limiter = build_rate_limiter(
        max_requests=config.rate_limit.public_max_requests,
        window_seconds=config.rate_limit.public_window_seconds,
        scope="public",
    )
    login_rate_limiter = build_rate_limiter(
        max_requests=config.rate_limit.admin_login_max_requests,
        window_seconds=config.rate_limit.admin_login_window_seconds,
        scope="admin_login",
    )
    if previous is not None:
        # A reload must not hand every client (or a login brute-forcer)
        # a fresh quota (audit 2026-12, P3.5).
        _inherit_limiter(rate_limiter, previous.rate_limiter)
        _inherit_limiter(login_rate_limiter, previous.login_rate_limiter)
    return ContainerState(
        config_manager=config_manager,
        store=store,
        api_keys=ApiKeyManager(store, bootstrap_key),
        rate_limiter=rate_limiter,
        login_rate_limiter=login_rate_limiter,
        mapper=SchemaMapper(config),
        mapping_health=MappingHealthService(),
        policy=QueryPolicyEngine(config),
        adapter=build_adapter(config),
        # Reuse the previous purge snapshot across reloads: a config
        # reload is not a reason to pretend no purge ever ran.
        last_purge_state=previous.last_purge_state
        if previous is not None
        else {
            "last_run_at": None,
            "sessions_purged": 0,
            "events_purged": 0,
            "errors": 0,
        },
    )


class Container:
    """Indirection over a ``ContainerState`` snapshot.

    Exposes the formerly-direct attributes (``store``, ``api_keys``…) as
    properties that pull from the current ``state`` reference. Swapping
    ``state`` under a lock makes ``Container.reload()`` atomic from any
    lock-free reader's point of view.

    The attribute API is kept so existing call sites (``container.store``,
    ``container.adapter``…) keep working unchanged.
    """

    def __init__(self) -> None:
        self._reload_lock = threading.RLock()
        config_manager = ConfigManager(require_existing=False)
        self._state: ContainerState = _build_state(config_manager)
        self._public_lockout = _build_public_lockout(config_manager.config)
        # Last support-level assessment (decision I-2), for the dashboard;
        # ``None`` until a publication check or "check now" runs.
        self.support_assessment: AssessmentRecord | None = None
        # (adapter, capabilities, retry-after deadline) — see source_capabilities.
        self._capabilities: tuple[object, Capabilities | None, float] | None = None

    @staticmethod
    def refuse_imports() -> None:
        """Imports are frozen until Silene's own store exists (decision D-2).

        They used to write into the index Silene reads; nothing writes to
        an external engine any more. Running a source answers ``409
        imports_unavailable`` until lot L3 retargets the parsers at the
        local store.
        """
        raise AppError(
            "imports_unavailable",
            "Imports are available with Silene's local store (not in this version).",
            status_code=409,
        )

    @property
    def public_lockout(self) -> PublicAuthLockout:
        """Per-IP 401 lockout (Sprint 18). Reloaded with the config."""
        return self._public_lockout

    @public_lockout.setter
    def public_lockout(self, value: PublicAuthLockout) -> None:
        # Tests swap the lockout directly to tighten the threshold.
        self._public_lockout = value

    # --- Atomic reference to the current state -------------------------
    @property
    def state(self) -> ContainerState:
        return self._state

    # --- Pass-through attribute access for back-compat -----------------
    @property
    def config_manager(self) -> ConfigManager:
        return self._state.config_manager

    @property
    def store(self) -> SQLiteStore:
        return self._state.store

    @store.setter
    def store(self, value: SQLiteStore) -> None:
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=value,
            api_keys=self._state.api_keys,
            rate_limiter=self._state.rate_limiter,
            login_rate_limiter=self._state.login_rate_limiter,
            mapper=self._state.mapper,
            mapping_health=self._state.mapping_health,
            policy=self._state.policy,
            adapter=self._state.adapter,
            last_purge_state=self._state.last_purge_state,
        )

    @property
    def api_keys(self) -> ApiKeyManager:
        return self._state.api_keys

    @api_keys.setter
    def api_keys(self, value: ApiKeyManager) -> None:
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=self._state.store,
            api_keys=value,
            rate_limiter=self._state.rate_limiter,
            login_rate_limiter=self._state.login_rate_limiter,
            mapper=self._state.mapper,
            mapping_health=self._state.mapping_health,
            policy=self._state.policy,
            adapter=self._state.adapter,
            last_purge_state=self._state.last_purge_state,
        )

    @property
    def rate_limiter(self) -> _RateLimiter:
        return self._state.rate_limiter

    @rate_limiter.setter
    def rate_limiter(self, value: _RateLimiter) -> None:
        # Tests swap the limiter directly via container.rate_limiter =
        # InMemoryRateLimiter(...). Keep that affordance working; it
        # mutates the current snapshot rather than building a new one.
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=self._state.store,
            api_keys=self._state.api_keys,
            rate_limiter=value,
            login_rate_limiter=self._state.login_rate_limiter,
            mapper=self._state.mapper,
            mapping_health=self._state.mapping_health,
            policy=self._state.policy,
            adapter=self._state.adapter,
            last_purge_state=self._state.last_purge_state,
        )

    @property
    def login_rate_limiter(self) -> _RateLimiter:
        return self._state.login_rate_limiter

    @login_rate_limiter.setter
    def login_rate_limiter(self, value: _RateLimiter) -> None:
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=self._state.store,
            api_keys=self._state.api_keys,
            rate_limiter=self._state.rate_limiter,
            login_rate_limiter=value,
            mapper=self._state.mapper,
            mapping_health=self._state.mapping_health,
            policy=self._state.policy,
            adapter=self._state.adapter,
            last_purge_state=self._state.last_purge_state,
        )

    @property
    def mapper(self) -> SchemaMapper:
        return self._state.mapper

    @mapper.setter
    def mapper(self, value: SchemaMapper) -> None:
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=self._state.store,
            api_keys=self._state.api_keys,
            rate_limiter=self._state.rate_limiter,
            login_rate_limiter=self._state.login_rate_limiter,
            mapper=value,
            mapping_health=self._state.mapping_health,
            policy=self._state.policy,
            adapter=self._state.adapter,
            last_purge_state=self._state.last_purge_state,
        )

    @property
    def mapping_health(self) -> MappingHealthService:
        return self._state.mapping_health

    @property
    def policy(self) -> QueryPolicyEngine:
        return self._state.policy

    @policy.setter
    def policy(self, value: QueryPolicyEngine) -> None:
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=self._state.store,
            api_keys=self._state.api_keys,
            rate_limiter=self._state.rate_limiter,
            login_rate_limiter=self._state.login_rate_limiter,
            mapper=self._state.mapper,
            mapping_health=self._state.mapping_health,
            policy=value,
            adapter=self._state.adapter,
            last_purge_state=self._state.last_purge_state,
        )

    @property
    def publication(self) -> PublicationPolicy:
        """The publication boundary for the live configuration (lot L1)."""
        return PublicationPolicy(self._state.config_manager.config)

    @property
    def adapter(self) -> BackendAdapter:
        return self._state.adapter

    @adapter.setter
    def adapter(self, value: BackendAdapter) -> None:
        self._state = ContainerState(
            config_manager=self._state.config_manager,
            store=self._state.store,
            api_keys=self._state.api_keys,
            rate_limiter=self._state.rate_limiter,
            login_rate_limiter=self._state.login_rate_limiter,
            mapper=self._state.mapper,
            mapping_health=self._state.mapping_health,
            policy=self._state.policy,
            adapter=value,
            last_purge_state=self._state.last_purge_state,
        )

    # Seconds before asking a source whose capabilities were unknown again.
    CAPABILITIES_RETRY_SECONDS = 30.0

    def source_capabilities(self) -> Capabilities | None:
        """What the live source can do (CON-06), measured once per adapter.

        ``None`` when it could not be asked; asked again after
        :attr:`CAPABILITIES_RETRY_SECONDS`. A reload builds a new adapter,
        so a new source is always measured afresh.
        """
        adapter = self.adapter
        cached = self._capabilities
        now = time.monotonic()
        if (
            cached is not None
            and cached[0] is adapter
            and (cached[1] is not None or now < cached[2])
        ):
            return cached[1]
        try:
            caps: Capabilities | None = adapter.capabilities()
        except AppError:
            caps = None
        self._capabilities = (adapter, caps, now + self.CAPABILITIES_RETRY_SECONDS)
        return caps

    @property
    def last_purge_state(self) -> dict[str, Any]:
        return self._state.last_purge_state

    # --- Atomic reload -------------------------------------------------
    def reload(self, config: AppConfig, *, expected: AppConfig | None = None) -> None:
        """Swap to ``config``.

        With ``expected``, a compare-and-swap: refused (``409 conflict``)
        when the live configuration is no longer ``expected``, so a change
        prepared from a stale base (e.g. checked against the index while an
        emergency suspension landed) can never undo the newer one.
        """
        with self._reload_lock:
            previous = self._state
            if expected is not None and previous.config_manager.config is not expected:
                raise AppError(
                    "conflict",
                    "The configuration changed while this change was being prepared; "
                    "reload it and try again",
                    status_code=409,
                )
            # Refuse to carry stored backend credentials to a new origin
            # (audit 2026-12, C4) and restore masked "***" secrets.
            config = bind_backend_credentials(previous.config_manager.config, config)
            # The revision is the server's: it moves with the publication
            # block, whoever reloads (ETags, OAI tokens; TST-08).
            config = with_revision(previous.config_manager.config, config)
            # Build first, persist second, swap last (audit 2026-12, P2.5):
            # a config that cannot be turned into a working state (bad
            # sqlite_path, missing prod key…) raises here and leaves both
            # the YAML on disk and the live services untouched.
            new_state = _build_state(previous.config_manager, config=config, previous=previous)
            try:
                previous.config_manager.save(config)
            except Exception:
                _close_adapter(new_state.adapter)
                raise
            # Single assignment: readers see either ``previous`` or
            # ``new_state`` — nothing in between.
            self._state = new_state
            new_lockout = _build_public_lockout(config)
            new_lockout.inherit(self._public_lockout)
            self._public_lockout = new_lockout
            # Release the orphaned httpx client so we don't leak FDs, but
            # only once the requests still using it are done (R2.14).
            _retire_adapter(previous.adapter)


def _retire_adapter(adapter: Any) -> None:
    retire = getattr(adapter, "retire", None)
    if callable(retire):
        retire()
    else:
        _close_adapter(adapter)


def _close_adapter(adapter: Any) -> None:
    client = getattr(adapter, "client", None)
    if client is not None:
        try:
            client.close()
        except Exception:
            logger.exception("adapter_close_failed")


def _build_public_lockout(config: AppConfig) -> PublicAuthLockout:
    return PublicAuthLockout(
        threshold=config.auth.public_401_lockout_threshold,
        window_seconds=config.auth.public_401_lockout_window_seconds,
    )


container = Container()


def get_container(request: Request) -> Container:
    """FastAPI ``Depends`` flavor of the module-level singleton.

    Prefers ``request.app.state.container`` so tests that swap the
    container on a fresh FastAPI instance don't leak across workers.
    Falls back to the module-level singleton for callers that import
    this helper outside of a request context (CLI, scripts).
    """
    state_container = getattr(request.app.state, "container", None)
    if isinstance(state_container, Container):
        return state_container
    return container
