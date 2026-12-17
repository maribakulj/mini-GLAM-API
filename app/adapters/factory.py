"""Adapter factory.

Looks at ``backend.type`` and hands back an instance of the matching
concrete adapter. Every branch returns something that satisfies
:class:`~app.adapters.base.BackendAdapter`; the factory is the single
place where a new backend needs to be wired.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.adapters.base import BackendAdapter
from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.opensearch.adapter import OpenSearchAdapter

if TYPE_CHECKING:  # pragma: no cover - type-only
    from app.config.models import AppConfig
    from app.store.mirror import MirrorStore


def _container_store() -> MirrorStore:
    """The container's store, opened on first use (local disk, instance lock)."""
    from app.dependencies import container

    return container.mirror_store


def _container_guard() -> None:
    """The live publication may be served from the store now (I-15)."""
    from app.dependencies import container
    from app.sync.projection import serving_problem

    problem = serving_problem(container.config, container.mirror_store.active_generations())
    if problem is not None:
        raise problem


def build_adapter(config: AppConfig) -> BackendAdapter:
    """Return a fully-configured adapter for the active backend type.

    A probe until the container makes it the live one (``go_live``): only
    the live adapter publishes the gauges of the source (second review of
    L8, F3).
    """
    backend = config.backend
    profile = config.profiles[config.security_profile]
    # Explicit kwargs (not **dict-splat): keeps mypy's overload resolution
    # happy and makes the constructor signature easy to grep for when
    # a new knob lands.
    if backend.type == "elasticsearch":
        return ElasticsearchAdapter(
            backend.url,
            backend.index,
            timeout_seconds=backend.timeout_seconds,
            max_retries=backend.max_retries,
            retry_backoff_seconds=backend.retry_backoff_seconds,
            retry_backoff_cap_seconds=backend.retry_backoff_cap_seconds,
            retry_deadline_seconds=backend.retry_deadline_seconds,
            max_concurrent_requests=backend.max_concurrent_requests,
            failure_threshold=backend.circuit_breaker.failure_threshold,
            open_seconds=backend.circuit_breaker.open_seconds,
            address_scope=backend.address_scope,
            max_buckets_per_facet=profile.max_buckets_per_facet,
            auth_config=backend.auth,
            query_fields=config.resolved_query_fields(),
            search_fields=config.effective_search_fields(),
            id_field=config.effective_id_field(),
        )
    if backend.type == "opensearch":
        return OpenSearchAdapter(
            backend.url,
            backend.index,
            timeout_seconds=backend.timeout_seconds,
            max_retries=backend.max_retries,
            retry_backoff_seconds=backend.retry_backoff_seconds,
            retry_backoff_cap_seconds=backend.retry_backoff_cap_seconds,
            retry_deadline_seconds=backend.retry_deadline_seconds,
            max_concurrent_requests=backend.max_concurrent_requests,
            failure_threshold=backend.circuit_breaker.failure_threshold,
            open_seconds=backend.circuit_breaker.open_seconds,
            address_scope=backend.address_scope,
            max_buckets_per_facet=profile.max_buckets_per_facet,
            auth_config=backend.auth,
            query_fields=config.resolved_query_fields(),
            search_fields=config.effective_search_fields(),
            id_field=config.effective_id_field(),
        )
    if backend.type == "solr":
        from app.adapters.solr.adapter import SolrAdapter

        return SolrAdapter(
            backend.url,
            backend.index,
            timeout_seconds=backend.timeout_seconds,
            max_retries=backend.max_retries,
            retry_backoff_seconds=backend.retry_backoff_seconds,
            retry_backoff_cap_seconds=backend.retry_backoff_cap_seconds,
            retry_deadline_seconds=backend.retry_deadline_seconds,
            max_concurrent_requests=backend.max_concurrent_requests,
            failure_threshold=backend.circuit_breaker.failure_threshold,
            open_seconds=backend.circuit_breaker.open_seconds,
            address_scope=backend.address_scope,
            max_buckets_per_facet=profile.max_buckets_per_facet,
            auth_config=backend.auth,
            query_fields=config.resolved_query_fields(),
            search_fields=config.effective_search_fields(),
            id_field=config.effective_id_field(),
        )
    if backend.type == "mirror":
        from app.adapters.mirror.adapter import MirrorAdapter

        return MirrorAdapter(
            _container_store,
            max_buckets_per_facet=profile.max_buckets_per_facet,
            guard=_container_guard,
        )
    # BackendType is a Literal, so this branch is unreachable at runtime;
    # keeping the raise makes the factory robust to future additions to
    # the Literal that forget to update this file.
    raise ValueError(f"Unsupported backend.type: {backend.type!r}")
