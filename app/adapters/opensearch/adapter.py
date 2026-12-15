"""OpenSearch adapter.

OpenSearch forked from Elasticsearch 7.10; its ``/_search``, ``/_doc/{id}``,
``/_mapping`` and ``/_cluster/health`` REST surfaces are drop-in compatible
with the subset Silene uses. This adapter therefore reuses
:class:`~app.adapters.elasticsearch.adapter.ElasticsearchAdapter` wholesale
and only differs in:

  - ``detect()`` floor: OpenSearch starts its version numbering at 1.x,
    so the Elasticsearch ">= 7" gate would wrongly reject a healthy
    OpenSearch. We override the minimum to 1.
  - ``detect()`` requires ``version.distribution == "opensearch"``: an
    Elasticsearch behind ``type: opensearch`` is refused, and the reverse
    is refused by the Elasticsearch adapter.

Everything else — retry loop with jitter, X-Opaque-Id propagation, facet
cap — is inherited unchanged.
"""

from __future__ import annotations

from typing import Any

from app.adapters.elasticsearch.adapter import ElasticsearchAdapter


class OpenSearchAdapter(ElasticsearchAdapter):
    _MIN_SUPPORTED_MAJOR_VERSION = 1
    _PRODUCT = "OpenSearch"

    def _is_expected_distribution(self, version_info: dict[str, Any]) -> bool:
        return str(version_info.get("distribution", "")).lower() == "opensearch"
