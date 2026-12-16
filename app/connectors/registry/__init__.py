"""Versioned, declarative registry of connector profiles (CON-01, CON-02).

One YAML file per engine, protocol or application, shipped inside the
package and validated by :class:`RegistryEntry` (``registry_version: 1``)
when Silene starts and in CI. Nothing is downloaded or executed: a
profile update arrives with a new version of Silene (decision I-1).

The public compatibility page (``docs/compatibility.md``) is generated
from these files by ``python -m app.connectors.registry``; a test fails
when the page is out of date.
"""

from __future__ import annotations

import re
from datetime import date
from functools import cache, lru_cache
from importlib import resources
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config.models import FieldMapping

REGISTRY_VERSION = 1

_Strict = ConfigDict(extra="forbid", frozen=True)

Category = Literal["search_engine", "protocol", "application", "file", "local_store"]
Mode = Literal["direct", "mirror"]
QualificationStatus = Literal["certified", "experimental", "none"]
VisibilityStrategy = Literal[
    "field_predicate",
    "verified_public_surface",
    "public_api_scope",
    "harvest_scope",
    "file_scope",
    "none",
]
Protocol = Literal[
    "es_rest", "solr_rest", "oai_pmh", "sru", "rest_json", "graphql", "file", "sqlite_fts5"
]
Credentials = Literal["anonymous_preferred", "anonymous_only", "basic_or_bearer", "none"]
# The boolean fields of :class:`app.connectors.contracts.Capabilities` an
# entry may promise; a promised one missing on the source is level C (I-2).
CapabilityName = Literal[
    "text_search",
    "lookup",
    "filters",
    "facets",
    "sorts",
    "suggest",
    "date_range",
    "enumeration",
    "exact_totals",
    "deletions",
]

_VERSION_RE = re.compile(r"^\d+(\.\d+){0,2}$")


def parse_version(text: str) -> tuple[int, ...]:
    """``"8.15.3"`` → ``(8, 15, 3)``; raises ``ValueError`` on anything else."""
    if not _VERSION_RE.match(text):
        raise ValueError(f"not a version number: {text!r}")
    return tuple(int(part) for part in text.split("."))


def _padded(*versions: str) -> tuple[tuple[int, ...], ...]:
    """``versions`` parsed and padded with zeros to one width."""
    parsed = [parse_version(v) for v in versions]
    width = max(len(p) for p in parsed)
    return tuple(p + (0,) * (width - len(p)) for p in parsed)


def _within(version: str, minimum: str, maximum_exclusive: str) -> bool:
    v, lo, hi = _padded(version, minimum, maximum_exclusive)
    return lo <= v < hi


class VersionRange(BaseModel):
    """A closed, justified range: ``minimum <= v < maximum_exclusive``.

    CON-01 forbids open bounds such as "every 7+ version": both ends are
    required, and the justification says why the range is supported.
    """

    model_config = _Strict

    minimum: str
    maximum_exclusive: str
    justification: str = Field(min_length=10)

    @model_validator(mode="after")
    def _ordered(self) -> VersionRange:
        if parse_version(self.minimum) >= parse_version(self.maximum_exclusive):
            raise ValueError(f"empty range {self.minimum} .. {self.maximum_exclusive}")
        return self

    def contains(self, version: str) -> bool:
        return _within(version, self.minimum, self.maximum_exclusive)


class UnsafeRange(BaseModel):
    """Versions that leak what the source hides (decision I-42).

    ``minimum <= v < maximum_exclusive`` (``minimum`` may be ``0``). A
    source recognised in one is level D, with no fallback and no
    acknowledgement; so is a source whose version cannot be read, for a
    product that declares such ranges.
    """

    model_config = _Strict

    minimum: str
    maximum_exclusive: str
    reason: str = Field(min_length=10)
    fix: str = Field(min_length=10)
    reference: str = Field(min_length=3)

    @model_validator(mode="after")
    def _ordered(self) -> UnsafeRange:
        if parse_version(self.minimum) >= parse_version(self.maximum_exclusive):
            raise ValueError(f"empty unsafe range {self.minimum} .. {self.maximum_exclusive}")
        return self

    def contains(self, version: str) -> bool:
        return _within(version, self.minimum, self.maximum_exclusive)

    def overlaps(self, other: VersionRange) -> bool:
        a_lo, b_lo, a_hi, b_hi = _padded(
            self.minimum, other.minimum, self.maximum_exclusive, other.maximum_exclusive
        )
        return max(a_lo, b_lo) < min(a_hi, b_hi)


# A MARC flavour a tested line was qualified in (decision I-46).
Variant = Literal["marc21", "unimarc"]


class TestedVersion(BaseModel):
    """One line qualified against the real software in CI."""

    model_config = _Strict

    line: str
    exact: str
    qualified_on: date
    ci: str = Field(min_length=3)
    dataset: str = Field(min_length=3)
    # The MARC flavour of the source this line was qualified with, for a
    # profile whose sources come in several (Koha, decision I-46).
    variant: Variant | None = None

    @field_validator("line", "exact")
    @classmethod
    def _version(cls, value: str) -> str:
        parse_version(value)
        return value

    @model_validator(mode="after")
    def _exact_in_line(self) -> TestedVersion:
        if not self.exact.startswith(self.line + ".") and self.exact != self.line:
            raise ValueError(f"{self.exact} is not in line {self.line}")
        return self


class Qualification(BaseModel):
    model_config = _Strict

    status: QualificationStatus
    tested_versions: tuple[TestedVersion, ...] = ()
    supported_ranges: tuple[VersionRange, ...] = ()
    # Why the entry is not (yet) certified, and what would certify it.
    note: str | None = None

    @model_validator(mode="after")
    def _certified_means_tested(self) -> Qualification:
        if self.status == "certified":
            if not self.tested_versions or not self.supported_ranges:
                raise ValueError("a certified entry needs tested_versions and supported_ranges")
            for tested in self.tested_versions:
                if not any(r.contains(tested.exact) for r in self.supported_ranges):
                    raise ValueError(f"tested version {tested.exact} is outside every range")
        elif self.note is None:
            raise ValueError("an entry that is not certified explains why in `note`")
        return self

    def in_supported_range(self, version: str) -> bool:
        return any(r.contains(version) for r in self.supported_ranges)

    def _lines(self, version: str) -> list[TestedVersion]:
        return [
            t for t in self.tested_versions if version == t.line or version.startswith(t.line + ".")
        ]

    def tested_line(self, version: str, variant: str | None = None) -> TestedVersion | None:
        """The tested line ``version`` is in, for ``variant`` when lines name one.

        A line qualified per MARC flavour (I-46) matches only a source of a
        flavour it was tested with: an unknown flavour matches none.
        """
        lines = self._lines(version)
        if any(t.variant is not None for t in lines):
            return next((t for t in lines if t.variant == variant), None)
        return lines[0] if lines else None

    def line_variants(self, version: str) -> tuple[str, ...]:
        """The flavours the tested line of ``version`` was qualified with."""
        return tuple(sorted({t.variant for t in self._lines(version) if t.variant}))


class Interface(BaseModel):
    model_config = _Strict

    protocol: Protocol
    modes: tuple[Mode, ...] = Field(min_length=1)
    mode_preferred: Mode
    credentials: Credentials
    # The adapter that implements it in this version; None when none does yet.
    adapter: str | None = None

    @model_validator(mode="after")
    def _preferred_is_offered(self) -> Interface:
        if self.mode_preferred not in self.modes:
            raise ValueError("mode_preferred must be one of modes")
        return self


class Signature(BaseModel):
    """How detection recognises the product (spec V1 §6.2); never one HTML string.

    ``proves`` says what a match shows: the product's ``structure`` on its
    interface, or only its ``version`` (an OPAC's asset suffix, I-43). A
    version proof alone recognises nothing.
    """

    model_config = _Strict

    probe_path: str
    detector: str
    applies_to: str = "all"
    proves: Literal["structure", "version"] = "structure"
    # A located probe: this locator reads the answer at ``probe_path`` and
    # names one path of the same installation, whose answer ``detector``
    # judges (AtoM's EAD export of a description its OAI-PMH lists, I-43).
    locate: str | None = None


class Visibility(BaseModel):
    model_config = _Strict

    strategy: VisibilityStrategy
    # What happens when visibility cannot be established: always block.
    unknown: Literal["block"] = "block"
    notes: str


class RegistryEntry(BaseModel):
    """One engine, protocol, application or file format (spec V1 §6.1)."""

    model_config = _Strict

    registry_version: Literal[1]
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    label: str
    category: Category
    signatures: tuple[Signature, ...] = ()
    interfaces: tuple[Interface, ...] = Field(min_length=1)
    visibility: Visibility
    mapping_profile: str | None = None
    # A mapping profile per MARC flavour of the source, for a profile whose
    # sources come in several (Koha, I-46); ``mapping_profile`` is the default.
    variant_mapping_profiles: dict[Variant, str] = Field(default_factory=dict)
    source_configuration: str
    authentication: str
    formats: tuple[str, ...] = Field(min_length=1)
    limits: str
    sync_and_deletions: str
    qualification: Qualification
    # Capabilities every source of this kind offers; the live check
    # measures them on the configured source (decision I-2, CON-06).
    capabilities: tuple[CapabilityName, ...] = ()
    # A generic entry this one falls back to when it is not eligible for A
    # (decision I-2): e.g. Koha → oai-pmh.
    fallback: str | None = None
    # The detectors that must all match, at one origin, for a confirmed
    # detection (spec V1 §6.1, decision I-43); one missing: probable.
    evidence_required: tuple[str, ...] = ()
    # The path of the product's own interface under its installation (CON-04):
    # an address typed with it is probed at the installation (Koha's
    # ``/cgi-bin/koha/oai.pl``).
    interface_path: str | None = Field(default=None, pattern=r"^/[A-Za-z0-9_./;-]+$")
    # Versions that leak what the source hides: level D, no fallback (I-42).
    unsafe_ranges: tuple[UnsafeRange, ...] = ()

    @model_validator(mode="after")
    def _evidence_and_ranges(self) -> RegistryEntry:
        detectors = {s.detector for s in self.signatures}
        missing = [d for d in self.evidence_required if d not in detectors]
        if missing:
            raise ValueError(f"evidence_required names no signature: {missing}")
        if any(s.proves == "version" for s in self.signatures) and not self.evidence_required:
            raise ValueError("a version signature needs evidence_required (I-43)")
        if any(s.locate and s.proves != "version" for s in self.signatures):
            raise ValueError("a located probe proves a version only (I-43)")
        for unsafe in self.unsafe_ranges:
            for supported in self.qualification.supported_ranges:
                if unsafe.overlaps(supported):
                    raise ValueError(
                        f"unsafe range {unsafe.minimum} .. {unsafe.maximum_exclusive} overlaps "
                        f"supported range {supported.minimum} .. {supported.maximum_exclusive}"
                    )
            for tested in self.qualification.tested_versions:
                if unsafe.contains(tested.exact):
                    raise ValueError(f"tested version {tested.exact} is in an unsafe range")
        return self

    def unsafe_range(self, version: str) -> UnsafeRange | None:
        """The unsafe range ``version`` is in, if any."""
        return next((r for r in self.unsafe_ranges if r.contains(version)), None)


@lru_cache(maxsize=1)
def load_registry() -> dict[str, RegistryEntry]:
    """Every shipped profile, validated; ids are unique and fallbacks exist."""
    entries: dict[str, RegistryEntry] = {}
    folder = resources.files(__package__).joinpath("profiles")
    for item in sorted(folder.iterdir(), key=lambda p: p.name):
        if not item.name.endswith(".yaml"):
            continue
        data = yaml.safe_load(item.read_text(encoding="utf-8"))
        entry = RegistryEntry.model_validate(data)
        if entry.id != item.name[: -len(".yaml")]:
            raise ValueError(f"{item.name}: id {entry.id!r} does not match the file name")
        entries[entry.id] = entry
    for entry in entries.values():
        if entry.fallback is not None and entry.fallback not in entries:
            raise ValueError(f"{entry.id}: unknown fallback {entry.fallback!r}")
    return entries


@cache
def load_mapping_profile(profile_id: str) -> dict[str, FieldMapping]:
    """The mapping a registry ``mapping_profile`` proposes (MAP-01, lot L4).

    ``mappings/<id>.yaml``, validated rule by rule; a profile proposes and
    publishes nothing by itself (MAP-02). ``KeyError`` for an unknown id.
    """
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", profile_id):
        raise KeyError(profile_id)
    item = resources.files(__package__).joinpath("mappings").joinpath(f"{profile_id}.yaml")
    if not item.is_file():
        raise KeyError(profile_id)
    data = yaml.safe_load(item.read_text(encoding="utf-8"))
    if data.get("mapping_profile_version") != 1 or data.get("id") != profile_id:
        raise ValueError(f"{profile_id}: not a version 1 mapping profile of that id")
    return {name: FieldMapping.model_validate(rule) for name, rule in data["mapping"].items()}
