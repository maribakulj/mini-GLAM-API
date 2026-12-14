"""Shape raw backend values into what the public models accept.

GLAM indices are messy: a title is often multi-valued, identifiers are
integers, a collection is a bare string where the public shape wants a
``LabelRef``. Pydantic v2 does not coerce those (``int`` -> ``str``,
``list`` -> ``str``), so a single such document used to turn a whole
search into a 500 (audit 2026-12, P2.3).

:func:`coerce_for_model` applies a small, explicit set of conversions
driven by the target model's field annotations:

* scalar text field <- list: structural fields (``id``, ``type``) take the
  first non-empty item; other text fields join items with ``"; "``;
* scalar text field <- number / bool: ``str(value)``;
* list-of-text field <- scalar: one-element list; nested lists flattened;
* nested model <- string: stored in its ``label`` or ``display`` slot;
* nested model <- dict: coerced recursively;
* anything else that cannot fit is dropped (field falls back to its
  default) and reported to the caller in ``dropped``.
"""

from __future__ import annotations

import types
import typing
from typing import Any

from pydantic import BaseModel

_FIRST_ITEM_FIELDS = frozenset({"id", "type"})
_JOINER = "; "
_SCALARS = (str, int, float, bool)


def _unwrap_optional(annotation: Any) -> Any:
    origin = typing.get_origin(annotation)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _flatten_scalars(value: Any) -> list[Any]:
    if isinstance(value, list | tuple):
        out: list[Any] = []
        for item in value:
            out.extend(_flatten_scalars(item))
        return out
    if isinstance(value, _SCALARS):
        return [value]
    return []


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


_DROP = object()  # value present but unusable: omitted and reported
_OMIT = object()  # value absent: omitted silently (field default applies)


def _is_optional(annotation: Any) -> bool:
    origin = typing.get_origin(annotation)
    return origin in (typing.Union, types.UnionType) and type(None) in typing.get_args(annotation)


def _coerce_value(name: str, annotation: Any, value: Any, dropped: list[str]) -> Any:
    if value is None:
        # A mapped source absent from the document: let a non-nullable field
        # (list, nested object) fall back to its default instead of failing.
        return None if _is_optional(annotation) or annotation is Any else _OMIT
    target = _unwrap_optional(annotation)
    origin = typing.get_origin(target)

    if target is str:
        if isinstance(value, str):
            return value
        if isinstance(value, list | tuple):
            items = [_text(v) for v in _flatten_scalars(value) if _text(v).strip()]
            if not items:
                return None if _is_optional(annotation) else _OMIT
            return items[0] if name in _FIRST_ITEM_FIELDS else _JOINER.join(items)
        if isinstance(value, _SCALARS):
            return _text(value)
        return _DROP

    if origin is list:
        (item_type,) = typing.get_args(target) or (Any,)
        if item_type is str:
            return [_text(v) for v in _flatten_scalars(value) if _text(v).strip()]
        if typing.get_origin(item_type) is dict or item_type is dict:
            items = value if isinstance(value, list) else [value]
            return [v for v in items if isinstance(v, dict)]
        return value if isinstance(value, list) else [value]

    if isinstance(target, type) and issubclass(target, BaseModel):
        if isinstance(value, dict):
            nested_dropped: list[str] = []
            coerced = coerce_for_model(target, value, nested_dropped)
            dropped.extend(f"{name}.{d}" for d in nested_dropped)
            return coerced
        if isinstance(value, list | tuple):
            scalars = _flatten_scalars(value)
            if not scalars:
                return _OMIT
            value = scalars[0]
        if isinstance(value, _SCALARS):
            for slot in ("label", "display"):
                if slot in target.model_fields:
                    return {slot: _text(value)}
        return _DROP

    if target is bool:
        return value if isinstance(value, bool | int | str) else _DROP

    if origin is dict or target is dict:
        return value if isinstance(value, dict) else _DROP

    return value


def coerce_for_model(
    model: type[BaseModel], data: dict[str, Any], dropped: list[str] | None = None
) -> dict[str, Any]:
    """Return a copy of ``data`` coerced toward ``model``'s field types."""
    sink = dropped if dropped is not None else []
    out: dict[str, Any] = {}
    for key, value in data.items():
        field = model.model_fields.get(key)
        if field is None:
            out[key] = value
            continue
        coerced = _coerce_value(key, field.annotation, value, sink)
        if coerced is _OMIT:
            continue
        if coerced is _DROP:
            sink.append(key)
            continue
        out[key] = coerced
    return out
