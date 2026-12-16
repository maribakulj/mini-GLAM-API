"""Support levels A-D (spec V1 §2.1, decision I-2).

:func:`support_level` is a pure function: what the source is (detection),
what the registry says about it (entry), what was measured on it (live
checks) and whether visibility is proven. It touches no network and no
configuration, so every rule is unit-tested on its own.

Rules, in this order:

1. **D** — no usable interface (no entry, no adapter, or the source is
   another product than the entry, unless the entry is that product's
   generic fallback), access refused, or visibility proof absent or
   failing. Never published; a live publication that falls to D is
   suspended. Then, for a recognised product that declares
   ``unsafe_ranges`` (decision I-42), whatever the connector chosen: a
   version in one, or a version that cannot be read, is D too, with no
   fallback and no acknowledgement.
2. **C** — experimental entry, a live check fails (a capability the
   registry promises is missing, or the capabilities could not be
   measured), or a version outside every ``supported_range`` (or unknown)
   for an entry that declares ranges. Published only with an expert
   acknowledgement (``publication.level_override``). An engine whose root
   needs ``monitor`` (refused with 403) is identified from its indices'
   ``index.version.created``: C only when that proves no product or a
   floor past every range, else B with the unverified version as a reason.
3. **A** — certified application profile, confirmed detection, version in
   a tested line (of the source's MARC flavour, when the line names its
   flavours: decision I-46), live checks and visibility passed.
4. **B** — otherwise: a certified engine or protocol, or a profile in its
   supported range but not in a tested line. Search engines (Elasticsearch,
   OpenSearch, Solr) cap here: the software that fills the index is unknown.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from app.connectors.contracts import Capabilities
from app.connectors.registry import RegistryEntry, load_registry, parse_version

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
    # The cluster root was refused (no ``monitor`` privilege): the product
    # and ``version_floor`` come from the indices' ``index.version.created``
    # (decision I-2). ``product`` is None when nothing proves it.
    restricted: bool = False
    # The newest index creator: the cluster is at least this version.
    version_floor: str | None = None
    # The MARC flavour of the source's records, once confirmed (I-46).
    variant: str | None = None
    # The version of the protocol a generic connector reads (OAI-PMH
    # ``2.0``), when ``product`` is an application recognised behind it.
    protocol_version: str | None = None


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
    # What the live checks found wrong with the fields and capabilities
    # Silene relies on (MAP-05: a field gone, a capability missing), and
    # whether visibility is proven; shown by the dashboard (lot L6-d).
    schema_alerts: tuple[str, ...] = field(default=())
    visibility: VisibilityProof | None = None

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
            "schema_alerts": list(self.schema_alerts),
            "visibility": self.visibility,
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


def _above_every_range(entry: RegistryEntry, floor: str) -> bool:
    """True when a cluster at least ``floor`` is past every supported range."""
    ranges = entry.qualification.supported_ranges
    return bool(ranges) and all(
        not r.contains(floor) and parse_version(floor) >= parse_version(r.maximum_exclusive)
        for r in ranges
    )


def _missing_promises(entry: RegistryEntry, checks: LiveChecks) -> list[str]:
    caps = checks.capabilities
    if caps is None:
        return []
    return [name for name in entry.capabilities if not getattr(caps, name)]


def _recognised(detection: SourceIdentity, entry: RegistryEntry | None) -> RegistryEntry | None:
    """The registry entry of the product the source is, if any.

    The product detection recognised; or the entry itself when the
    operator chose that product's own connector, recognised or not (its
    unsafe ranges apply all the same, I-42).
    """
    if detection.product is None:
        return None
    if entry is not None and detection.product == entry.id:
        return entry
    if detection.detection_class not in _RECOGNISED:
        return None
    return load_registry().get(detection.product)


_RECOGNISED = frozenset({"confirmed", "probable", "unsupported"})


def _unsafe(recognised: RegistryEntry, version: str | None) -> tuple[list[str], list[str]]:
    """``(reasons, notes)`` of level D from ``recognised``'s unsafe ranges (I-42)."""
    if not recognised.unsafe_ranges:
        return [], []
    fixes = sorted({r.fix for r in recognised.unsafe_ranges})
    if version is None:
        return (
            [
                f"the {recognised.label} version cannot be read: a version that serves "
                "records the source hides cannot be excluded"
            ],
            [
                *fixes,
                f"make the {recognised.label} version readable at this address (its public "
                "pages, not hidden by a proxy or a modified theme), then check again",
            ],
        )
    unsafe = recognised.unsafe_range(version)
    if unsafe is None:
        return [], []
    return (
        [f"{recognised.label} {version}: {unsafe.reason} ({unsafe.reference})"],
        [unsafe.fix],
    )


def support_level(
    detection: SourceIdentity,
    entry: RegistryEntry | None,
    capabilities: LiveChecks,
    visibility: VisibilityProof,
) -> LevelAssessment:
    """The level of a source for publication (decision I-2).

    ``entry`` is the connector chosen; ``detection.product`` the product
    recognised, which may differ when ``entry`` is its generic fallback
    (an OAI-PMH repository recognised as Koha, read in generic mode).
    """
    version = _clean_version(detection.version)
    product = entry.id if entry is not None else detection.product
    recognised = _recognised(detection, entry)
    alerts = list(capabilities.failures)
    if capabilities.capabilities is None:
        alerts.append("the source's capabilities could not be measured")
    if entry is not None:
        alerts.extend(
            f"capability '{name}' promised for {entry.label} is missing"
            for name in _missing_promises(entry, capabilities)
        )
    if visibility == "failed":
        alerts.append("the visibility proof fails on the source")

    def _result(
        level: SupportLevel, reasons: list[str], extra: tuple[str, ...] = ()
    ) -> LevelAssessment:
        fallback = None
        if (
            entry is not None
            and entry.category == "application"
            and level != "A"
            and entry.fallback is not None
            and not extra
        ):
            fallback = entry.fallback
        notes: list[str] = list(extra)
        if fallback is not None:
            shown = f" {detection.version}" if detection.version else ""
            notes.append(
                f"{entry.label if entry else product}{shown} recognised but not certified: "
                f"continue with the generic {fallback} connector"
            )
        return LevelAssessment(
            level,
            tuple(reasons),
            product,
            version,
            fallback,
            tuple(notes),
            schema_alerts=tuple(alerts),
            visibility=visibility,
        )

    # D — never publishable.
    blocking: list[str] = []
    if entry is None:
        blocking.append("no connector profile for this source")
    elif not any(i.adapter for i in entry.interfaces):
        blocking.append(f"no connector implements {entry.label} in this version")
    elif (
        detection.product is not None
        and detection.product != entry.id
        and (recognised is None or recognised.fallback != entry.id)
    ):
        blocking.append(f"the source answers as {detection.product}, not {entry.id}")
    if detection.detection_class == "auth_required":
        blocking.append("access to the source is refused")
    if visibility == "absent":
        blocking.append("no visibility proof: declare how Silene knows a record is public")
    elif visibility == "failed":
        blocking.append("the visibility proof fails on the source")
    if blocking or entry is None:
        return _result("D", blocking)
    # D — a recognised product in a version that leaks, or of unknown
    # version, whatever the connector (I-42): never a fallback, never an
    # acknowledgement.
    if recognised is not None:
        unsafe, fixes = _unsafe(recognised, version)
        if unsafe:
            return _result("D", unsafe, tuple(fixes))
    if recognised is not None and recognised.id != entry.id:
        # The generic fallback of a recognised product, in a safe version:
        # judged as the protocol it reads (I-2).
        version = _clean_version(detection.protocol_version)
        detection = replace(
            detection, product=None, version=version, detection_class="protocol_recognized"
        )

    # C — publication refused unless acknowledged.
    risky: list[str] = []
    qualification = entry.qualification
    if qualification.status == "experimental":
        risky.append(f"the {entry.label} connector is experimental")
    elif qualification.status == "none":
        # Not even experimental: only an acknowledgement publishes it.
        risky.append(f"the {entry.label} connector is not qualified")
    if capabilities.capabilities is None:
        risky.append("the source's capabilities could not be measured")
    risky.extend(capabilities.failures)
    for name in _missing_promises(entry, capabilities):
        risky.append(f"capability '{name}' promised for {entry.label} is missing")
    floor = _clean_version(detection.version_floor)
    if qualification.supported_ranges:
        if version is None and detection.restricted and entry.category == "search_engine":
            # No ``monitor``: the version stays unknown, a condition of B
            # unless the product is unproven or the floor is past every range.
            if detection.product is None:
                risky.append(
                    f"the product cannot be verified without the cluster monitor privilege "
                    f"(indices created before {entry.label} 8)"
                )
            elif floor is not None and _above_every_range(entry, floor):
                risky.append(
                    f"indices created by {entry.label} {floor} or later: "
                    "outside every supported range"
                )
        elif version is None:
            risky.append(f"the {entry.label} version is unknown")
        elif not qualification.in_supported_range(version):
            risky.append(f"{entry.label} {version} is outside every supported range")
    elif detection.detection_class == "unsupported":
        risky.append(f"this {entry.label} version is not supported")
    if risky:
        return _result("C", risky)

    # A — certified application profile, proven on a tested line (and, for
    # a line qualified per MARC flavour, on a flavour it was tested with).
    tested = qualification.tested_line(version, detection.variant) if version else None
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
        if detection.restricted and version is None:
            shown = f"; indices created by {entry.label} {floor} or later" if floor else ""
            reasons.append(
                "cluster version not verified: the account has no cluster monitor privilege" + shown
            )
            result = _result("B", reasons)
            return replace(
                result,
                notes=(
                    *result.notes,
                    "grant monitor (Elasticsearch) or cluster:monitor/main (OpenSearch) "
                    "to verify the version against the supported range",
                ),
            )
    elif tested is None and version and qualification.line_variants(version):
        tried = ", ".join(qualification.line_variants(version))
        flavour = detection.variant or "unconfirmed"
        reasons.append(
            f"{entry.label} {version}: the {flavour} MARC flavour is not one this line was "
            f"tested with ({tried})"
        )
    elif tested is None:
        reasons.append(f"{entry.label} {version} is supported but not in a tested line")
    else:
        reasons.append(f"{entry.label} was not confirmed by detection")
    return _result("B", reasons)
