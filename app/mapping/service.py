"""The mapping proposal and its application, for the admin API (lot L4-c).

:func:`propose_for_source` samples a declared source, profiles it,
proposes a rule per public field and previews the proposal on the
sample; nothing is written anywhere. :func:`apply_mapping` takes the
operator's choice (possibly edited), checks it on a fresh sample and
applies it through :func:`app.publication.service.apply_config`. It
replaces ``mapping`` only: ``publication.fields`` is never touched, so a
newly mapped field is published only once the operator approves it
(MAP-02). The one exception is a caller that carries the operator's own
approvals (the simple Omeka S assistant, lot L4-d): rules and approvals
are then validated and applied together, as one candidate.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.config.models import AppConfig, FieldMapping
from app.config.revisions import RevisionNote
from app.errors import AppError
from app.mapping.preview import candidate_config, evaluate, in_scope
from app.mapping.profile import FieldProfile, profile_documents
from app.mapping.proposal import (
    default_criticality,
    propose,
    proposed_mapping,
    rule_sources,
    stricter,
)
from app.mapping.sample import DEFAULT_LIMIT, sample_source
from app.publication.models import FieldUsage
from app.schemas.record import Record

# The registry entry describing each pulled source kind.
_REGISTRY_BY_KIND = {
    "omeka_s": "omeka-s",
    "oaipmh": "oai-pmh",
    "sru": "sru",
    "koha": "koha",
    "atom": "atom",
    "collectiveaccess": "collectiveaccess",
}


def mapping_profile(
    kind: str, variant: str | None = None
) -> tuple[str | None, dict[str, FieldMapping]]:
    """``(profile id, rules)`` of the registry profile for ``kind``; ``(None, {})``.

    ``variant`` is the source's MARC flavour where the registry names a
    profile per flavour (Koha, I-46). A profile the registry names but
    Silene does not ship gives nothing: heuristics alone then propose.
    """
    from app.connectors.registry import load_mapping_profile, load_registry

    entry = load_registry().get(_REGISTRY_BY_KIND.get(kind, ""))
    if entry is None:
        return None, {}
    profile_id = entry.mapping_profile
    for name, flavour_profile in entry.variant_mapping_profiles.items():
        if name == variant:
            profile_id = flavour_profile
    if profile_id is None:
        return None, {}
    try:
        return profile_id, load_mapping_profile(profile_id)
    except KeyError:
        return None, {}


def source_variant(kind: str, params: dict[str, Any]) -> str | None:
    """The MARC flavour a source is read in, where its profile depends on it."""
    if kind == "koha":
        return str(params.get("marc_flavor") or "") or None
    return None


def propose_for_source(
    source_id: int, kind: str, params: dict[str, Any], live: AppConfig, limit: int
) -> dict[str, Any]:
    """The proposal response: profile, proposal, validation and preview."""
    sample = sample_source(kind, params, limit)
    docs = in_scope(sample, live)
    profiles = profile_documents(docs)
    profile_id, rules = mapping_profile(kind, source_variant(kind, params))
    items = propose(profiles, len(docs), profile_id=profile_id, profile_rules=rules)
    for item in items:
        item["displayed"] = live.publication.displays(item["public_field"])
    # The preview shows every proposed field, as if approved (candidate only).
    candidate = candidate_config(live, proposed_mapping(items), display_all=True)
    validation, preview = evaluate(sample, candidate, profiles)
    result: dict[str, Any] = {
        "source_id": source_id,
        "kind": kind,
        "profile": profile_id,
        "sampled": len(sample.records),
        "fields": [p.as_dict() for p in profiles.values()],
        "proposal": items,
        "validation": validation,
        "preview": preview,
    }
    if kind == "koha":
        from app.sync.koha import propose_flavour

        # The flavour the records show, for the operator to confirm (I-46).
        result["marc_flavour"] = {
            "confirmed": source_variant(kind, params),
            "proposed": propose_flavour([doc for _rid, doc in sample.records]),
        }
    return result


def _invalid(message: str, problems: list[str]) -> AppError:
    return AppError("mapping_invalid", message, {"problems": problems}, status_code=422)


def known_public_field(name: str) -> bool:
    """Whether ``name`` is a field (or ``block.field``) of the public record."""
    head, _, tail = name.partition(".")
    info = Record.model_fields.get(head)
    if info is None:
        return False
    if not tail:
        return True
    annotation = info.annotation
    for candidate in getattr(annotation, "__args__", (annotation,)):
        fields = getattr(candidate, "model_fields", None)
        if fields is not None and tail in fields:
            return True
    return False


def parse_rules(fields: dict[str, dict[str, Any]]) -> dict[str, FieldMapping]:
    """The operator's rules, each a valid :class:`FieldMapping` for a known field."""
    rules: dict[str, FieldMapping] = {}
    problems: list[str] = []
    for name, raw in fields.items():
        if not known_public_field(name):
            problems.append(f"{name}: not a field of the public record")
            continue
        try:
            rules[name] = FieldMapping.model_validate(raw)
        except ValidationError as exc:
            first = exc.errors(include_url=False, include_input=False)[0]
            problems.append(f"{name}: {first['msg']}")
    if problems:
        raise _invalid("The mapping is not valid", problems)
    return rules


def check_on_sample(rules: dict[str, FieldMapping], profiles: dict[str, FieldProfile]) -> list[str]:
    """Refuse a required field read from paths absent from the sample; warn otherwise."""
    problems: list[str] = []
    warnings: list[str] = []
    for name, rule in rules.items():
        sources = rule_sources(rule)
        if not sources or any(s in profiles and profiles[s].present for s in sources):
            continue
        message = f"{name}: {', '.join(sources)} holds no value in the sample"
        if stricter(rule.criticality, default_criticality(name)) == "required":
            problems.append(message)
        else:
            warnings.append(message)
    if problems:
        raise _invalid("A required field reads nothing in the source", problems)
    return warnings


def _validated(
    live: AppConfig,
    rules: dict[str, FieldMapping],
    approvals: dict[str, FieldUsage] | None = None,
) -> AppConfig:
    payload = live.model_dump(mode="python")
    payload["mapping"] = {name: rule.model_dump() for name, rule in rules.items()}
    if approvals is not None:
        payload["publication"]["fields"] = {
            name: usage.model_dump() for name, usage in approvals.items()
        }
    try:
        return AppConfig.model_validate(payload)
    except ValidationError as exc:
        problems = [str(e["msg"]) for e in exc.errors(include_url=False, include_input=False)]
        raise _invalid("The configuration would not be valid with this mapping", problems) from exc


def mapping_candidate(
    live: AppConfig,
    fields: dict[str, dict[str, Any]],
    approvals: dict[str, FieldUsage] | None = None,
) -> AppConfig:
    """The configuration :func:`apply_mapping` would apply, the source not read."""
    return _validated(live, parse_rules(fields), approvals)


def apply_mapping(
    kind: str,
    params: dict[str, Any],
    fields: dict[str, dict[str, Any]],
    live: AppConfig,
    limit: int = DEFAULT_LIMIT,
    *,
    approvals: dict[str, FieldUsage] | None = None,
    note: RevisionNote | None = None,
) -> dict[str, Any]:
    """Replace ``mapping`` with the operator's rules (``note``: who and why, OPS-01).

    ``publication.fields`` is unchanged, unless ``approvals`` carries the
    operator's own choice of uses: it then replaces ``publication.fields``
    in the same candidate (lot L4-d). Nothing is ever approved here on the
    operator's behalf.
    """
    from app.publication.service import apply_config

    rules = parse_rules(fields)
    sample = sample_source(kind, params, limit)
    profiles = profile_documents(in_scope(sample, live))
    warnings = check_on_sample(rules, profiles)
    candidate = _validated(live, rules, approvals)
    report, _pairs = evaluate(sample, candidate, profiles, preview=0)
    if report["invalid"]:
        warnings.append(f"{report['invalid']} of {report['records']} sampled records do not map")
    if report["id_collisions"]:
        warnings.append("Several sampled records share an identifier")
    note = note or RevisionNote(reason=f"mapping applied ({kind})")
    warnings += [w.message for w in apply_config(candidate, base=live, note=note)]
    return {
        "applied": sorted(rules),
        "not_displayed": sorted(n for n in rules if not candidate.publication.displays(n)),
        "warnings": warnings,
    }
