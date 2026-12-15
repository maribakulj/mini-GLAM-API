"""Solr request syntax built by Silene (decision D-7).

Nothing the public sends reaches Solr as syntax:

- user text goes to ``edismax`` with every Lucene special character
  escaped and the operator words (``AND``, ``OR``, ``NOT``, ``TO``) made
  literal, so ``{!`` local params, field qualifiers, wildcards, fuzzy and
  boost operators, ranges, phrases and boolean operators are plain
  characters to search for;
- every restriction (publication scope, filters, flags) is a filter query
  using the ``term`` parser, one value per query: the value follows the
  local params block and is taken literally by that parser, so it never
  needs escaping and cannot open a new block (the adapter turns Solr's
  ``${...}`` macro expansion off, which would otherwise rewrite it before
  any parser runs). Several values are ORed by
  a ``bool`` query whose clauses are dereferenced parameters (``$name``),
  never spliced into a query string;
- the only Lucene-syntax filters (date ranges, existence) are written by
  Silene from validated field names and validated dates.

Field names come from the configuration; they are checked again here
before they appear in a local param or a query, so a name that could
change the syntax is refused explicitly instead of being sent.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.connectors.errors import ConnectorError
from app.publication.scope import Clause, PublicationScope

# Characters the standard and edismax parsers give a meaning to.
_LUCENE_SPECIAL = frozenset('\\+-!():^[]"{}~*?|&;/')
# Words edismax reads as operators when written in capitals.
_OPERATOR_WORDS = frozenset({"AND", "OR", "NOT", "TO"})
# A backend field name safe in a local param (``f=...``), a sort, a
# function and a Lucene field qualifier (after escaping ``-``). Always
# ``fullmatch``: ``$`` would accept a trailing newline.
_FIELD_RE = re.compile(r"[A-Za-z0-9_@][A-Za-z0-9_.@-]{0,127}")
_DATE_BOUND_RE = re.compile(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")
_INSTANT_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z")

MATCH_ALL = "*:*"
# A filter no document passes (an empty list of allowed values).
MATCH_NOTHING = "{!lucene}(*:* -*:*)"


def _refuse(message: str, details: dict[str, object] | None = None) -> ConnectorError:
    return ConnectorError("invalid_configuration", message, details, status_code=500)


def checked_field(name: str) -> str:
    """``name`` if it is a field name Silene may write into Solr syntax."""
    if not isinstance(name, str) or not _FIELD_RE.fullmatch(name):
        raise _refuse("A backend field name cannot be used with Solr", {"field": str(name)})
    return name


def lucene_field(name: str) -> str:
    """Field qualifier for the standard parser (``-`` escaped)."""
    return checked_field(name).replace("-", "\\-")


def _escape_word(word: str) -> str:
    escaped = "".join("\\" + ch if ch in _LUCENE_SPECIAL else ch for ch in word)
    if word.upper() in _OPERATOR_WORDS:
        # ``\AND`` is the term "AND", not the operator.
        escaped = "\\" + escaped
    return escaped


def escape_text(text: str) -> str:
    """User text as literal ``edismax`` terms, separated by single spaces.

    Whitespace (any Unicode space) still separates terms, which ``q.op=AND``
    and ``mm=100%`` then all require; everything else is literal.
    """
    return " ".join(_escape_word(word) for word in text.split())


def prefix_text(text: str) -> str:
    """User text whose last word is a prefix (suggestions); ``""`` if none."""
    words = text.split()
    if not words:
        return ""
    return " ".join([*(_escape_word(w) for w in words[:-1]), _escape_word(words[-1]) + "*"])


def term_value(value: Any) -> str:
    """A clause value as the ``term`` parser reads it; refuses what has no term."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, str):
        return value
    raise _refuse(
        "A publication or filter value cannot be expressed as a Solr term",
        {"type": type(value).__name__},
    )


def instant(value: str) -> str:
    """A harvest bound (``YYYY-MM-DDThh:mm:ss[.mmm]Z``), checked."""
    if not isinstance(value, str) or not _INSTANT_RE.fullmatch(value):
        raise _refuse("A harvest bound is not a UTC instant", {"value": str(value)[:40]})
    return value


def _bound_parts(value: str) -> tuple[int, int | None, int | None]:
    match = _DATE_BOUND_RE.fullmatch(value or "")
    if not match:
        raise ConnectorError(
            "unsupported",
            "A date bound cannot be expressed for this source",
            {"value": str(value)[:40]},
            code="unsupported_operation",
            status_code=400,
        )
    year, month, day = match.groups()
    return int(year), int(month) if month else None, int(day) if day else None


def period_start(value: str) -> str:
    """First instant of ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``."""
    year, month, day = _bound_parts(value)
    return f"{year:04d}-{month or 1:02d}-{day or 1:02d}T00:00:00Z"


def period_end(value: str) -> str:
    """Last millisecond of ``YYYY``, ``YYYY-MM`` or ``YYYY-MM-DD``.

    Like Elasticsearch's ``lte`` on a partial date, the bound covers the
    whole period it names.
    """
    year, month, day = _bound_parts(value)
    last_month = month or 12
    last_day = day or calendar.monthrange(year, last_month)[1]
    return f"{year:04d}-{last_month:02d}-{last_day:02d}T23:59:59.999Z"


@dataclass
class SolrParams:
    """The parameters of one Solr request, in order (names may repeat).

    Dereferenced sub-queries get generated names (``silene_q0``...): only
    Silene names parameters, never the public.
    """

    items: list[tuple[str, str]] = field(default_factory=list)
    _counter: int = 0

    def add(self, name: str, value: str) -> None:
        self.items.append((name, value))

    def ref(self, query: str) -> str:
        """Store ``query`` under a fresh parameter; return its ``$`` reference."""
        name = f"silene_q{self._counter}"
        self._counter += 1
        self.add(name, query)
        return "$" + name

    def as_dict(self) -> dict[str, str | list[str]]:
        """Readable form (admin debugging): repeated names become lists."""
        out: dict[str, str | list[str]] = {}
        for name, value in self.items:
            if name in out:
                current = out[name]
                out[name] = [*current, value] if isinstance(current, list) else [current, value]
            else:
                out[name] = value
        return out


def term_query(field_name: str, value: Any) -> str:
    """``field`` holds exactly ``value`` (``term`` parser, literal value)."""
    return f"{{!term f={checked_field(field_name)}}}{term_value(value)}"


def prefix_query(field_name: str, prefix: str) -> str:
    """``field``'s whole value starts with ``prefix`` (``prefix`` parser).

    Like the ``term`` parser, the ``prefix`` parser takes what follows its
    local params block literally, unanalysed: no escaping, no wildcard,
    no new block (macro expansion being off).
    """
    return f"{{!prefix f={checked_field(field_name)}}}{term_value(prefix)}"


def any_term(params: SolrParams, field_name: str, values: Iterable[Any]) -> str:
    """``field`` holds one of ``values``: one term query per value."""
    terms = [term_query(field_name, v) for v in values]
    if not terms:
        return MATCH_NOTHING
    if len(terms) == 1:
        return terms[0]
    return "{!bool " + " ".join(f"should={params.ref(t)}" for t in terms) + "}"


def _clause(params: SolrParams, clause: Clause) -> str:
    return any_term(params, clause.field, clause.values)


def scope_filters(params: SolrParams, scope: PublicationScope) -> list[str]:
    """Filter queries enforcing ``scope`` (SEC-04).

    Each required clause is its own filter. Collection groups are ORed:
    a group ANDs its clauses (``bool`` ``filter`` clauses).
    """
    filters = [_clause(params, c) for c in scope.required]
    if not scope.unrestricted_collection:
        groups: list[str] = []
        for group in scope.any_of:
            clauses = [_clause(params, c) for c in group]
            if len(clauses) == 1:
                groups.append(clauses[0])
            else:
                groups.append(
                    "{!bool " + " ".join(f"filter={params.ref(c)}" for c in clauses) + "}"
                )
        if len(groups) == 1:
            filters.append(groups[0])
        else:
            filters.append("{!bool " + " ".join(f"should={params.ref(g)}" for g in groups) + "}")
    return filters


def exists(field_name: str) -> str:
    """``field`` has a value."""
    return f"{{!lucene}}{lucene_field(field_name)}:[* TO *]"


def missing(field_name: str) -> str:
    """``field`` has no value."""
    return f"{{!lucene}}(*:* -{lucene_field(field_name)}:[* TO *])"


def at_most(field_name: str, inclusive_end: str) -> str:
    return f'{{!lucene}}{lucene_field(field_name)}:[* TO "{inclusive_end}"]'


def at_least(field_name: str, start: str) -> str:
    return f'{{!lucene}}{lucene_field(field_name)}:["{start}" TO *]'


def window(field_name: str, from_inclusive: str | None, until_exclusive: str) -> str:
    """``[from, until)`` on a date field, bounds checked."""
    low = f'"{instant(from_inclusive)}"' if from_inclusive else "*"
    return f'{{!lucene}}{lucene_field(field_name)}:[{low} TO "{instant(until_exclusive)}"}}'
