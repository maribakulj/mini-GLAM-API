"""Support levels A-D (spec V1 §2.1, decision I-2).

:func:`support_level` is a pure function: what the source is (detection),
what the registry says about it (entry), what was measured on it (live
checks) and whether visibility is proven. It touches no network and no
configuration, so every rule is unit-tested on its own.

Rules, in this order:

1. **D** — no usable interface (no entry, no adapter, or the source is
   another product than the entry), access refused, or visibility proof
   absent or failing. Never published; a live publication that falls to D
   is suspended.
2. **C** — experimental entry, a live check fails (a capability the
   registry promises is missing, or the capabilities could not be
   measured), or a version outside every ``supported_range`` (or unknown)
   for an entry that declares ranges. Published only with an expert
   acknowledgement (``publication.level_override``).
3. **A** — certified application profile, confirmed detection, version in
   a tested line, live checks and visibility passed.
4. **B** — otherwise: a certified engine or protocol, or a profile in its
   supported range but not in a tested line. Search engines (Elasticsearch,
   OpenSearch, Solr) cap here: the software that fills the index is unknown.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from app.connectors.contracts import Capabilities
from app.connectors.registry import RegistryEntry, parse_version

SupportLevel = Literal["A", "B", "C", "D"]
VisibilityProof = Literal["passed", "absent", "failed"]
DetectionClass = Literal[
    "confirmed", "probable", "protocol_recognized", "auth_required", "unsupported", "unknown"
]

# What each level means for publication, in operator words.
LEVEL_LABELS: dict[str, str] = {
    "A": "Certified",
    "B": "Compatible under conditions",
    "C": "Experimental: publication needs an expert acknowledgement",
    "D": "Not publishable",
}


@dataclass(frozen=True)
class SourceIdentity:
    """What detection established about the source."""

    product: str | None
    detection_class: DetectionClass
    version: str | None = None


@dataclass(frozen=True)
class LiveChecks:
    """Capabilities measured on the source, and the checks that failed.

    ``capabilities`` is ``None`` when they could not be measured.
    """

    capabilities: Capabilities | None
    failures: tuple[str, ...] = ()


@dataclass(frozen=True)
class LevelAssessment:
    level: SupportLevel
    reasons: tuple[str, ...]
    product: str | None = None
    version: str | None = None
    # A generic entry to continue with when a profile is not eligible for A.
    fallback: str | None = None
    notes: tuple[str, ...] = field(default=())

    @property
    def label(self) -> str:
        return LEVEL_LABELS[self.level]

    @property
    def publishable(self) -> bool:
        """Publishable without an acknowledgement (A and B)."""
        return self.level in {"A", "B"}

    def as_dict(self) -> dict[str, object]:
        return {
            "level": self.level,
            "label": self.label,
            "reasons": list(self.reasons),
            "product": self.product,
            "version": self.version,
            "fallback": self.fallback,
            "notes": list(self.notes),
        }


def _clean_version(version: str | None) -> str | None:
    """``8.15.3-SNAPSHOT`` → ``8.15.3``; ``None`` when unparsable."""
    if not version:
        return None
    head = version.split("-", 1)[0]
    try:
        parse_version(head)
    except ValueError:
        return None
    return head


def _missing_promises(entry: RegistryEntry, checks: LiveChecks) -> list[str]:
    caps = checks.capabilities
    if caps is None:
        return []
    return [name for name in entry.capabilities if not getattr(caps, name)]


def support_level(
    detection: SourceIdentity,
    entry: RegistryEntry | None,
    capabilities: LiveChecks,
    visibility: VisibilityProof,
) -> LevelAssessment:
    """The level of a source for publication (decision I-2)."""
    version = _clean_version(detection.version)
    product = entry.id if entry is not None else detection.product

    def _result(level: SupportLevel, reasons: list[str]) -> LevelAssessment:
        fallback = None
        if (
            entry is not None
            and entry.category == "application"
            and level != "A"
            and entry.fallback is not None
        ):
            fallback = entry.fallback
        notes: list[str] = []
        if fallback is not None:
            shown = f" {detection.version}" if detection.version else ""
            notes.append(
                f"{entry.label if entry else product}{shown} recognised but not certified: "
                f"continue with the generic {fallback} connector"
            )
        return LevelAssessment(level, tuple(reasons), product, version, fallback, tuple(notes))

    # D — never publishable.
    blocking: list[str] = []
    if entry is None:
        blocking.append("no connector profile for this source")
    elif not any(i.adapter for i in entry.interfaces):
        blocking.append(f"no connector implements {entry.label} in this version")
    elif detection.product is not None and detection.product != entry.id:
        blocking.append(f"the source answers as {detection.product}, not {entry.id}")
    if detection.detection_class == "auth_required":
        blocking.append("access to the source is refused")
    if visibility == "absent":
        blocking.append("no visibility proof: declare how Silene knows a record is public")
    elif visibility == "failed":
        blocking.append("the visibility proof fails on the source")
    if blocking or entry is None:
        return _result("D", blocking)

    # C — publication refused unless acknowledged.
    risky: list[str] = []
    qualification = entry.qualification
    if qualification.status == "experimental":
        risky.append(f"the {entry.label} connector is experimental")
    if capabilities.capabilities is None:
        risky.append("the source's capabilities could not be measured")
    risky.extend(capabilities.failures)
    for name in _missing_promises(entry, capabilities):
        risky.append(f"capability '{name}' promised for {entry.label} is missing")
    if qualification.supported_ranges:
        if version is None:
            risky.append(f"the {entry.label} version is unknown")
        elif not qualification.in_supported_range(version):
            risky.append(f"{entry.label} {version} is outside every supported range")
    elif detection.detection_class == "unsupported":
        risky.append(f"this {entry.label} version is not supported")
    if risky:
        return _result("C", risky)

    # A — certified application profile, proven on a tested line.
    tested = qualification.tested_line(version) if version else None
    if (
        entry.category == "application"
        and qualification.status == "certified"
        and detection.detection_class == "confirmed"
        and tested is not None
    ):
        return _result("A", [f"{entry.label} {version} is in tested line {tested.line}"])

    # B — everything else that passed.
    reasons: list[str] = []
    if entry.category in {"search_engine", "protocol"}:
        reasons.append(
            f"{entry.label} is a generic {entry.category.replace('_', ' ')}: the software "
            "that fills it is unknown, so the mapping and the visibility must be validated"
        )
    elif tested is None:
        reasons.append(f"{entry.label} {version} is supported but not in a tested line")
    else:
        reasons.append(f"{entry.label} was not confirmed by detection")
    return _result("B", reasons)
