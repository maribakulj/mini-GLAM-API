"""What a candidate mapping does to the sample, before it applies (MAP-04, §7.1 step 6).

Each sampled record goes through the candidate the way a synchronisation
would project it: outside the declared visibility or every collection it
is ``excluded`` (its content is neither shown nor profiled, see
:func:`in_scope`); a record the mapper cannot map is ``invalid``, with its
error, and never a 500. The report counts empty identifiers, identifier
collisions within the sample and paths holding mixed types.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.config.models import AppConfig, FieldMapping
from app.errors import AppError
from app.mappers.schema_mapper import SchemaMapper
from app.mapping.profile import FieldProfile
from app.mapping.sample import Sample
from app.publication.models import FieldUsage

PREVIEW_RECORDS = 10
PREVIEW_CHARS = 300
PREVIEW_ITEMS = 50
MAX_ERRORS = 20


def candidate_config(
    live: AppConfig, mapping: dict[str, FieldMapping], *, display_all: bool = False
) -> AppConfig:
    """``live`` with ``mapping`` replaced (not validated, never applied).

    ``display_all`` approves the display of every mapped field **in the
    candidate only**, so a preview shows what the mapping would produce
    once the operator approves it.
    """
    update: dict[str, Any] = {"mapping": dict(mapping)}
    if display_all:
        fields = dict(live.publication.fields)
        for name in mapping:
            usage = fields.get(name) or FieldUsage()
            fields[name] = usage.model_copy(update={"display": True})
        update["publication"] = live.publication.model_copy(update={"fields": fields})
    return live.model_copy(update=update)


def _truncate(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= PREVIEW_CHARS else value[: PREVIEW_CHARS - 1] + "…"
    if isinstance(value, dict):
        return {str(k): _truncate(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_truncate(v) for v in list(value)[:PREVIEW_ITEMS]]
    return value


def _projector(config: AppConfig) -> Any:
    """The synchronisation's projector, or ``None`` while visibility is undeclared."""
    from app.sync.task import Projector

    try:
        return Projector(config)
    except AppError:
        return None


def in_scope(sample: Sample, config: AppConfig) -> list[dict[str, Any]]:
    """The sampled documents inside the published scope (all while undeclared).

    Only these are profiled: a record the synchronisation would leave out
    lends no value to the proposal's examples.
    """
    projector = _projector(config)
    docs = [doc for _rid, doc in sample.records]
    if projector is None:
        return docs
    return [doc for doc in docs if projector.project(doc)[0] != "excluded"]


def _record_id(mapper: SchemaMapper, config: AppConfig, doc: dict[str, Any]) -> str:
    if "id" in config.mapping:
        values = mapper.field_values("id", doc)
        return values[0] if values else ""
    fallback = doc.get("id") or doc.get("_id")
    return str(fallback) if fallback not in (None, "") else ""


def evaluate(
    sample: Sample,
    config: AppConfig,
    profiles: dict[str, FieldProfile],
    *,
    preview: int = PREVIEW_RECORDS,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """``(validation report, preview pairs)`` of ``sample`` through ``config``."""
    mapper = SchemaMapper(config)
    projector = _projector(config)
    counts: Counter[str] = Counter()
    errors: list[dict[str, Any]] = []
    ids: Counter[str] = Counter()
    pairs: list[dict[str, Any]] = []
    for index, (rid, doc) in enumerate(sample.records):
        status, after, error = "ok", None, None
        if projector is not None and projector.project(doc)[0] == "excluded":
            status = "excluded"
        else:
            if not _record_id(mapper, config, doc):
                counts["empty_ids"] += 1
            try:
                after = mapper.map_record(doc).model_dump(mode="json", exclude_none=True)
            except AppError as exc:
                status, error = "invalid", {"code": exc.code, "message": exc.message}
            except Exception as exc:  # MAP-04: one record never fails the preview
                status = "invalid"
                error = {"code": "mapping_failed", "message": type(exc).__name__}
            if after is not None:
                ids[str(after["id"])] += 1
        counts[status] += 1
        if error is not None and len(errors) < MAX_ERRORS:
            errors.append({"source_record_id": rid, **error})
        if index < preview:
            pairs.append(
                {
                    "source_record_id": rid,
                    "status": status,
                    # A record outside the published scope is not shown.
                    "before": None if status == "excluded" else _truncate(doc),
                    "after": after,
                    "error": error,
                }
            )
    mixed = []
    for name, rule in config.mapping.items():
        p = profiles.get(rule.source or "")
        if p is not None and len(p.value_types) > 1:
            mixed.append({"public_field": name, "source": p.path, "types": sorted(p.value_types)})
    report = {
        "records": len(sample.records),
        "mapped": counts["ok"],
        "invalid": counts["invalid"],
        "excluded": counts["excluded"],
        "visibility": config.publication.scope.visibility.strategy,
        "errors": errors,
        "empty_ids": counts["empty_ids"],
        "id_collisions": [
            {"id": rid, "count": n} for rid, n in ids.most_common(MAX_ERRORS) if n > 1
        ],
        "mixed_types": mixed,
    }
    return report, pairs
