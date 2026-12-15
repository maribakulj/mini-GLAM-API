"""Which publication a stored generation was built with (decision I-15).

The store holds a *projection* of each source record: visibility and
collections resolved, only the fields approved for display kept, indexed
for the approved uses. When the publication changes, a generation built
with another projection must not be served: the whole publication answers
``503 publication_rebuilding`` until it is rebuilt (never partial results).

* :func:`projection_spec` is the canonical description of a projection;
  :func:`fingerprint` its SHA-256. Labels, evidence, status and keys are
  not part of it: they change nothing stored.
* :func:`rebuild_kind` says how a generation catches up: ``"local"`` from
  its own stored records (a withdrawal, or a new use of a field already
  displayed), ``"resync"`` from the source otherwise.
* :func:`serving_problem` is the read guard: what keeps the store from
  serving now, if anything: another projection (I-15) or a visibility
  check older than ``mirror.visibility_max_age_hours`` (I-6).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from app.config.models import AppConfig
from app.errors import AppError
from app.store.mirror import Generation

RebuildKind = Literal["local", "resync"]

# Seconds a client should wait before asking again while the store catches up.
REBUILD_RETRY_SECONDS = 60


def projection_spec(config: AppConfig) -> dict[str, Any]:
    pub = config.publication
    visibility = pub.scope.visibility
    return {
        "schema_profile": config.schema_profile,
        "mapping": {k: v.model_dump(mode="json") for k, v in sorted(config.mapping.items())},
        "fields": {k: v.model_dump(mode="json") for k, v in sorted(pub.fields.items())},
        "visibility": {
            "strategy": visibility.strategy,
            "field": visibility.field,
            # As JSON: ``True`` and ``"True"`` select different records.
            "values": visibility.model_dump(mode="json")["values"],
        },
        "collections": [
            {
                "id": c.id,
                "predicate": c.predicate.model_dump(mode="json") if c.predicate else None,
            }
            for c in pub.scope.collections
        ],
    }


def canonical(spec: dict[str, Any]) -> str:
    return json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fingerprint(config: AppConfig) -> str:
    return hashlib.sha256(canonical(projection_spec(config)).encode("utf-8")).hexdigest()


def _displayed(spec: dict[str, Any]) -> set[str]:
    return {name for name, use in spec.get("fields", {}).items() if use.get("display")}


def rebuild_kind(built: str, live: dict[str, Any]) -> RebuildKind:
    """How a generation built with projection ``built`` reaches ``live``.

    Local when the stored records already hold everything the live
    projection needs: the same mapping, profile and visibility, no new
    displayed field, and no collection added or redefined.
    """
    try:
        old = json.loads(built)
    except ValueError:
        return "resync"
    if not isinstance(old, dict) or not old:
        return "resync"
    for part in ("schema_profile", "mapping", "visibility"):
        if old.get(part) != live.get(part):
            return "resync"
    if not _displayed(live) <= _displayed(old):
        return "resync"
    previous = {c["id"]: c.get("predicate") for c in old.get("collections", [])}
    for collection in live.get("collections", []):
        if collection["id"] not in previous or previous[collection["id"]] != collection.get(
            "predicate"
        ):
            return "resync"
    return "local"


def stale_generations(config: AppConfig, generations: list[Generation]) -> list[Generation]:
    """Active generations built with another projection than ``config``'s."""
    live = fingerprint(config)
    return [g for g in generations if g.fingerprint != live]


def visibility_deadline(config: AppConfig, generation: Generation) -> datetime | None:
    """When a harvested source's visibility check expires (I-6); ``None``: exempt."""
    if generation.visibility_checked_at is None:
        return None  # a file snapshot, acknowledged at declaration (SEC-05)
    checked = datetime.fromisoformat(generation.visibility_checked_at.replace("Z", "+00:00"))
    return checked + timedelta(hours=config.mirror.visibility_max_age_hours)


def expired_generations(
    config: AppConfig, generations: list[Generation], *, now: datetime | None = None
) -> list[Generation]:
    moment = now or datetime.now(timezone.utc)
    out = []
    for generation in generations:
        deadline = visibility_deadline(config, generation)
        if deadline is not None and deadline <= moment:
            out.append(generation)
    return out


def serving_problem(config: AppConfig, generations: list[Generation]) -> AppError | None:
    """Why the store must not serve now (I-15), or ``None``.

    Checked on every public read in mirror mode: a source built with
    another projection, or whose visibility check expired, stops the
    whole publication (fail closed, no partial result).
    """
    if stale_generations(config, generations):
        return AppError(
            "publication_rebuilding",
            "The publication changed: Silene is rebuilding what it serves",
            status_code=503,
            headers={"Retry-After": str(REBUILD_RETRY_SECONDS)},
        )
    if expired_generations(config, generations):
        return AppError(
            "publication_suspended",
            "The visibility of a source has not been checked in time",
            status_code=503,
            headers={"Retry-After": str(REBUILD_RETRY_SECONDS)},
        )
    return None
