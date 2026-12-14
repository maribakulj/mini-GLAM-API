"""Backend-agnostic document mapping.

:class:`SchemaMapper` turns a raw backend document (``doc``) into the public
:class:`~app.schemas.record.Record`. Each public field is produced by a small
mode (``direct``, ``split_list``, ``first_non_empty``, ``template``,
``nested_object``, ``date_parser``, ``boolean_cast``, ``url_passthrough``) so
the operator can compose a mapping from configuration alone without touching
Python code. Mode helpers are defensive by design: invalid dates return
``None`` rather than raising, URL passthrough validates scheme + host. Only fields approved for display in
``publication.fields`` are produced (spec V1 §8.2): no raw backend field
ever reaches the public record.
"""

from __future__ import annotations

import calendar
import logging
import re
from collections.abc import Callable
from datetime import date, datetime
from string import Template
from typing import Any
from urllib.parse import urlparse

from pydantic import ValidationError

from app.config.models import AppConfig
from app.errors import AppError
from app.mappers.coercion import coerce_for_model
from app.schemas.record import Record

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Mode handlers.
#
# Each handler takes ``(rule, doc)`` and returns the mapped value. Adding a
# new mode is a one-line dict entry below the handler — no touching
# ``map_record`` — and every rule in _MODE_HANDLERS corresponds one-to-one
# with a ``MappingMode`` token in ``app.config.models``.
# ---------------------------------------------------------------------------


_ABSENT = object()


def source_value(doc: dict[str, Any], path: str, default: Any = None) -> Any:
    """Value of backend field ``path`` in ``doc``, following dotted paths.

    Elasticsearch ``_source`` holds objects as nested dicts while mappings
    (and the wizard) name their leaves ``date.start``: a flat lookup
    silently mapped every nested source to nothing (phase 2, R2.20). A
    literal flat key wins, for documents that store dotted keys as-is.
    """
    if not path:
        return default
    if path in doc:
        return doc[path]
    current: Any = doc
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current


def _apply_direct(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    return source_value(doc, rule.get("source", ""))


def _apply_constant(rule: dict[str, Any], _doc: dict[str, Any]) -> Any:
    return rule.get("constant")


def _apply_split_list(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    value = source_value(doc, rule.get("source", ""))
    if not value:
        return []
    separator = rule.get("separator", ";")
    return [x.strip() for x in str(value).split(separator) if x.strip()]


def _apply_first_non_empty(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    for source in rule.get("sources", []):
        value = source_value(doc, source)
        if value:
            return value
    return None


_TEMPLATE_PLACEHOLDER_RE = __import__("re").compile(r"\$\{?([a-zA-Z_][a-zA-Z0-9_]*)\}?")


def _resolve_template_allowlist(rule: dict[str, Any]) -> frozenset[str]:
    """Return the set of backend fields a template rule may substitute.

    ``allowed_fields`` is the explicit opt-in. When absent, fall back
    to the set of names literally referenced by the template string
    itself — that keeps existing configs working while still refusing
    to interpolate any other key the backend might add to the record
    (``_score``, ``_version``, etc.).
    """
    explicit = rule.get("allowed_fields") or []
    if isinstance(explicit, list) and explicit:
        return frozenset(str(x) for x in explicit)
    template = rule.get("template") or ""
    return frozenset(_TEMPLATE_PLACEHOLDER_RE.findall(template))


def _apply_template(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    template = rule.get("template") or ""
    allow = _resolve_template_allowlist(rule)

    # Strip any ``$name`` placeholder whose name is not on the
    # allowlist *before* substitution. That way a template like
    # ``"$title $leaked"`` with only ``title`` allowed renders
    # ``"A "`` instead of leaking the literal ``$leaked`` back to
    # the caller.
    def _drop_if_not_allowed(match: re.Match[str]) -> str:
        name = match.group(1)
        return match.group(0) if name in allow else ""

    pruned = _TEMPLATE_PLACEHOLDER_RE.sub(_drop_if_not_allowed, template)
    safe_doc: dict[str, Any] = {name: doc.get(name, "") for name in allow}
    return Template(pruned).safe_substitute(safe_doc)


def _apply_nested_object(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    value = source_value(doc, rule.get("source", ""))
    return value if isinstance(value, dict) else {}


def _apply_date_parser(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    source = rule.get("source", "")
    return _parse_date(source_value(doc, source), source)


def _apply_boolean_cast(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    return bool(source_value(doc, rule.get("source", "")))


def _apply_url_passthrough(rule: dict[str, Any], doc: dict[str, Any]) -> Any:
    return _safe_public_url(source_value(doc, rule.get("source", "")))


_ModeHandler = Callable[[dict[str, Any], dict[str, Any]], Any]
_MODE_HANDLERS: dict[str, _ModeHandler] = {
    "direct": _apply_direct,
    "constant": _apply_constant,
    "split_list": _apply_split_list,
    "first_non_empty": _apply_first_non_empty,
    "template": _apply_template,
    "nested_object": _apply_nested_object,
    "date_parser": _apply_date_parser,
    "boolean_cast": _apply_boolean_cast,
    "url_passthrough": _apply_url_passthrough,
}


class SchemaMapper:
    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def map_record(self, doc: dict[str, Any]) -> Record:
        mapped: dict[str, Any] = {}
        # Sprint 23: mapping rules whose public name is dotted
        # (e.g. ``museum.inventory_number``, ``links.iiif_manifest``)
        # feed a nested sub-object on the ``Record`` shape. Plain
        # field names keep their S22 behaviour untouched.
        nested: dict[str, dict[str, Any]] = {}
        publication = self.config.publication
        for public_field, rule in self.config.mapping.items():
            # Only fields approved for display leave Silene (spec V1 §8.2);
            # a mapped but unapproved field is never read.
            if not publication.displays(public_field):
                continue
            value = self._apply_mode(rule.mode, rule.model_dump(), doc)
            if rule.mode == "date_parser":
                value = _project_date(public_field, value)
            if "." in public_field:
                head, _, tail = public_field.partition(".")
                nested.setdefault(head, {})[tail] = value
            else:
                mapped[public_field] = value

        # Merge nested dicts into ``mapped`` — but only if at least
        # one key inside carries a non-empty value. That keeps the
        # public JSON clean: a library deployment that did not map
        # any ``museum.*`` slot does not get a blank ``museum`` block.
        for head, block in nested.items():
            filtered = {k: v for k, v in block.items() if v not in (None, "", [])}
            if filtered:
                # ``date`` and ``date.end`` may both be mapped: the dotted
                # slot refines the object instead of replacing it.
                base = mapped.get(head)
                mapped[head] = {**base, **filtered} if isinstance(base, dict) else filtered

        # Every published link is checked, whatever the mapping mode or the
        # shape (``links.x`` rules, a whole ``links`` object, ``rights.uri``,
        # media URLs): only clean http(s) URLs leave Silene (L0-bis).
        _sanitize_links(mapped)

        # Coerce messy backend shapes (multi-valued text, integer ids, bare
        # strings for label objects) toward the public model (P2.3).
        dropped: list[str] = []
        mapped = coerce_for_model(Record, mapped, dropped)

        # `setdefault` does NOT overwrite an explicit None that a mapping rule
        # produced when the configured source was absent. Guard both structural
        # fields explicitly: missing id/type from the backend is an upstream
        # data issue, not a Silene config bug -> raise 502 instead of a Pydantic
        # 500 later.
        if not mapped.get("id"):
            fallback = coerce_for_model(Record, {"id": doc.get("id") or doc.get("_id")})
            mapped["id"] = fallback.get("id") or ""
        if not mapped.get("type"):
            fallback = coerce_for_model(Record, {"type": doc.get("type")})
            mapped["type"] = fallback.get("type") or "record"
        if not mapped["id"]:
            raise AppError(
                "bad_gateway",
                "Backend record is missing a usable identifier",
                {"hint": "id / _id fields were empty or absent"},
                status_code=502,
            )
        if dropped:
            logger.warning(
                "mapper: dropped unmappable values record_id=%s fields=%s",
                mapped["id"],
                sorted(dropped),
            )
        try:
            return Record.model_validate(mapped)
        except ValidationError as exc:
            logger.warning(
                "mapper: backend record does not fit the public schema record_id=%s errors=%s",
                mapped["id"],
                exc.errors(include_url=False, include_input=False),
            )
            raise AppError(
                "bad_gateway",
                "Backend record does not fit the public schema",
                {"record_id": mapped["id"]},
                status_code=502,
            ) from exc

    def field_values(self, public_field: str, doc: dict[str, Any]) -> list[str]:
        """The text values ``public_field`` takes for ``doc``, as published.

        Used by ``/v1/suggest`` (lot L1): a suggestion is read through the
        same mapping rule as the record, never straight from the backend,
        and only for a field approved for display.
        """
        rule = self.config.mapping.get(public_field)
        if rule is None or not self.config.publication.displays(public_field):
            return []
        value = self._apply_mode(rule.mode, rule.model_dump(), doc)
        items = value if isinstance(value, list) else [value]
        out: list[str] = []
        for item in items:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, (int, float)) and not isinstance(item, bool):
                out.append(str(item))
        return out

    @staticmethod
    def _apply_mode(mode: str, rule: dict[str, Any], doc: dict[str, Any]) -> Any:
        handler = _MODE_HANDLERS.get(mode)
        if handler is None:
            # Pydantic's MappingMode Literal prevents this at config-load
            # time; the fallback covers rules constructed programmatically.
            return None
        return handler(rule, doc)


_YEAR_RE = re.compile(r"^(\d{4})$")
_YEAR_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _parse_date(value: Any, source_name: str | None = None) -> dict[str, str | None] | None:
    """Interpret a source date without losing it (spec V1 §7.2, L0-bis).

    Returns ``{"display", "sort", "start", "end"}``. ``display`` is always
    the source text; the bounds are filled only for a reading that is
    certain: ``1850`` (the whole year), ``1850-03`` (the month), or an
    ISO-8601 date / datetime (that day). ``ca. 1700``, ``1850?`` or
    ``18..`` keep their text and get no bounds: guessing them would put
    the record in date ranges it may not belong to.
    """
    if isinstance(value, list | tuple):
        value = next((v for v in value if v not in (None, "")), None)
    if value is None or isinstance(value, dict | bool):
        return None
    text = str(value).strip()
    if not text:
        return None
    start: date | None = None
    end: date | None = None
    try:
        if match := _YEAR_RE.match(text):
            year = int(match.group(1))
            start, end = date(year, 1, 1), date(year, 12, 31)
        elif match := _YEAR_MONTH_RE.match(text):
            year, month = int(match.group(1)), int(match.group(2))
            start = date(year, month, 1)
            end = date(year, month, calendar.monthrange(year, month)[1])
        else:
            start = end = datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        # ``0000`` (a common "unknown" placeholder), month 13, garbage:
        # the text is kept, no bounds are invented, the record still maps.
        start = end = None
        logger.info("date_parser: kept as text, no bounds source=%s", source_name)
    return {
        "display": text,
        "sort": start.isoformat() if start else None,
        "start": start.isoformat() if start else None,
        "end": end.isoformat() if end else None,
    }


def _project_date(public_field: str, parsed: dict[str, str | None] | None) -> Any:
    """Fit a :func:`_parse_date` result to the field the rule targets.

    ``date`` (a :class:`DateInfo`) takes the whole object; ``date.start``
    / ``date.end`` / ``date.sort`` / ``date.display`` take their slot; any
    other text field takes the day when the source names one exact day,
    and the source text otherwise.
    """
    if parsed is None:
        return None
    slot = public_field.rpartition(".")[2]
    if public_field == "date":
        return parsed
    if "." in public_field and slot in parsed:
        return parsed[slot]
    if parsed["start"] is not None and parsed["start"] == parsed["end"]:
        return parsed["start"]
    return parsed["display"]


def _safe_public_url(value: Any) -> str | None:
    """Return ``value`` only if it is a clean absolute http(s) URL.

    Refused (L0-bis, audit V1): other schemes (``javascript:``,
    ``data:``, ``file:``), a missing host, credentials in the authority
    (``https://user:pass@host`` leaks them, ``https://trusted@evil``
    misleads readers), and whitespace or control characters that
    browsers strip or that split headers.
    """
    if not isinstance(value, str) or not value:
        return None
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return None
    try:
        parsed = urlparse(value)
        parsed.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    if not parsed.hostname or "@" in parsed.netloc:
        return None
    return value


# Keys of a media item that hold a URL.
_MEDIA_URL_KEYS = frozenset({"url", "href", "thumbnail", "iiif_manifest", "iiif_image", "uri"})


def _sanitize_links(mapped: dict[str, Any]) -> None:
    """Replace every unsafe URL in the public link slots by ``None``, in place."""
    links = mapped.get("links")
    if isinstance(links, dict):
        mapped["links"] = {k: _safe_public_url(v) for k, v in links.items()}
    elif links is not None:
        mapped["links"] = {}
    rights = mapped.get("rights")
    if isinstance(rights, dict) and "uri" in rights:
        rights["uri"] = _safe_public_url(rights["uri"])
    media = mapped.get("media")
    if isinstance(media, list):
        mapped["media"] = [
            {k: _safe_public_url(v) if k in _MEDIA_URL_KEYS else v for k, v in item.items()}
            if isinstance(item, dict)
            else item
            for item in media
        ]


def is_safe_public_url(value: Any) -> bool:
    """Whether ``value`` is a link Silene may publish or redirect to."""
    return _safe_public_url(value) is not None


class MappingHealthService:
    def classify(self, mapping: dict[str, Any], doc: dict[str, Any]) -> dict[str, str]:
        out: dict[str, str] = {}
        for field, rule_obj in mapping.items():
            rule = rule_obj.model_dump() if hasattr(rule_obj, "model_dump") else rule_obj
            criticality = rule.get("criticality", "optional")
            source = rule.get("source")
            value = source_value(doc, source, _ABSENT) if source else None
            if source and value is _ABSENT:
                out[field] = "missing" if criticality in {"required", "recommended"} else "degraded"
            elif source and value in (None, "", [], {}):
                out[field] = "empty_source"
            else:
                out[field] = "ok"
        return out
