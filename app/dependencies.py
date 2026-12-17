from __future__ import annotations

import logging
import sys
import threading
import time
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from fastapi import Request

from app.adapters.base import BackendAdapter
from app.adapters.factory import build_adapter
from app.auth.api_keys import ApiKeyManager
from app.config.credential_binding import bind_backend_credentials
from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.connectors.contracts import Capabilities
from app.errors import AppError
from app.jobs.executor import Job, JobExecutor, JobRepository
from app.mappers.schema_mapper import MappingHealthService, SchemaMapper
from app.publication.policy import PublicationPolicy
from app.publication.revision import publication_body, with_revision
from app.query_policy.engine import QueryPolicyEngine
from app.rate_limit.inflight import InflightLimiter
from app.rate_limit.limiter import InMemoryRateLimiter
from app.rate_limit.lockout import PublicAuthLockout
from app.rate_limit.redis_limiter import RedisRateLimiter, build_rate_limiter
from app.runtime_paths import (
    get_home_dir,
    get_mirror_db_path,
    get_state_db_path,
    resolve_bootstrap_admin_key,
)
from app.storage.sqlite_store import SQLiteStore
from app.store.environment import LOCK_FILE, InstanceLock, require_local_home
from app.store.mirror import MirrorStore

if TYPE_CHECKING:  # pragma: no cover - type-only
    from app.adapters.mirror.records import MirrorRecordView
    from app.publication.level_check import AssessmentRecord
    from app.sync.task import MirrorSyncTask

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
    # The configuration this snapshot was built from (decision DP-12):
    # request code reads it, never the shared manager, so a reload never
    # shows a request a new configuration beside its old adapter.
    config: AppConfig
    store: SQLiteStore
    api_keys: ApiKeyManager
    rate_limiter: _RateLimiter
    login_rate_limiter: _RateLimiter
    mapper: SchemaMapper
    mapping_health: MappingHealthService
    policy: QueryPolicyEngine
    adapter: BackendAdapter
    # The configuration revision ``config`` is (OPS-01, I-11): a request
    # pinned on this snapshot, and a job submitted under it, carry it.
    # ``None`` before revision 1 exists.
    config_revision: int | None = None
    # Publication epoch this snapshot belongs to (decision DP-12). It moves
    # only by swapping in a new snapshot, under the reload lock, so a
    # request always pins a state and its epoch together.
    epoch: int = 0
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


def _live(adapter: BackendAdapter) -> BackendAdapter:
    """``adapter`` as the one the public surfaces read: it publishes the gauges (F3)."""
    go_live = getattr(adapter, "go_live", None)
    if callable(go_live):
        go_live()
    return adapter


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
        config=config,
        config_revision=config_manager.revision,
        store=store,
        api_keys=ApiKeyManager(store, bootstrap_key),
        rate_limiter=rate_limiter,
        login_rate_limiter=login_rate_limiter,
        mapper=SchemaMapper(config),
        mapping_health=MappingHealthService(),
        policy=QueryPolicyEngine(config),
        adapter=_live(build_adapter(config)),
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


# The state a request was given when it started (decision DP-12), and the
# publication epoch at that moment. Set by :meth:`Container.pin`.
_pinned: ContextVar[ContainerState | None] = ContextVar("silene_pinned", default=None)


class PublicationChanged(AppError):
    """The publication was restricted while this request ran (DP-12, OPS-02)."""

    def __init__(self) -> None:
        super().__init__(
            "publication_changed",
            "The publication changed while this request was served; retry",
            status_code=503,
            headers={"Retry-After": "1"},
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
        # Public requests in flight per subject (decision I-61): one for the
        # process, so a place taken before a reload is given back to it.
        self.public_inflight = InflightLimiter()
        # Last support-level assessment (decision I-2), for the dashboard;
        # ``None`` until a publication check or "check now" runs.
        self.support_assessment: AssessmentRecord | None = None
        # (adapter, capabilities, retry-after deadline) — see source_capabilities.
        self._capabilities: tuple[object, Capabilities | None, float] | None = None
        # Built on first use, over the state database (I-4).
        self._jobs: JobExecutor | None = None
        self._mirror: MirrorStore | None = None
        self._instance_lock: InstanceLock | None = None
        # The desktop launcher's loopback bind address (decision I-28): set
        # in memory by app.desktop only, never from the environment or the
        # configuration. None for every other process.
        self._desktop_loopback_bind: str | None = None

    @property
    def desktop_loopback_bind(self) -> str | None:
        """The loopback address the desktop launcher serves on, else ``None`` (I-28)."""
        return self._desktop_loopback_bind

    def mark_desktop_launcher(self, host: str) -> None:
        """Record that :mod:`app.desktop` serves this process on ``host`` (I-28).

        Called by the launcher alone, before uvicorn starts, once it has
        checked that ``host`` is a loopback literal; checked again here.
        """
        from app.auth.session_cookie import is_loopback_literal

        if not is_loopback_literal(host):
            raise ValueError(f"{host!r} is not a loopback address")
        self._desktop_loopback_bind = host

    def close_data(self) -> None:
        """Stop the jobs and close every database handle of this process.

        The desktop launcher's restart (decision I-33): its server has
        stopped; a prepared restore is switched in next, which renames
        the databases (impossible on Windows while a handle is open).
        :meth:`reopen` reads everything again afterwards.
        """
        with self._reload_lock:
            jobs, self._jobs = self._jobs, None
            if jobs is not None:
                jobs.stop()
            self.release_store()
            self._mirror = None
            self._state.store.close_all()
            _close_adapter(self._state.adapter)

    def reopen(self) -> None:
        """Read the configuration and the databases again, from disk (I-33)."""
        with self._reload_lock:
            config_manager = ConfigManager(require_existing=False)
            self._state = _build_state(config_manager)
            self._public_lockout = _build_public_lockout(config_manager.config)
            self.support_assessment = None
            self._capabilities = None

    def release_store(self) -> None:
        """Close the mirror store and free the instance lock.

        For the desktop launcher once its server has stopped (decision
        I-29): nothing of this process keeps the home locked.
        """
        with self._reload_lock:
            if self._mirror is not None and not self._mirror.closed:
                self._mirror.close()
            if self._instance_lock is not None:
                self._instance_lock.release()

    @staticmethod
    def refuse_imports() -> None:
        """Imports write only to Silene's own store (decisions D-1, D-2, I-15).

        Nothing writes to an external engine. Outside mirror mode
        (``backend.type: mirror``), running or uploading a source answers
        ``409 imports_unavailable``.
        """
        raise AppError(
            "imports_unavailable",
            "Imports write to Silene's own store, read in mirror mode only "
            "(backend.type: mirror). An engine read directly is never written to.",
            status_code=409,
        )

    @property
    def mirror_store(self) -> MirrorStore:
        """The store Silene owns (decision D-1), opened on first use.

        Opening checks what D-1 requires: SQLite 3.37+ with FTS5, a
        ``SILENE_HOME`` on a local disk, and one process per home (the
        instance lock is then held for the life of the process).
        """
        if not self.config_manager.config.mirror_mode:
            self.refuse_imports()
        with self._reload_lock:
            current = self._mirror
            path = get_mirror_db_path()
            if current is None or current.closed or current.path != path:
                home = get_home_dir()
                require_local_home(home)
                if self._instance_lock is None:
                    self._instance_lock = InstanceLock(home / LOCK_FILE)
                self._instance_lock.acquire()
                if current is not None and not current.closed:
                    current.close()
                current = MirrorStore(path)
                self._mirror = current
            return current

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
        """The request's pinned snapshot, else the live one (DP-12)."""
        pinned = _pinned.get()
        return pinned if pinned is not None else self._state

    @property
    def config(self) -> AppConfig:
        """The configuration of :attr:`state` (what request code reads)."""
        return self.state.config

    @config.setter
    def config(self, value: AppConfig) -> None:
        """Make ``value`` live without a reload (tests, bootstrap)."""
        self.state.config_manager._config = value
        self._state = replace(self._state, config=value)

    @property
    def publication_epoch(self) -> int:
        """Moves on every change that may restrict what is published
        (publication block, key status, capabilities or rotation): a request
        that started before it is not answered (decision DP-12)."""
        return self._state.epoch

    def bump_publication_epoch(self) -> None:
        """Something that may restrict publication changed (DP-12)."""
        with self._reload_lock:
            self._state = replace(self._state, epoch=self._state.epoch + 1)

    def pin(self) -> Token[ContainerState | None]:
        """Freeze the state for the current request (decision DP-12).

        Every ``container`` read in this context (config, policy, adapter,
        mapper, publication) then comes from one snapshot. The adapter is
        leased so a reload drains it before closing it.
        """
        state = self._state
        lease = getattr(state.adapter, "lease", None)
        if callable(lease):
            lease()
        return _pinned.set(state)

    def unpin(self, token: Token[ContainerState | None]) -> None:
        pinned = _pinned.get()
        _pinned.reset(token)
        if pinned is not None:
            release = getattr(pinned.adapter, "release", None)
            if callable(release):
                release()

    def revalidate(self) -> None:
        """Refuse to answer when publication was restricted since :meth:`pin`.

        Called by data routes right before they emit a body (OPS-02):
        ``503 publication_changed`` with ``Retry-After: 1``.
        """
        pinned = _pinned.get()
        if pinned is not None and pinned.epoch != self._state.epoch:
            raise PublicationChanged()

    # --- Pass-through attribute access for back-compat -----------------
    @property
    def config_manager(self) -> ConfigManager:
        return self.state.config_manager

    @property
    def store(self) -> SQLiteStore:
        return self.state.store

    @store.setter
    def store(self, value: SQLiteStore) -> None:
        self._state = replace(self._state, store=value)

    @property
    def jobs(self) -> JobExecutor:
        """The job executor (decision I-4): one for the life of the container.

        Built on first use: jobs left ``running`` by a previous process
        become ``failed (interrupted)`` then, once. Its repository follows
        the live state database, so a configuration reload never replaces
        it (nor interrupts, nor runs twice, the job it is running).
        """
        with self._reload_lock:
            current = self._jobs
            if current is None:
                current = JobExecutor(
                    JobRepository(lambda: self._state.store),
                    factories={"mirror_sync": self._sync_task, "backup": self._backup_task},
                    config_revision=lambda: self._state.config_revision,
                    # Stopped by "stop the synchronisations" (L6-g); backups run.
                    haltable={"mirror_sync"},
                )
                self._jobs = current
            return current

    @staticmethod
    def _backup_task(job: Job) -> Any:
        from app.maintenance.backups import BackupTask

        return BackupTask(job.params)

    def _sync_task(self, job: Job) -> MirrorSyncTask:
        from app.sync.task import MirrorSyncTask

        # The worker thread reads the live configuration, never a request's.
        return MirrorSyncTask(
            job, store=self.mirror_store, config=lambda: self._state.config_manager.config
        )

    @property
    def record_view(self) -> SchemaMapper | MirrorRecordView:
        """How the public surfaces read a document as a published Record.

        Direct mode maps the engine's document; mirror mode reads the stored
        projection back through the live publication's display approval.
        """
        config = self.state.config
        if config.mirror_mode:
            from app.adapters.mirror.records import MirrorRecordView

            return MirrorRecordView(config.publication)
        return self.state.mapper

    @property
    def api_keys(self) -> ApiKeyManager:
        return self.state.api_keys

    @api_keys.setter
    def api_keys(self, value: ApiKeyManager) -> None:
        self._state = replace(self._state, api_keys=value)

    @property
    def rate_limiter(self) -> _RateLimiter:
        return self.state.rate_limiter

    @rate_limiter.setter
    def rate_limiter(self, value: _RateLimiter) -> None:
        self._state = replace(self._state, rate_limiter=value)

    @property
    def login_rate_limiter(self) -> _RateLimiter:
        return self.state.login_rate_limiter

    @login_rate_limiter.setter
    def login_rate_limiter(self, value: _RateLimiter) -> None:
        self._state = replace(self._state, login_rate_limiter=value)

    @property
    def mapper(self) -> SchemaMapper:
        return self.state.mapper

    @mapper.setter
    def mapper(self, value: SchemaMapper) -> None:
        self._state = replace(self._state, mapper=value)

    @property
    def mapping_health(self) -> MappingHealthService:
        return self.state.mapping_health

    @property
    def policy(self) -> QueryPolicyEngine:
        return self.state.policy

    @policy.setter
    def policy(self, value: QueryPolicyEngine) -> None:
        self._state = replace(self._state, policy=value)

    @property
    def publication(self) -> PublicationPolicy:
        """The publication boundary for the live configuration (lot L1)."""
        return PublicationPolicy(self.state.config)

    @property
    def adapter(self) -> BackendAdapter:
        return self.state.adapter

    @adapter.setter
    def adapter(self, value: BackendAdapter) -> None:
        self._state = replace(self._state, adapter=value)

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
        return self.state.last_purge_state

    # --- Atomic reload -------------------------------------------------
    @property
    def config_revision(self) -> int | None:
        """The configuration revision of :attr:`state` (OPS-01, OPS-02)."""
        return self.state.config_revision

    def reload(
        self,
        config: AppConfig,
        *,
        expected: AppConfig | None = None,
        note: RevisionNote | None = None,
    ) -> None:
        """Swap to ``config``, written first as a new revision (``note``).

        With ``expected``, a compare-and-swap: refused (``409 conflict``)
        when the live configuration is no longer ``expected``, so a change
        prepared from a stale base (e.g. checked against the index while an
        emergency suspension landed) can never undo the newer one. The
        revision store does the same on disk: a revision is only written
        on top of the one this process serves.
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
            # (audit 2026-12, C4) and restore masked "***" secrets. A
            # configuration read from a file on the server (a revision, the
            # seed) carries the credentials stored for its own backend.
            if note is None or not note.from_server_file:
                config = bind_backend_credentials(previous.config_manager.config, config)
            # The revision is the server's: it moves with the publication
            # block, whoever reloads (ETags, OAI tokens; TST-08).
            config = with_revision(previous.config_manager.config, config)
            # Build first, persist second, swap last (audit 2026-12, P2.5):
            # a config that cannot be turned into a working state (bad
            # sqlite_path, missing prod key…) raises here and leaves both
            # the YAML on disk and the live services untouched.
            new_state = _build_state(previous.config_manager, config=config, previous=previous)
            if new_state.store.db_path != previous.store.db_path and self._jobs_unfinished():
                # The executor follows the live state database: a job must
                # not see its own record vanish into another one.
                _close_adapter(new_state.adapter)
                raise AppError(
                    "jobs_unfinished",
                    "A job is not finished: the state database (storage.sqlite_path) "
                    "cannot move before it is",
                    status_code=409,
                )
            try:
                previous.config_manager.save(config, note=note)
            except Exception:
                _close_adapter(new_state.adapter)
                raise
            # The snapshot holds the configuration as saved (secrets moved
            # to their sidecars), the same object the manager now serves.
            epoch = previous.epoch
            if publication_body(previous.config) != publication_body(config):
                # Any publication change may restrict it: requests already
                # running are not answered under the old policy (DP-12).
                epoch += 1
            new_state = replace(
                new_state,
                config=previous.config_manager.config,
                config_revision=previous.config_manager.revision,
                epoch=epoch,
            )
            # Single assignment: readers see either ``previous`` or
            # ``new_state`` — nothing in between.
            self._state = new_state
            new_lockout = _build_public_lockout(config)
            new_lockout.inherit(self._public_lockout)
            self._public_lockout = new_lockout
            # Release the orphaned httpx client so we don't leak FDs, but
            # only once the requests still using it are done (R2.14).
            _retire_adapter(previous.adapter)

    def _jobs_unfinished(self) -> bool:
        jobs = self._jobs
        return jobs is not None and bool(jobs.repository.unfinished())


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
