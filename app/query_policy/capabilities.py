"""What the source cannot do is refused, never answered empty (CON-06).

A capability the source lacks (measured by the connector, see
:class:`app.connectors.contracts.Capabilities`) is removed from
``/v1/schema`` and from the instance's OpenAPI, and a request that needs
it gets ``400 unsupported_operation`` naming the capability: never a
``200`` with no results that looks like success.

When the capabilities are unknown (the source could not be asked), nothing
is removed: the request reaches the source, whose own error is explicit.
"""

from __future__ import annotations

from dataclasses import fields

from app.connectors.contracts import Capabilities
from app.connectors.errors import ConnectorError
from app.schemas.query import NormalizedQuery

# Boolean capabilities a public surface can depend on.
GATED: tuple[str, ...] = (
    "text_search",
    "lookup",
    "filters",
    "facets",
    "sorts",
    "suggest",
    "date_range",
    "enumeration",
)

# Public paths (as in the OpenAPI document) that exist only with a capability.
PATH_CAPABILITY: dict[str, str] = {
    "/v1/records/{record_id}": "lookup",
    "/v1/manifest/{record_id}": "lookup",
    "/v1/facets": "facets",
    "/v1/suggest": "suggest",
    "/v1/oai": "enumeration",
}


def unavailable(caps: Capabilities | None) -> frozenset[str]:
    """Names of the gated capabilities ``caps`` lacks; empty when unknown."""
    if caps is None:
        return frozenset()
    known = {f.name for f in fields(caps)}
    return frozenset(name for name in GATED if name in known and not getattr(caps, name))


def unsupported(capability: str) -> ConnectorError:
    return ConnectorError(
        "unsupported",
        f"This source cannot serve it: capability '{capability}' is unavailable",
        {"capability": capability},
        code="unsupported_operation",
        status_code=400,
    )


def require(capability: str, caps: Capabilities | None) -> None:
    """Refuse a surface whose capability the source lacks."""
    if capability in unavailable(caps):
        raise unsupported(capability)


def check_query(query: NormalizedQuery, caps: Capabilities | None) -> None:
    """Refuse a parsed query that needs a capability the source lacks."""
    if caps is None:
        return
    absent = unavailable(caps)
    needs: list[str] = []
    if query.q:
        needs.append("text_search")
    if any(name != "collection" for name in query.filters) or (
        query.has_digital is not None or query.has_iiif is not None
    ):
        needs.append("filters")
    if query.date_from or query.date_to:
        needs.append("date_range")
    if query.sort and query.sort != "relevance":
        needs.append("sorts")
    if query.facets:
        needs.append("facets")
    for capability in needs:
        if capability in absent:
            raise unsupported(capability)
    depth = query.page * query.page_size
    if caps.max_depth is not None and depth > caps.max_depth:
        raise ConnectorError(
            "unsupported",
            "Deep pagination is not supported by this source",
            {"max_depth": caps.max_depth, "requested": depth},
            code="unsupported_operation",
            status_code=400,
        )
