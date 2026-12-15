"""Query Policy Engine.

Parses HTTP query parameters into a :class:`NormalizedQuery` while enforcing
the active :class:`SecurityProfile`: allow/deny lists for sorts, facets, and
``include_fields``; hard caps on page size and pagination depth; boolean and
integer parsing that never leaks raw exceptions to callers. The engine also
exposes :meth:`compute_cache_key` (stable SHA-256 over the normalized query)
for ETag generation, and :meth:`redact_for_logs` to strip ``q`` before the
structured logger serializes the event.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import date
from typing import ClassVar

from fastapi import Request

from app.config.models import AppConfig, SecurityProfile
from app.connectors.contracts import Capabilities
from app.errors import AppError
from app.publication.models import FILTER_PARAM_FIELDS, FLAG_PARAM_FIELDS
from app.query_policy.capabilities import check_query
from app.schemas.query import NormalizedQuery

_DATE_BOUND_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def _date_sort_key(value: str) -> tuple[int, int, int]:
    parts = [int(p) for p in value.split("-")]
    while len(parts) < 3:
        parts.append(1)
    return parts[0], parts[1], parts[2]


class QueryPolicyEngine:
    allowed_params: ClassVar[set[str]] = {
        "q",
        "page",
        "page_size",
        "sort",
        "facet",
        "include_fields",
        "format",
        "type",
        "collection",
        "language",
        "institution",
        "date_from",
        "date_to",
        "subject",
        "has_digital",
        "has_iiif",
    }

    # Every filter the API knows; which ones a caller may use is decided
    # by ``publication.fields`` (spec V1 §8.2): an unapproved one is a 403.
    filter_params: ClassVar[set[str]] = {*FILTER_PARAM_FIELDS, "collection"}

    # Hard caps protecting the backend from oversized inputs, independent of
    # the per-profile policy knobs.
    MAX_Q_LENGTH: ClassVar[int] = 512
    MAX_FILTER_VALUES: ClassVar[int] = 50
    MAX_FILTER_VALUE_LENGTH: ClassVar[int] = 256
    MAX_INCLUDE_FIELDS: ClassVar[int] = 20
    MAX_RECORD_ID_BYTES: ClassVar[int] = 512

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    @property
    def profile(self) -> SecurityProfile:
        return self.config.profiles[self.config.security_profile]

    def parse(
        self,
        request: Request,
        capabilities: Callable[[], Capabilities | None] | None = None,
    ) -> NormalizedQuery:
        """The normalized query, or an explicit refusal.

        ``capabilities`` returns the source's (CON-06), asked only once the
        request is valid: a query that needs one the source lacks is
        refused with ``unsupported_operation``, never sent.
        """
        unknown = set(request.query_params.keys()) - self.allowed_params
        if unknown:
            raise AppError(
                "invalid_parameter", "Unknown query parameter(s)", {"unknown": sorted(unknown)}
            )

        qp = request.query_params
        # Only facets and filters take several values. Any other repeated
        # parameter was resolved last-wins, so a proxy or cache keying on the
        # first occurrence saw another query than the backend (review,
        # finding 16).
        multi_valued = {"facet"} | self.filter_params
        repeated = sorted(
            name for name in set(qp.keys()) - multi_valued if len(qp.getlist(name)) > 1
        )
        if repeated:
            raise AppError(
                "invalid_parameter", "Repeated query parameter(s)", {"repeated": repeated}
            )
        q = qp.get("q")
        if not q and not self.profile.allow_empty_query:
            raise AppError(
                "missing_parameter", "q is required for this profile", {"parameter": "q"}
            )
        if q is not None and len(q) > self.MAX_Q_LENGTH:
            raise AppError(
                "invalid_parameter",
                "q is too long",
                {"max_length": self.MAX_Q_LENGTH, "actual_length": len(q)},
            )

        try:
            page = int(qp.get("page", "1"))
            page_size = int(qp.get("page_size", str(self.profile.page_size_default)))
        except ValueError as exc:
            raise AppError(
                "invalid_parameter",
                "page and page_size must be integers",
                {"reason": str(exc)},
            ) from exc
        if page < 1 or page_size < 1:
            raise AppError("invalid_parameter", "page and page_size must be positive")
        if page_size > self.profile.page_size_max:
            raise AppError(
                "invalid_parameter",
                "page_size exceeds policy",
                {"max": self.profile.page_size_max, "requested": page_size},
            )
        # No deep pagination workaround in the public API (AGENTS.md,
        # decision D3): ``max_depth`` bounds every search. Exhaustive
        # traversal is reserved to the OAI-PMH provider.
        requested_depth = page * page_size
        if requested_depth > self.profile.max_depth:
            raise AppError(
                "unsupported_operation",
                "Deep pagination is not supported",
                {"max_depth": self.profile.max_depth, "requested": requested_depth},
            )

        pub = self.config.publication
        approved_filters = set(pub.allowed_filters()) | {"collection"}
        used_filters = sorted(
            name
            for name in (*self.filter_params, *FLAG_PARAM_FIELDS)
            if name in qp and name not in approved_filters
        )
        if (qp.get("date_from") or qp.get("date_to")) and not pub.allows_date_filter():
            used_filters.append("date")
        if used_filters:
            raise AppError("forbidden", "Filter is not allowed", {"filters": used_filters})
        unknown_collections = sorted(
            {c for c in qp.getlist("collection") if pub.collection(c) is None}
        )
        if unknown_collections:
            raise AppError(
                "invalid_parameter",
                "Unknown collection",
                {"collections": unknown_collections[:10]},
            )

        sort = qp.get("sort")
        if sort and sort not in self.config.allowed_sorts:
            raise AppError("forbidden", "Sort is not allowed", {"sort": sort})

        facets = qp.getlist("facet")
        if len(facets) > self.profile.max_facets:
            raise AppError(
                "invalid_parameter",
                "Too many facets requested",
                {"max_facets": self.profile.max_facets},
            )
        forbidden_facets = [f for f in facets if f not in self.config.allowed_facets]
        if forbidden_facets:
            raise AppError("forbidden", "Facet is not allowed", {"facets": forbidden_facets})

        include_fields = [x for x in qp.get("include_fields", "").split(",") if x]
        if len(include_fields) > self.MAX_INCLUDE_FIELDS:
            raise AppError(
                "invalid_parameter",
                "Too many include_fields",
                {"max": self.MAX_INCLUDE_FIELDS, "requested": len(include_fields)},
            )
        forbidden_fields = [
            f for f in include_fields if f not in self.config.allowed_include_fields
        ]
        if forbidden_fields:
            raise AppError(
                "forbidden",
                "include_fields contains forbidden fields",
                {"fields": forbidden_fields},
            )

        filters: dict[str, list[str]] = {}
        for name in self.filter_params:
            values = qp.getlist(name)
            if not values:
                continue
            if len(values) > self.MAX_FILTER_VALUES:
                raise AppError(
                    "invalid_parameter",
                    "Too many values for filter",
                    {
                        "filter": name,
                        "max": self.MAX_FILTER_VALUES,
                        "requested": len(values),
                    },
                )
            oversized = [v for v in values if len(v) > self.MAX_FILTER_VALUE_LENGTH]
            if oversized:
                raise AppError(
                    "invalid_parameter",
                    "Filter value too long",
                    {
                        "filter": name,
                        "max_length": self.MAX_FILTER_VALUE_LENGTH,
                    },
                )
            filters[name] = values

        date_from = self._parse_date_bound("date_from", qp.get("date_from"))
        date_to = self._parse_date_bound("date_to", qp.get("date_to"))
        if date_from and date_to and _date_sort_key(date_from) > _date_sort_key(date_to):
            raise AppError(
                "invalid_parameter",
                "date_from must not be after date_to",
                {"date_from": date_from, "date_to": date_to},
            )

        normalized = NormalizedQuery(
            q=q,
            page=page,
            page_size=page_size,
            sort=sort,
            facets=facets,
            include_fields=include_fields,
            filters=filters,
            date_from=date_from,
            date_to=date_to,
            has_digital=self._parse_bool(qp.get("has_digital")),
            has_iiif=self._parse_bool(qp.get("has_iiif")),
        )
        if capabilities is not None:
            check_query(normalized, capabilities())
        return normalized

    SUGGEST_PARAMS: ClassVar[frozenset[str]] = frozenset({"q", "limit"})
    MAX_SUGGEST_Q_LENGTH: ClassVar[int] = 100
    MAX_SUGGEST_LIMIT: ClassVar[int] = 25

    def parse_suggest(self, request: Request) -> tuple[str, int]:
        """Validate ``/v1/suggest`` parameters (audit 2026-12, P3.2).

        Same gate as ``parse``: unknown or repeated parameters are refused,
        ``q`` is bounded and free of control characters, ``limit`` is
        capped by both the hard maximum and the profile's page size.
        """
        qp = request.query_params
        unknown = set(qp.keys()) - self.SUGGEST_PARAMS
        if unknown:
            raise AppError(
                "invalid_parameter", "Unknown query parameter(s)", {"unknown": sorted(unknown)}
            )
        repeated = sorted(name for name in self.SUGGEST_PARAMS if len(qp.getlist(name)) > 1)
        if repeated:
            raise AppError(
                "invalid_parameter", "Repeated query parameter(s)", {"repeated": repeated}
            )
        prefix = (qp.get("q") or "").strip()
        if not prefix:
            raise AppError("missing_parameter", "q is required", {"parameter": "q"})
        if len(prefix) > self.MAX_SUGGEST_Q_LENGTH:
            raise AppError(
                "invalid_parameter",
                "q is too long",
                {"max_length": self.MAX_SUGGEST_Q_LENGTH, "actual_length": len(prefix)},
            )
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in prefix):
            raise AppError("invalid_parameter", "q contains control characters")
        max_limit = min(self.MAX_SUGGEST_LIMIT, self.profile.page_size_max)
        raw_limit = qp.get("limit", "10")
        try:
            limit = int(raw_limit)
        except ValueError as exc:
            raise AppError("invalid_parameter", "limit must be an integer") from exc
        if limit < 1 or limit > max_limit:
            raise AppError(
                "invalid_parameter", f"limit must be in [1, {max_limit}]", {"limit": limit}
            )
        return prefix, limit

    @classmethod
    def validate_record_id(cls, record_id: str) -> str:
        """Reject identifiers no backend document can carry.

        Elasticsearch caps ``_id`` at 512 bytes; control characters have no
        business in an identifier and break logs and headers. Encoding for
        the backend URL is the adapter's job; this is the policy gate.
        """
        if not record_id or len(record_id.encode("utf-8")) > cls.MAX_RECORD_ID_BYTES:
            raise AppError(
                "invalid_parameter",
                "record id must be 1-512 bytes",
                {"max_bytes": cls.MAX_RECORD_ID_BYTES},
            )
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in record_id):
            raise AppError("invalid_parameter", "record id contains control characters")
        return record_id

    def compute_cache_key(self, nq: NormalizedQuery) -> str:
        # Pydantic v2's ``model_dump_json`` has no ``sort_keys``; use json.dumps
        # on the plain dict so the hash is stable regardless of dict ordering.
        payload = json.dumps(nq.model_dump(mode="python"), sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    def redact_for_logs(self, nq: NormalizedQuery) -> dict[str, object]:
        data = nq.model_dump(mode="python")
        if data.get("q"):
            data["q"] = "[redacted]"
        return data

    @staticmethod
    def _parse_date_bound(name: str, value: str | None) -> str | None:
        """Accept ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``; reject anything else.

        Unvalidated values used to reach the backend ``range`` clause, which
        rejected them with an error echoed back to the caller (P2.2).
        """
        if value is None or value == "":
            return None
        match = _DATE_BOUND_RE.match(value)
        if match:
            year, month, day = match.group(1), match.group(2), match.group(3)
            try:
                date(int(year), int(month or 1), int(day or 1))
            except ValueError:
                match = None
        if not match:
            raise AppError(
                "invalid_parameter",
                f"{name} must be YYYY, YYYY-MM or YYYY-MM-DD",
                {"parameter": name, "value": value[:64]},
            )
        return value

    @staticmethod
    def _parse_bool(value: str | None) -> bool | None:
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "on"}:
            return True
        if normalized in {"false", "0", "no", "off"}:
            return False
        raise AppError("invalid_parameter", "Invalid boolean value", {"value": value})
