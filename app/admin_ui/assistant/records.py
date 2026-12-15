"""Screen 3: the records, before and after (spec V1 §5.2; MAP-01, MAP-02, lot L4-c).

The mapping proposal (:mod:`app.mapping.service`) is shown on a sample
with real records before and after; the operator ticks what to show.
Rules and approvals apply together, through
:func:`app.publication.service.apply_config`; nothing is shown that the
operator did not tick (MAP-02).

Passing needs a stable identifier (a rule for ``id``): without one the
records cannot be kept apart, and the choice is refused (``400
record_identifier_missing``). The type always has a value (the source's,
or ``record``). A field Silene could not place is listed for the expert
mapping page (§5.3: "N fields need your choice").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.admin_ui.assistant.state import AssistantState
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.dependencies import container
from app.errors import AppError
from app.publication.models import SERVING_STATUSES, FieldUsage

# Structural fields: always part of a record, never a choice.
STRUCTURAL = ("id", "type")
# A shown text field is searchable as well: searching it reveals nothing
# that is not already displayed.
SEARCHABLE = frozenset({"title", "description", "creators", "contributors", "subjects"})
PREVIEW_RECORDS = 3


def params_for(src: Any, state: AssistantState) -> dict[str, Any]:
    """How the sample reads ``src``: its sync parameters, or the file kept for it."""
    from app.admin_api.imports import pull_params
    from app.admin_ui.assistant.source import FILE_KINDS

    if src.kind in FILE_KINDS.values():
        staged = state.file
        if staged is None:
            raise AppError(
                "upload_required",
                "Give the file again: Silene keeps no copy of it once copied",
                {"source_id": src.id},
                status_code=409,
            )
        return {"file_path": staged.path, "file_format": staged.format}
    return dict(pull_params(src))


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(_text(v) for v in value if v not in (None, "", [], {}))
    if isinstance(value, dict):
        return "; ".join(f"{k}: {_text(v)}" for k, v in value.items())
    return "" if value is None else str(value)


def _rows(doc: dict[str, Any] | None) -> list[tuple[str, str]]:
    """A source document as ``(name, text)`` rows; nested terms flattened once."""
    rows: list[tuple[str, str]] = []
    for key, value in (doc or {}).items():
        if str(key).startswith("@"):
            continue  # Silene's own annotation (``@sets``)
        if isinstance(value, dict):
            rows.extend((str(k), _text(v)) for k, v in value.items())
        else:
            rows.append((str(key), _text(value)))
    return [(k, v) for k, v in rows if v]


def _value(record: dict[str, Any] | None, dotted: str) -> str:
    node: Any = record or {}
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return ""
        node = node.get(part)
    return _text(node)


@dataclass(frozen=True)
class Choice:
    """A piece of information the operator may show."""

    field: str
    category: str
    shown: bool


@dataclass(frozen=True)
class Preview:
    choices: list[Choice]
    undecided: list[str]
    missing: list[str]
    records: list[dict[str, Any]]
    sampled: int
    invalid: int
    # Whether the records have a stable identifier the assistant can use.
    identified: bool


def _proposal(src: Any, state: AssistantState, live: AppConfig) -> dict[str, Any]:
    from app.mapping.sample import DEFAULT_LIMIT
    from app.mapping.service import propose_for_source

    return propose_for_source(src.id, src.kind, params_for(src, state), live, DEFAULT_LIMIT)


def preview(src: Any, state: AssistantState) -> Preview:
    """The proposal on a fresh sample: choices, and records before/after."""
    live = container.config_manager.config
    return preview_of(_proposal(src, state, live), live)


def preview_of(proposal: dict[str, Any], live: AppConfig) -> Preview:
    choices: list[Choice] = []
    undecided: list[str] = []
    missing: list[str] = []
    identified = False
    for item in proposal["proposal"]:
        name = item["public_field"]
        if name == "id":
            identified = item["rule"] is not None
        if name in STRUCTURAL:
            if item["rule"] is None and item["category"] == "ambiguous" and name == "id":
                undecided.append(name)
            continue
        if item["rule"] is not None:
            shown = name in live.publication.fields and live.publication.displays(name)
            choices.append(Choice(name, item["category"], shown))
        elif item["category"] == "ambiguous":
            undecided.append(name)
        else:
            missing.append(name)
    records = [
        {
            "before": _rows(pair["before"]),
            "after": [(c.field, _value(pair["after"], c.field)) for c in choices],
        }
        for pair in proposal["preview"]
        if pair["status"] == "ok"
    ][:PREVIEW_RECORDS]
    return Preview(
        choices=choices,
        undecided=undecided,
        missing=missing,
        records=records,
        sampled=int(proposal["sampled"]),
        invalid=int(proposal["validation"]["invalid"]),
        identified=identified,
    )


class ChoiceRefused(Exception):
    """A refused choice, with the proposal already read from the source.

    The page shows it again as it is: a refusal never reads the source a
    third time (the proposal and :func:`~app.mapping.service.apply_mapping`
    each read a sample).
    """

    def __init__(self, error: AppError, preview: Preview) -> None:
        super().__init__(error.message)
        self.error = error
        self.preview = preview


def _changes(live: AppConfig, target: AppConfig) -> bool:
    a = live.model_dump(mode="json")
    b = target.model_dump(mode="json")
    return (a["mapping"], a["publication"]["fields"]) != (b["mapping"], b["publication"]["fields"])


def _in_service(live: AppConfig) -> AppError:
    return AppError(
        "publication_in_service",
        "Publication is in service: what it shows changes only through a verification. "
        "Unpublish first (Remove Silene), then choose, verify and publish again",
        {"status": live.publication.status, "screen": "records"},
        status_code=409,
    )


def choose(
    src: Any, state: AssistantState, shown: list[str], *, key_id: str | None = None
) -> list[str]:
    """Apply the proposed rules of ``shown`` (and the structural ones), approved
    for display; warnings. The copy is queued by the caller.

    While the publication serves, a choice that would change what it shows
    is refused (``409 publication_in_service``): it would go live at once,
    without the checks of screen 5 (INS-11). The choice in force is kept
    as it is.

    A refusal once the source was sampled is a :class:`ChoiceRefused`.
    """
    from app.mapping.service import apply_mapping, mapping_candidate

    wanted = list(dict.fromkeys(shown))
    if not wanted:
        raise AppError(
            "invalid_parameter",
            "Choose at least one piece of information to show",
            {"field": "show"},
            status_code=400,
        )
    live = container.config_manager.config
    proposal = _proposal(src, state, live)
    try:
        rules = {
            item["public_field"]: item["rule"]
            for item in proposal["proposal"]
            if item["rule"] is not None
        }
        if "id" not in rules:
            raise AppError(
                "record_identifier_missing",
                "The records have no identifier Silene can rely on",
                {"field": "id"},
                status_code=400,
            )
        offered = [name for name in rules if name not in STRUCTURAL]
        unknown = [name for name in wanted if name not in offered]
        if unknown:
            raise AppError(
                "invalid_parameter",
                "This information cannot be shown from this source",
                {"field": "show", "values": unknown},
                status_code=400,
            )
        mapped = {name: rules[name] for name in (*STRUCTURAL, *wanted) if name in rules}
        approvals = {name: FieldUsage(display=True, search=name in SEARCHABLE) for name in wanted}
        if live.publication.status in SERVING_STATUSES:
            if _changes(live, mapping_candidate(live, mapped, approvals)):
                raise _in_service(live)
            return []  # the choice in force: nothing to apply
        result = apply_mapping(
            src.kind,
            params_for(src, state),
            mapped,
            live,
            approvals=approvals,
            note=RevisionNote(
                reason=f"assistant: shown fields ({', '.join(wanted)})"[:500], key_id=key_id
            ),
        )
    except AppError as exc:
        raise ChoiceRefused(exc, preview_of(proposal, live)) from None
    return list(result["warnings"])


def shown_fields(live: AppConfig) -> list[str]:
    return [n for n in live.publication.uses("display") if n not in STRUCTURAL]
