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
from functools import lru_cache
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
Protocol = Literal["es_rest", "solr_rest", "oai_pmh", "sru", "rest_json", "file", "sqlite_fts5"]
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
        v = parse_version(version)
        lo, hi = parse_version(self.minimum), parse_version(self.maximum_exclusive)
        width = max(len(v), len(lo), len(hi))

        def pad(t: tuple[int, ...]) -> tuple[int, ...]:
            return t + (0,) * (width - len(t))

        return pad(lo) <= pad(v) < pad(hi)


class TestedVersion(BaseModel):
    """One line qualified against the real software in CI."""

    model_config = _Strict

    line: str
    exact: str
    qualified_on: date
    ci: str = Field(min_length=3)
    dataset: str = Field(min_length=3)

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

    def tested_line(self, version: str) -> TestedVersion | None:
        for tested in self.tested_versions:
            if version == tested.line or version.startswith(tested.line + "."):
                return tested
        return None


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
    """How detection recognises the product (spec V1 §6.2); never one HTML string."""

    model_config = _Strict

    probe_path: str
    detector: str
    applies_to: str = "all"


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


@lru_cache(maxsize=None)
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
