"""What an index's ``index.version.created`` proves (decision I-2).

The recommended least-privilege account (``read`` and
``view_index_metadata`` on the index) gets ``403`` on the cluster root,
which needs ``monitor``. Silene then reads the version id that created
each index behind the configured name. It is a lower bound on the
cluster's version, never the version itself, and it proves the product:

* OpenSearch ids carry the bit ``0x08000000``; without it, the rest is
  ``MMmmrr99`` (2.19.8 → ``136408627``);
* Elasticsearch ids below 8 500 000 are ``MMmmrr99`` (7.17.29 →
  ``7172999``);
* from Elasticsearch 8.11 on, the id is detached from the release number
  (8.15.3 → ``8512000``): only its major is kept, with no lookup table.

Pure functions: no network, no configuration.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from app.connectors.errors import ConnectorError

OPENSEARCH_BIT = 0x08000000
# From here on an Elasticsearch id no longer spells the release (8.11+).
_ES_DETACHED_FROM = 8_500_000

EngineProduct = Literal["elasticsearch", "opensearch"]


@dataclass(frozen=True)
class CreatedVersion:
    """One decoded ``index.version.created``."""

    product: EngineProduct
    # ``major.minor.revision`` when the id spells it, ``major.0`` otherwise.
    floor: str
    # False when only the major could be read (Elasticsearch 8.11+).
    exact: bool


@dataclass(frozen=True)
class EngineEvidence:
    """What the indices behind the configured name prove together."""

    # None when nothing proves the product (indices from 7.x or earlier
    # and no ``X-Elastic-Product`` header).
    product: EngineProduct | None
    # The newest creator: the cluster is at least this version.
    floor: str | None


def _spelled(value: int) -> str:
    major = value // 1_000_000
    minor = (value // 10_000) % 100
    revision = (value // 100) % 100
    return f"{major}.{minor}.{revision}"


def decode_created(raw: object) -> CreatedVersion:
    """Decode one ``index.version.created`` (a string in the response)."""
    try:
        value = int(str(raw))
    except (TypeError, ValueError) as exc:
        raise ConnectorError(
            "invalid_data", "Backend returned a malformed index.version.created"
        ) from exc
    if value <= 0:
        raise ConnectorError("invalid_data", "Backend returned a malformed index.version.created")
    if value & OPENSEARCH_BIT:
        return CreatedVersion("opensearch", _spelled(value ^ OPENSEARCH_BIT), True)
    if value < _ES_DETACHED_FROM:
        return CreatedVersion("elasticsearch", _spelled(value), True)
    return CreatedVersion("elasticsearch", f"{value // 1_000_000}.0", False)


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def engine_evidence(created: list[object], elastic_header: bool) -> EngineEvidence:
    """The product and the version floor proven by an alias's indices.

    An OpenSearch-created index proves OpenSearch (Elasticsearch cannot
    open it); an index created by Elasticsearch 8 or later proves
    Elasticsearch (OpenSearch cannot open it). Older indices prove
    nothing on their own: the ``X-Elastic-Product: Elasticsearch`` header
    decides, else the product is unknown. Contradictory proofs are an
    explicit error. The floor is the newest creator.
    """
    decoded = [decode_created(raw) for raw in created]
    proven: set[str] = set()
    for item in decoded:
        if item.product == "opensearch":
            proven.add("opensearch")
        elif _key(item.floor)[0] >= 8:
            proven.add("elasticsearch")
    if len(proven) > 1:
        raise ConnectorError(
            "invalid_data",
            "The indices behind the configured name were created by both "
            "Elasticsearch and OpenSearch",
        )
    product: EngineProduct | None
    if proven == {"opensearch"}:
        product = "opensearch"
    elif proven == {"elasticsearch"} or elastic_header:
        product = "elasticsearch"
    else:
        product = None
    floor = max((item.floor for item in decoded), key=_key, default=None)
    return EngineEvidence(product, floor)
