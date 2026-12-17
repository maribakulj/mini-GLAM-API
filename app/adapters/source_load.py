"""The ceiling of calls to the source, per process and effective (decision I-53).

``backend.max_concurrent_requests`` bounds the calls one process has at
the source at once. Several workers each hold their own ceiling: the
effective ceiling towards the source is ``workers x
max_concurrent_requests``. It is written to the log at start and shown
beside the setting in ``/admin/v1/status`` (spec V1 §9.2, "afficher la
valeur effective").
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.logging import get_logger
from app.runtime_paths import declared_worker_count

if TYPE_CHECKING:  # pragma: no cover
    from app.config.models import AppConfig

logger = get_logger("silene.adapter")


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
