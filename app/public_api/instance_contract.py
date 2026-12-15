"""The public contract of this instance: ``/v1/schema`` and its OpenAPI.

Both describe what *this* publication allows on *this* source (CON-06):
the parameters the publication approves, minus those whose capability the
source lacks. A surface the source cannot serve disappears from the
OpenAPI; calling it anyway is refused with ``unsupported_operation``
(:mod:`app.query_policy.capabilities`).

The capabilities are asked of the source only while the publication
serves: an unpublished instance never calls its backend (INS-05).
"""

from __future__ import annotations

import copy
from typing import Any

from app.config.models import AppConfig
from app.dependencies import container
from app.publication.models import FIELD_USES, FLAG_PARAM_FIELDS, SERVING_STATUSES
from app.query_policy.capabilities import PATH_CAPABILITY, unavailable
from app.query_policy.engine import QueryPolicyEngine

# Approved field use -> the capability it needs.
_USE_CAPABILITY: dict[str, str] = {
    "search": "text_search",
    "filter": "filters",
    "facet": "facets",
    "sort": "sorts",
    "suggest": "suggest",
}


def absent_capabilities() -> frozenset[str]:
    """Capabilities the live source lacks; empty while nothing is served."""
    cfg = container.config_manager.config
    if cfg.publication.status not in SERVING_STATUSES:
        return frozenset()
    return unavailable(container.source_capabilities())


def _filters(cfg: AppConfig, absent: frozenset[str]) -> list[str]:
    pub = cfg.publication
    names = ["collection"]
    if "filters" not in absent:
        names += pub.allowed_filters()
    if pub.allows_date_filter() and "date_range" not in absent:
        names += ["date_from", "date_to"]
    return sorted(names)


def _facets(cfg: AppConfig, absent: frozenset[str]) -> list[str]:
    return [] if "facets" in absent else list(cfg.allowed_facets)


def _sorts(cfg: AppConfig, absent: frozenset[str]) -> list[str]:
    return ["relevance"] if "sorts" in absent else list(cfg.allowed_sorts)


def schema_payload(cfg: AppConfig, absent: frozenset[str]) -> dict[str, object]:
    """``/v1/schema``: approved fields and parameters the source can serve."""
    fields = [
        {
            "name": name,
            "uses": [
                use
                for use in FIELD_USES
                if getattr(usage, use) and _USE_CAPABILITY.get(use) not in absent
            ],
        }
        for name, usage in cfg.publication.fields.items()
        if usage.display
    ]
    return {
        "fields": fields,
        "allowed_include_fields": list(cfg.allowed_include_fields),
        "allowed_facets": _facets(cfg, absent),
        "allowed_sorts": _sorts(cfg, absent),
        "filters": _filters(cfg, absent),
        "unavailable": sorted(absent),
    }


def _param(name: str, schema: dict[str, Any], description: str) -> dict[str, Any]:
    return {
        "name": name,
        "in": "query",
        "required": False,
        "schema": schema,
        "description": description,
    }


def _array(items: dict[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": items}


def query_parameters(
    cfg: AppConfig, absent: frozenset[str], *, with_format: bool
) -> list[dict[str, Any]]:
    """OpenAPI parameters of ``/v1/search`` (and ``/v1/facets``)."""
    profile = cfg.profiles[cfg.security_profile]
    params: list[dict[str, Any]] = []
    if "text_search" not in absent:
        params.append(
            _param(
                "q",
                {"type": "string", "maxLength": QueryPolicyEngine.MAX_Q_LENGTH},
                "Full-text query on the fields approved for search.",
            )
        )
    params.append(_param("page", {"type": "integer", "minimum": 1}, "Page number."))
    params.append(
        _param(
            "page_size",
            {"type": "integer", "minimum": 1, "maximum": profile.page_size_max},
            f"Results per page; page x page_size stays within {profile.max_depth}.",
        )
    )
    sorts = _sorts(cfg, absent)
    if len(sorts) > 1:
        params.append(_param("sort", {"type": "string", "enum": sorts}, "Result order."))
    facets = _facets(cfg, absent)
    if facets:
        params.append(
            _param("facet", _array({"type": "string", "enum": facets}), "Facets to count.")
        )
    collections = [c.id for c in cfg.publication.scope.collections]
    for name in _filters(cfg, absent):
        if name == "collection":
            schema: dict[str, Any] = _array({"type": "string", "enum": collections})
        elif name in FLAG_PARAM_FIELDS:
            schema = {"type": "boolean"}
        elif name in {"date_from", "date_to"}:
            schema = {"type": "string", "pattern": r"^\d{4}(-\d{2}(-\d{2})?)?$"}
        else:
            schema = _array({"type": "string"})
        params.append(_param(name, schema, f"Filter on {name}."))
    if cfg.allowed_include_fields:
        params.append(
            _param(
                "include_fields",
                {"type": "string"},
                "Comma-separated fields to return: " + ", ".join(cfg.allowed_include_fields),
            )
        )
    if with_format:
        params.append(
            _param(
                "format",
                {"type": "string", "enum": ["json", "csv", "jsonld"]},
                "Response format (csv needs the csv capability).",
            )
        )
    return params


def instance_openapi(
    schema: dict[str, Any], cfg: AppConfig, absent: frozenset[str]
) -> dict[str, Any]:
    """The public OpenAPI document of this instance (a copy; ``schema`` is cached)."""
    out = copy.deepcopy(schema)
    paths: dict[str, Any] = {
        path: ops
        for path, ops in out.get("paths", {}).items()
        if PATH_CAPABILITY.get(path) not in absent
    }
    for path, with_format in (("/v1/search", True), ("/v1/facets", False)):
        operation = paths.get(path, {}).get("get")
        if operation is None:
            continue
        kept = [p for p in operation.get("parameters", []) if p.get("in") != "query"]
        operation["parameters"] = kept + query_parameters(cfg, absent, with_format=with_format)
    suggest = paths.get("/v1/suggest", {}).get("get")
    if suggest is not None:
        kept = [p for p in suggest.get("parameters", []) if p.get("in") != "query"]
        suggest["parameters"] = [
            *kept,
            _param(
                "q",
                {"type": "string", "maxLength": QueryPolicyEngine.MAX_SUGGEST_Q_LENGTH},
                "Prefix to complete.",
            ),
            _param(
                "limit",
                {"type": "integer", "minimum": 1, "maximum": QueryPolicyEngine.MAX_SUGGEST_LIMIT},
                "Number of suggestions.",
            ),
        ]
    out["paths"] = paths
    return out
