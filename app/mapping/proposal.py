"""A mapping proposal per public field, from a profile and the sample (MAP-01, MAP-02).

Order of evidence (spec V1 §7.1 step 4):

1. the source's versioned mapping profile, when the registry names one:
   a rule whose source path holds values in the sample is
   ``profile_verified``; one whose path holds none is ``absent`` (a
   profile is validated against the data, never trusted blindly);
2. otherwise heuristics, on names (French and English synonyms) **and**
   on values (patterns, types, cardinality, distinct values):

   * ``strong_heuristic``: one path whose name and values agree;
   * ``ambiguous``: several such paths, or only one kind of evidence
     (a name whose values do not confirm it, values matching a pattern
     under an unrelated name); nothing is prefilled, the alternatives
     are listed;
   * ``absent``: nothing in the sample.

Categories, never probabilities (MAP-02). A proposal approves nothing:
publishing a field stays the operator's decision.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.config.models import Criticality, FieldMapping
from app.mapping.profile import FieldProfile

PROFILE_VERIFIED = "profile_verified"
STRONG_HEURISTIC = "strong_heuristic"
AMBIGUOUS = "ambiguous"
ABSENT = "absent"

# Patterns that make a value something other than free text.
_CODED = frozenset({"date", "uri", "ark", "isbn", "issn", "doi", "language"})
_CRITICALITY_RANK = {"optional": 0, "recommended": 1, "required": 2}
_TEMPLATE_NAME_RE = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")
_NAMESPACE_RE = re.compile(r"^(dc|dcterms|dct|ead|lido|marc|o)[_:.-]")

Check = Callable[[FieldProfile], str | None]


def _norm(name: str) -> str:
    """``properties.dcterms:Créateur`` → ``createur``."""
    segment = name.rsplit(".", 1)[-1].rsplit(":", 1)[-1].lower()
    segment = _NAMESPACE_RE.sub("", segment)
    segment = unicodedata.normalize("NFKD", segment)
    segment = "".join(c for c in segment if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", segment)


def _text(p: FieldProfile) -> bool:
    return "string" in p.value_types and not set(p.patterns) & _CODED


def _unique(p: FieldProfile) -> str | None:
    if (
        p.present == p.sampled
        and p.cardinality == "single"
        and p.distinct == p.present
        and p.value_types <= {"string", "integer"}
    ):
        return "one distinct value in every sampled record"
    return None


def _vocabulary(p: FieldProfile) -> str | None:
    if _text(p) and p.cardinality == "single" and p.distinct <= max(10, p.present // 5):
        return f"few distinct values ({p.distinct})"
    return None


def _varied_text(p: FieldProfile) -> str | None:
    if _text(p) and p.distinct >= max(1, p.present // 2):
        return "varied text values"
    return None


def _free_text(p: FieldProfile) -> str | None:
    if _text(p):
        return f"text values (about {round(p.avg_length)} characters)"
    return None


def _short_text(p: FieldProfile) -> str | None:
    if _text(p) and p.avg_length <= 200:
        return "short text values"
    return None


def _grouping(p: FieldProfile) -> str | None:
    if _text(p) and p.distinct <= max(10, p.present // 2):
        return f"few distinct values ({p.distinct})"
    return None


def _statement(p: FieldProfile) -> str | None:
    if "string" in p.value_types and "date" not in p.patterns:
        return "text values"
    return None


def _pattern(name: str, label: str, *, unless: str | None = None) -> Check:
    def check(p: FieldProfile) -> str | None:
        if name not in p.patterns or (unless is not None and unless in p.patterns):
            return None
        return f"{p.hits[name]} of {p.values} values look like {label}"

    return check


@dataclass(frozen=True)
class Target:
    """What a public field looks like in a source."""

    public_field: str
    names: frozenset[str]
    # Whether a path's values agree with the field: a reason, or ``None``.
    check: Check
    # Values specific enough to make a candidate under any name.
    signature: Check | None = None
    multi: bool = False
    criticality: Criticality = "optional"

    def named(self, path: str) -> bool:
        name = _norm(path)
        return (
            name in self.names
            or (name.endswith("s") and name[:-1] in self.names)
            or name + "s" in self.names
        )


def _names(*words: str) -> frozenset[str]:
    return frozenset(_norm(w) for w in words)


_DATE = _pattern("date", "dates")
TARGETS: tuple[Target, ...] = (
    Target(
        "id",
        _names("id", "_id", "identifier", "identifiant", "record_id", "uid"),
        _unique,
        criticality="required",
    ),
    Target(
        "type",
        _names(
            "type",
            "doctype",
            "record_type",
            "type_doc",
            "type_document",
            "nature",
            "genre",
            "object_type",
            "objectworktype",
            "unit_level",
        ),
        _vocabulary,
        criticality="required",
    ),
    Target(
        "title",
        _names("title", "titre", "name", "nom", "label", "intitulé", "unittitle", "appellation"),
        _varied_text,
        criticality="recommended",
    ),
    Target(
        "description",
        _names(
            "description",
            "abstract",
            "résumé",
            "summary",
            "note",
            "notes",
            "scopecontent",
            "présentation",
        ),
        _free_text,
    ),
    Target(
        "creators",
        _names(
            "creator",
            "créateur",
            "author",
            "auteur",
            "artist",
            "artiste",
            "maker",
            "origination",
            "photographer",
            "photographe",
        ),
        _short_text,
        multi=True,
    ),
    Target(
        "contributors",
        _names("contributor", "contributeur", "collaborator", "collaborateur"),
        _short_text,
        multi=True,
    ),
    Target(
        "subjects",
        _names(
            "subject",
            "sujet",
            "keyword",
            "mot_clé",
            "mots_clés",
            "thème",
            "theme",
            "topic",
            "matière",
            "indexation",
            "tag",
        ),
        _short_text,
        multi=True,
    ),
    Target(
        "languages",
        _names("language", "langue", "lang", "idiome"),
        _pattern("language", "language codes"),
        signature=_pattern("language", "language codes"),
        multi=True,
    ),
    Target(
        "date.display",
        _names(
            "date",
            "année",
            "year",
            "issued",
            "date_création",
            "date_de_création",
            "date_of_creation",
            "période",
            "period",
            "unitdate",
            "date_production",
        ),
        _DATE,
        # A system timestamp is not the date of the work.
        signature=_pattern("date", "dates", unless="datetime"),
    ),
    Target(
        "rights.label",
        _names(
            "rights",
            "droits",
            "droit",
            "license",
            "licence",
            "accessrights",
            "copyright",
            "rights_statement",
            "conditions_utilisation",
        ),
        _statement,
    ),
    Target(
        "collection.label",
        _names(
            "collection",
            "fonds",
            "item_set_title",
            "item_set_titles",
            "ispartof",
            "part_of",
            "ensemble",
            "set",
        ),
        _grouping,
    ),
    Target(
        "timestamps.updated_at",
        _names(
            "modified",
            "updated",
            "updated_at",
            "last_modified",
            "date_modified",
            "datestamp",
            "mis_à_jour",
            "date_modification",
            "date_maj",
            "changed",
            "last_update",
        ),
        _pattern("datetime", "timestamps"),
        signature=_pattern("datetime", "timestamps"),
    ),
    Target(
        "identifiers.ark",
        _names("ark"),
        _pattern("ark", "ARK identifiers"),
        signature=_pattern("ark", "ARK identifiers"),
    ),
    Target(
        "identifiers.isbn",
        _names("isbn"),
        _pattern("isbn", "ISBNs"),
        signature=_pattern("isbn", "ISBNs"),
    ),
    Target(
        "identifiers.issn",
        _names("issn"),
        _pattern("issn", "ISSNs"),
        signature=_pattern("issn", "ISSNs"),
    ),
    Target(
        "identifiers.doi", _names("doi"), _pattern("doi", "DOIs"), signature=_pattern("doi", "DOIs")
    ),
    Target(
        "identifiers.call_number",
        _names("cote", "call_number", "shelfmark", "shelf_mark"),
        _short_text,
    ),
    Target(
        "links.source",
        _names(
            "url",
            "uri",
            "link",
            "lien",
            "permalink",
            "source_url",
            "homepage",
            "handle",
            "landing_page",
        ),
        _pattern("uri", "web addresses"),
        signature=_pattern("uri", "web addresses"),
    ),
)
TARGETS_BY_FIELD = {t.public_field: t for t in TARGETS}


def default_criticality(public_field: str) -> str:
    target = TARGETS_BY_FIELD.get(public_field)
    return target.criticality if target is not None else "optional"


def stricter(a: str, b: str) -> str:
    return a if _CRITICALITY_RANK.get(a, 0) >= _CRITICALITY_RANK.get(b, 0) else b


def rule_sources(rule: FieldMapping) -> list[str]:
    """The source paths a rule reads (none for a constant)."""
    found = [rule.source] if rule.source else []
    found += list(rule.sources)
    if rule.mode == "template":
        found += list(rule.allowed_fields) or _TEMPLATE_NAME_RE.findall(rule.template or "")
    return list(dict.fromkeys(found))


def rule_dict(rule: FieldMapping) -> dict[str, Any]:
    """A rule as the apply route takes it back."""
    out = rule.model_dump(exclude_defaults=True)
    out.setdefault("mode", rule.mode)
    out.setdefault("criticality", rule.criticality)
    return out


def _item(
    public_field: str,
    category: str,
    reasons: list[str],
    *,
    rule: FieldMapping | None = None,
    alternatives: list[dict[str, Any]] | None = None,
    criticality: str | None = None,
) -> dict[str, Any]:
    return {
        "public_field": public_field,
        "source": rule.source if rule is not None else None,
        "mode": rule.mode if rule is not None else None,
        "category": category,
        "reasons": reasons,
        "alternatives": alternatives or [],
        "criticality": criticality or default_criticality(public_field),
        "rule": rule_dict(rule) if rule is not None else None,
    }


def _from_profile(
    public_field: str,
    rule: FieldMapping,
    profiles: dict[str, FieldProfile],
    profile_id: str,
    sampled: int,
) -> dict[str, Any]:
    criticality = stricter(rule.criticality, default_criticality(public_field))
    sources = rule_sources(rule)
    if not sources:
        return _item(
            public_field,
            PROFILE_VERIFIED,
            [f"profile {profile_id}: a constant value"],
            rule=rule,
            criticality=criticality,
        )
    held = [s for s in sources if s in profiles and profiles[s].present]
    if not held:
        return _item(
            public_field,
            ABSENT,
            [f"profile {profile_id} reads {', '.join(sources)}: no value in the sample"],
            criticality=criticality,
        )
    reasons = [f"profile {profile_id}"]
    reasons += [f"{s}: a value in {profiles[s].present} of {sampled} records" for s in held]
    target = TARGETS_BY_FIELD.get(public_field)
    if target is not None and all(target.check(profiles[s]) is None for s in held):
        reasons.append("the values do not look as expected: check the preview")
    return _item(public_field, PROFILE_VERIFIED, reasons, rule=rule, criticality=criticality)


def _depth(path: str) -> tuple[int, int, str]:
    return (path.count("."), len(path), path)


def _candidates(target: Target, profiles: dict[str, FieldProfile]) -> list[dict[str, Any]]:
    """Paths with evidence for ``target``, best first; one path per set of values."""
    found: list[dict[str, Any]] = []
    fingerprints: set[str] = set()
    for path in sorted(profiles, key=_depth):
        p = profiles[path]
        if not p.present:
            continue
        named = target.named(path)
        agrees = target.check(p)
        alone = target.signature(p) if target.signature is not None else None
        if not named and alone is None:
            continue
        if p.fingerprint in fingerprints:
            continue  # the same values under another name: listed once
        fingerprints.add(p.fingerprint)
        reasons = []
        if named:
            reasons.append(f"the name {path!r} matches")
        if agrees is not None:
            reasons.append(agrees)
        elif named:
            reasons.append("the values do not confirm the name")
        strength = 2 if named and agrees is not None else 1 if named else 0
        found.append({"source": path, "reasons": reasons, "_strength": strength, "_p": p})
    found.sort(key=lambda c: (-c["_strength"], -c["_p"].present, _depth(c["source"])))
    return found


def _mode(target: Target, p: FieldProfile) -> FieldMapping:
    if target.multi and p.cardinality == "single" and p.values and p.semicolons * 2 >= p.values:
        return FieldMapping(
            source=p.path, mode="split_list", separator=";", criticality=target.criticality
        )
    return FieldMapping(source=p.path, mode="direct", criticality=target.criticality)


def _public(candidate: dict[str, Any]) -> dict[str, Any]:
    return {"source": candidate["source"], "reasons": candidate["reasons"]}


def _heuristic(target: Target, profiles: dict[str, FieldProfile]) -> dict[str, Any]:
    candidates = _candidates(target, profiles)
    if not candidates:
        return _item(target.public_field, ABSENT, ["nothing in the sample matches"])
    strong = [c for c in candidates if c["_strength"] == 2]
    if len(strong) == 1:
        best = strong[0]
        return _item(
            target.public_field,
            STRONG_HEURISTIC,
            best["reasons"],
            rule=_mode(target, best["_p"]),
            alternatives=[_public(c) for c in candidates if c is not best],
        )
    reason = (
        "several fields match: choose one"
        if len(strong) > 1 or len(candidates) > 1
        else "only one kind of evidence: confirm it"
    )
    # Nothing is prefilled: the operator picks among the alternatives.
    return _item(
        target.public_field,
        AMBIGUOUS,
        [reason],
        alternatives=[_public(c) for c in candidates],
    )


def propose(
    profiles: dict[str, FieldProfile],
    sampled: int,
    *,
    profile_id: str | None = None,
    profile_rules: dict[str, FieldMapping] | None = None,
) -> list[dict[str, Any]]:
    """One item per public field: ``public_field``, ``source``, ``mode``,
    ``category``, ``reasons``, ``alternatives``, ``criticality``, ``rule``."""
    rules = profile_rules or {}
    items: list[dict[str, Any]] = []
    fields = [t.public_field for t in TARGETS] + [f for f in rules if f not in TARGETS_BY_FIELD]
    for public_field in fields:
        if public_field in rules and profile_id is not None:
            items.append(
                _from_profile(public_field, rules[public_field], profiles, profile_id, sampled)
            )
        else:
            items.append(_heuristic(TARGETS_BY_FIELD[public_field], profiles))
    return items


def proposed_mapping(items: list[dict[str, Any]]) -> dict[str, FieldMapping]:
    """The rules a proposal prefills (``profile_verified``, ``strong_heuristic``)."""
    return {
        item["public_field"]: FieldMapping.model_validate(item["rule"])
        for item in items
        if item["rule"] is not None
    }
