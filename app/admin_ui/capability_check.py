"""Backend capability check run before the wizard publishes (phase 2, R2.16).

A configuration can be valid on paper and still fail on the real index:
a sort on a ``text`` field without a ``keyword`` sub-field is rejected by
Elasticsearch, a facet on an absent field silently returns nothing, a
search field that does not exist matches nothing. The wizard used to
publish such configurations and every public request then failed with a
502. This module asks the backend (``_field_caps``) what each field the
configuration relies on can actually do, and reports one issue per field
and usage, in plain words, before anything is published.

Blocking issues stop the publication. Two issues are warnings only:

- a tie-breaker absent from the index (identifier only in ``_id``, DP-4):
  search still works, ex-aequo order is just not guaranteed. With OAI-PMH
  enabled the same absence is blocking, since a harvest needs a total
  order;
- a mapping rule none of whose sources exists: the public field is always
  empty. (Full-text search derived from the mapping simply skips it; only
  explicitly configured ``query_fields.search_fields`` must exist.)
- an optional public parameter whose backend field is missing or unfit
  (the ``type``/``subject``/… and ``has_digital``/``has_iiif`` filters,
  the ``date_from``/``date_to`` bounds, ``/v1/suggest``): the parameter
  matches nothing, every other request works (review, finding 13);
- an alias or pattern over several indices (decision DP-10): identifier
  uniqueness across them cannot be verified, an index without the
  identifier field is named, and an account that may not read alias
  metadata gets "not verified".

Solr (lot L2-S-b) reports more than the Elasticsearch shape: whether a
field holds several values and whether it can be
matched exactly (``exact``: a term filter works on any non-tokenized
field Solr can search, docValues or not). Solr 9 and 10 sort a
multi-valued field on its smallest value (ascending) or its largest
(descending), without a word: a sort, the tie-breaker (a total order
needs one value per record) or the OAI datestamp (one date per record)
on one is refused rather than ordered silently. Sorts and facets need
docValues, or an indexed, uninvertible, non-tokenized field: Solr
facets a field without either as empty, and a tokenized text field by
its words (one bucket per token, not per value), both without an
error; the message says so in Solr's words. Solr also gets one scoped
``rows=0`` search (:func:`scope_issues`): a publication scope with more
values than its ``maxBooleanClauses`` is refused before publishing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.adapters.base import BackendAdapter
from app.adapters.factory import build_adapter
from app.adapters.source_load import with_live_ceiling
from app.config.models import AppConfig
from app.connectors.errors import ConnectorError
from app.publication.policy import PublicationPolicy

_BOOST_RE = re.compile(r"\^[0-9.]+$")
# ``date_nanos`` is refused: its sort values are nanoseconds, which the
# millisecond resumption tokens and range filters cannot round-trip.
_DATE_TYPES = frozenset({"date"})

_PROBLEMS = {
    "absent": "does not exist in the index",
    "not_sortable": "cannot be sorted or aggregated (a text field needs a keyword sub-field)",
    "solr_not_sortable": (
        "cannot be sorted or faceted: Solr needs docValues, or an indexed, "
        "uninvertible field that is not tokenized text"
    ),
    "multi_valued": (
        "holds several values per record: Solr would order records by the smallest "
        "or largest of them, silently; index a single-valued copy"
    ),
    "not_searchable": "is not searchable",
    "not_date": "is not a date field (date_nanos is not supported)",
    "mapping_absent": "does not exist in the index: this public field will always be empty",
    "optional_absent": "does not exist in the index: this parameter will match nothing",
    "optional_unfit": "cannot serve it (needs a keyword, boolean, numeric or date field)",
    "suggest_unfit": "is not searchable text: suggestions will be empty",
    "scope_unfit": "cannot be matched exactly (needs a keyword, boolean or numeric field)",
    "tiebreaker_absent": (
        "is absent: search works but the order of equal results is not guaranteed; "
        "index a keyword copy of the identifier to fix it"
    ),
    "alias_spans": (
        "covers several indices: an identifier is unique within one index, not "
        "across them, and Silene cannot verify it"
    ),
    "alias_identifier_absent": (
        "covers indices without the identifier field: their records cannot be "
        "looked up by identifier"
    ),
    "scope_too_large": (
        "is more than the source accepts in one query: publish fewer collections or "
        "values (Solr counts every value against maxBooleanClauses, 1024 by default)"
    ),
    "alias_unverified": (
        "was not verified: the backend account cannot read alias metadata "
        "(view_index_metadata), so whether it covers several indices is unknown"
    ),
}


@dataclass(frozen=True)
class CapabilityIssue:
    """One field that cannot serve one of the usages the config needs."""

    field: str
    usage: str
    problem: str
    blocking: bool = True
    # Facts behind the problem (index names...), appended to the message.
    detail: str | None = None

    @property
    def message(self) -> str:
        if self.problem == "scope_too_large":
            text = f"{self.usage} {_PROBLEMS[self.problem]}"
        elif self.problem.startswith("alias_"):
            text = f"{self.usage} '{self.field}' {_PROBLEMS[self.problem]}"
        else:
            text = f"{self.usage}: field '{self.field}' {_PROBLEMS[self.problem]}"
        return f"{text} ({self.detail})." if self.detail else f"{text}."


def _search_field_name(raw: str) -> str | None:
    """Backend field of a ``search_fields`` entry, ``None`` for patterns."""
    name = _BOOST_RE.sub("", raw)
    return None if "*" in name else name


def required_fields(config: AppConfig) -> list[tuple[str, str, str]]:
    """``(backend field, usage label, need)`` for every field the config uses.

    ``need`` is ``search``, ``sort``, ``facet``, ``tiebreaker``, ``date``,
    ``scope`` (the publication predicates, blocking), or the non-blocking
    ``filter`` and ``suggest``.
    """
    qf = config.resolved_query_fields()
    pub = config.publication
    needs: list[tuple[str, str, str]] = []
    for raw in config.effective_search_fields():
        name = _search_field_name(raw)
        if name:
            needs.append((name, "Full-text search", "search"))
    for sort in config.allowed_sorts:
        resolved = qf.sort_backend_field(sort)
        if resolved is not None:
            needs.append((resolved[0], f"Sort '{sort}'", "sort"))
    for facet in config.allowed_facets:
        needs.append((qf.backend_field(facet), f"Facet '{facet}'", "facet"))
    needs.append((config.effective_tiebreaker(), "Result order tie-breaker", "tiebreaker"))
    for name in pub.allowed_filters():
        needs.append((qf.backend_field(name), f"Filter '{name}'", "filter"))
    if pub.allows_date_filter():
        needs.append((qf.date_start, "Filter 'date_to'", "filter"))
        needs.append((qf.date_end, "Filter 'date_from'", "filter"))
    suggest = config.suggest_source()
    if suggest is not None:
        needs.append((suggest[1], "Suggestions (/v1/suggest)", "suggest"))
    for predicate in _scope_predicates(config):
        needs.append((predicate, "Publication scope", "scope"))
    if config.oai.enabled:
        datestamp = config.effective_oai_datestamp_field()
        if datestamp:
            needs.append((datestamp, "OAI-PMH datestamp", "date"))
    return needs


def _scope_predicates(config: AppConfig) -> list[str]:
    scope = config.publication.scope
    fields = [c.predicate.field for c in scope.collections if c.predicate]
    visibility = scope.visibility.predicate()
    if visibility is not None:
        fields.append(visibility.field)
    return list(dict.fromkeys(fields))


def mapping_sources(config: AppConfig) -> dict[str, list[str]]:
    """Backend sources of each public field, ``id`` excepted (``_id`` fallback)."""
    out: dict[str, list[str]] = {}
    for public, rule in config.mapping.items():
        if public == "id":
            continue
        names = ([rule.source] if rule.source else []) + list(rule.sources)
        if rule.mode == "template":
            names += list(rule.allowed_fields)
        if names:
            out[public] = names
    return out


def check_capabilities(config: AppConfig, adapter: BackendAdapter) -> list[CapabilityIssue]:
    """Issues found by asking ``adapter`` what each required field can do.

    Raises the adapter's :class:`~app.errors.AppError` when the backend
    cannot be asked: an unverified configuration is not published.
    """
    needs = required_fields(config)
    sources = mapping_sources(config)
    wanted = [field for field, _, _ in needs]
    wanted += [name for names in sources.values() for name in names]
    caps = adapter.field_caps(wanted)
    solr = config.backend.type == "solr"
    unsortable = "solr_not_sortable" if solr else "not_sortable"
    issues: list[CapabilityIssue] = []
    for public, names in sources.items():
        if not any(name in caps for name in names):
            label = f"Public field '{public}'"
            issues.append(CapabilityIssue(", ".join(names), label, "mapping_absent", False))
    for field, usage, need in needs:
        cap: dict[str, Any] | None = caps.get(field)
        if need in {"filter", "suggest"}:
            if cap is None:
                issues.append(CapabilityIssue(field, usage, "optional_absent", blocking=False))
            elif need == "filter" and not _exact(cap):
                issues.append(CapabilityIssue(field, usage, "optional_unfit", blocking=False))
            elif need == "suggest" and not cap["searchable"]:
                issues.append(CapabilityIssue(field, usage, "suggest_unfit", blocking=False))
            continue
        if cap is None:
            if need == "tiebreaker" and not config.oai.enabled:
                issues.append(CapabilityIssue(field, usage, "tiebreaker_absent", blocking=False))
            else:
                issues.append(CapabilityIssue(field, usage, "absent"))
        elif need == "scope" and not _exact(cap):
            # The visibility or collection predicate decides what is
            # published (SEC-01): a field it cannot match exactly blocks.
            issues.append(CapabilityIssue(field, usage, "scope_unfit"))
        elif need == "search" and not cap["searchable"]:
            issues.append(CapabilityIssue(field, usage, "not_searchable"))
        elif need in {"sort", "facet", "tiebreaker"} and not cap["aggregatable"]:
            issues.append(CapabilityIssue(field, usage, unsortable))
        elif need in {"sort", "tiebreaker", "date"} and cap.get("multi_valued"):
            # Only Solr reports it: refused rather than sorted on min/max.
            issues.append(CapabilityIssue(field, usage, "multi_valued"))
        elif need == "date" and not set(cap["types"]) <= _DATE_TYPES:
            issues.append(CapabilityIssue(field, usage, "not_date"))
    issues.extend(alias_issues(config, adapter))
    if not any(i.blocking for i in issues):
        issues.extend(scope_issues(config, adapter))
    return issues


def scope_issues(config: AppConfig, adapter: BackendAdapter) -> list[CapabilityIssue]:
    """Can the source run a query under the whole publication scope?

    Only adapters with ``probe_scope`` (Solr: its boolean clause and form
    size limits) are asked; one scoped ``rows=0`` search runs, after the
    field checks passed. Elasticsearch and OpenSearch get the scope as
    ``terms`` filters, which the configuration's own limits keep within
    theirs.
    """
    probe = getattr(adapter, "probe_scope", None)
    if not callable(probe):
        return []
    try:
        probe(PublicationPolicy(config).scope())
    except ConnectorError as exc:
        if exc.code != "unsupported_operation":
            raise
        return [
            CapabilityIssue(
                "publication.scope", "Publication scope", "scope_too_large", detail=exc.message
            )
        ]
    return []


def _exact(cap: dict[str, Any]) -> bool:
    """Can a term filter match the field's whole value?

    Solr says so itself (``exact``); otherwise an aggregatable field
    (``keyword``, boolean, numeric, date) is the exact one.
    """
    return bool(cap.get("exact", cap["aggregatable"]))


def _names(indices: tuple[str, ...]) -> str:
    shown = ", ".join(indices[:10])
    return shown + (f" and {len(indices) - 10} more" if len(indices) > 10 else "")


def alias_issues(config: AppConfig, adapter: BackendAdapter) -> list[CapabilityIssue]:
    """Warnings about the indices behind ``backend.index`` (decision DP-10).

    Never blocking: an alias over several indices is legitimate, and only
    the operator knows whether identifiers collide across them.
    """
    index = config.backend.index
    id_field = config.effective_id_field()
    layout = adapter.alias_layout(id_field)
    if layout.indices is None:
        return [CapabilityIssue(index, "Index or alias", "alias_unverified", blocking=False)]
    if len(layout.indices) < 2:
        return []
    issues = [
        CapabilityIssue(
            index,
            "Index or alias",
            "alias_spans",
            blocking=False,
            detail=f"{len(layout.indices)} indices: {_names(layout.indices)}",
        )
    ]
    if layout.missing_identifier:
        issues.append(
            CapabilityIssue(
                index,
                "Index or alias",
                "alias_identifier_absent",
                blocking=False,
                detail=f"'{id_field}' missing in {_names(layout.missing_identifier)}",
            )
        )
    return issues


def check_before_publish(config: AppConfig) -> list[CapabilityIssue]:
    """Run :func:`check_capabilities` with a throwaway adapter for ``config``.

    The adapter shares the live ceiling when it reads the live server (F3).
    """
    adapter = with_live_ceiling(build_adapter(config))
    try:
        return check_capabilities(config, adapter)
    finally:
        client = getattr(adapter, "client", None)
        if client is not None:
            client.close()
