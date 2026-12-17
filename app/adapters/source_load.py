"""The ceiling of calls to the source, per process and effective (decision I-53).

``backend.max_concurrent_requests`` bounds the calls one process has at
the source at once. Several workers each hold their own ceiling: the
effective ceiling towards the source is ``workers x
max_concurrent_requests``. It is written to the log at start and shown
beside the setting in ``/admin/v1/status`` (spec V1 §9.2, "afficher la
valeur effective").
"""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from app.logging import get_logger
from app.runtime_paths import declared_worker_count

if TYPE_CHECKING:  # pragma: no cover
    from app.config.models import AppConfig

logger = get_logger("silene.adapter")

BackendAdapterT = TypeVar("BackendAdapterT")


def source_ceiling(config: AppConfig) -> dict[str, int] | None:
    """Per process, workers and effective; ``None`` when Silene reads its own store."""
    if config.backend.type == "mirror":
        return None
    per_process = config.backend.max_concurrent_requests
    workers = declared_worker_count()
    return {"per_process": per_process, "workers": workers, "effective": per_process * workers}


def log_source_ceiling(config: AppConfig) -> None:
    ceiling = source_ceiling(config)
    if ceiling is not None:
        logger.info("source_concurrency_ceiling", **ceiling)


def log_source_perimeter(config: AppConfig) -> str | None:
    """The pre-flight of the source's name at start (decision I-60); its verdict.

    The name only is resolved, nothing is sent. A qualified name that
    leads to the internal network without confirmation is logged
    (``source_internal_not_confirmed``): the source is then refused,
    ``/v1/readyz`` is not ready and the dashboard proposes to confirm it.
    """
    if config.backend.type == "mirror":
        return None
    from app.network.egress import host_of, preflight

    verdict = preflight(config.backend.url, config.backend.address_scope)
    host = host_of(config.backend.url)
    if verdict == "needs_confirmation":
        logger.warning("source_internal_not_confirmed", host=host)
    elif verdict == "refused":
        logger.warning("source_perimeter_refused", host=host, scope=config.backend.address_scope)
    return verdict


def with_live_ceiling(adapter: BackendAdapterT) -> BackendAdapterT:
    """``adapter`` waiting for its places among the live adapter's, same server.

    A preview of the console (publication check, "check the source now",
    the wizard's probes) that reads the server the public surfaces read
    shares their ceiling (second review of L8, F3): together they never
    send it more than ``backend.max_concurrent_requests`` calls at once.
    A candidate on another server keeps its own ceiling.
    """
    from app.adapters.http_engine import HttpEngineAdapter
    from app.dependencies import container

    if isinstance(adapter, HttpEngineAdapter):
        adapter.share_ceiling(container.adapter)
    return adapter
