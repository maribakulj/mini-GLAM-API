"""Publication policy: what Silene may publish, to whom, and how.

Spec V1 §8 (SEC-01..SEC-05) and lot L1 of ``docs/plan-v1.md``. The
publication block is separate from the mapping: the mapping says how a
backend document becomes a :class:`~app.schemas.record.Record`, the
publication policy says which records leave Silene (``scope``), which of
their fields and for which use (``fields``), and who may ask
(``status``, capabilities).

Decisions applied (plan-v1, recommendations D-3 and D-4):

* a *collection* is the configured index or alias (``backend.index``),
  optionally narrowed by a field predicate declared here;
* in direct mode the scope predicate compiled into every backend request
  is the technical proof of visibility. A restricted backend account is
  recommended but cannot be checked automatically: the operator records
  it as ``verified_public_surface`` with its evidence.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_Strict = ConfigDict(extra="forbid")

PublicationStatus = Literal["unpublished", "private", "partners", "public", "suspended"]
# Statuses under which the public surfaces answer at all.
SERVING_STATUSES: frozenset[str] = frozenset({"private", "partners", "public"})

Capability = Literal["search", "csv", "oai", "preview"]
CAPABILITIES: frozenset[str] = frozenset({"search", "csv", "oai", "preview"})

VisibilityStrategy = Literal["undeclared", "field_predicate", "verified_public_surface"]

_BACKEND_FIELD_RE = re.compile(r"^[A-Za-z0-9@][A-Za-z0-9_.@-]{0,127}$")
_COLLECTION_ID = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$"

# Public query parameter -> the Record field whose usage governs it.
FILTER_PARAM_FIELDS: dict[str, str] = {
    "type": "type",
    "language": "languages",
    "subject": "subjects",
    "institution": "holding_institution",
}
FLAG_PARAM_FIELDS: dict[str, str] = {
    "has_digital": "availability.digital",
    "has_iiif": "availability.iiif",
}
DATE_FIELD = "date"
STRUCTURAL_FIELDS: frozenset[str] = frozenset({"id", "type"})


# The uses a field may be approved for (spec V1 §8.2), in display order.
# Every use but ``display`` requires ``display`` (plan V1, L1).
FIELD_USES: tuple[str, ...] = ("display", "search", "filter", "facet", "sort", "suggest")


class FieldUsage(BaseModel):
    """Uses one public field is approved for (spec V1 §8.2).

    Everything is off unless approved: a field the source gains later is
    never published by accident (TST-21).
    """

    model_config = _Strict

    display: bool = False
    search: bool = False
    filter: bool = False
    facet: bool = False
    sort: bool = False
    suggest: bool = False


class ScopePredicate(BaseModel):
    """``field`` holds one of ``values`` (an Elasticsearch ``terms`` filter)."""

    model_config = _Strict

    field: str
    values: list[str | bool] = Field(min_length=1, max_length=50)

    @field_validator("field")
    @classmethod
    def _check_field(cls, value: str) -> str:
        if not _BACKEND_FIELD_RE.match(value):
            raise ValueError(f"invalid backend field name: {value!r}")
        return value


class CollectionScope(BaseModel):
    """A collection: the whole index/alias, or a predicate on it (D-3).

    ``published`` says whether the public surfaces show it (decision
    I-37). In mirror mode the store keeps every collection of the source
    (a whole copy); the published ones are the publication scope, so
    changing which ones are published changes what is served without a
    new copy. A collection that is not published is never served.
    """

    model_config = _Strict

    id: str = Field(default="main", pattern=_COLLECTION_ID)
    label: str = Field(default="Main collection", min_length=1, max_length=200)
    predicate: ScopePredicate | None = None
    published: bool = True


class VisibilityConfig(BaseModel):
    """How Silene knows a record is public (SEC-01, SEC-04).

    ``undeclared`` (default) publishes nothing. ``field_predicate``
    compiles ``field in values`` into every backend request; a record
    without the field is not matched (``unknown: deny``).
    ``verified_public_surface`` declares the index/alias itself public
    only (restricted account or alias); ``evidence`` says how this was
    checked.
    """

    model_config = _Strict

    strategy: VisibilityStrategy = "undeclared"
    field: str | None = None
    values: list[str | bool] = Field(default_factory=list, max_length=50)
    evidence: str | None = Field(default=None, max_length=1000)
    unknown: Literal["deny"] = "deny"

    @model_validator(mode="after")
    def _check(self) -> VisibilityConfig:
        if self.strategy == "field_predicate" and (
            not self.field or not _BACKEND_FIELD_RE.match(self.field) or not self.values
        ):
            raise ValueError(
                "visibility.strategy 'field_predicate' needs a backend field and at least one value"
            )
        if self.strategy == "verified_public_surface" and len((self.evidence or "").strip()) < 10:
            raise ValueError(
                "visibility.strategy 'verified_public_surface' needs evidence: say how "
                "the index or alias was checked to hold public records only"
            )
        return self

    def predicate(self) -> ScopePredicate | None:
        if self.strategy == "field_predicate" and self.field:
            return ScopePredicate(field=self.field, values=list(self.values))
        return None


class ScopeConfig(BaseModel):
    model_config = _Strict

    collections: list[CollectionScope] = Field(
        default_factory=lambda: [CollectionScope()], min_length=1, max_length=100
    )
    visibility: VisibilityConfig = Field(default_factory=VisibilityConfig)

    @model_validator(mode="after")
    def _unique_ids(self) -> ScopeConfig:
        ids = [c.id for c in self.collections]
        if len(ids) != len(set(ids)):
            raise ValueError("publication.scope.collections: collection ids must be unique")
        return self


def default_field_usage() -> dict[str, FieldUsage]:
    """Approved uses for the default mapping (id, type, title, description, creators)."""
    return {
        "id": FieldUsage(display=True),
        "type": FieldUsage(display=True, filter=True, facet=True),
        "title": FieldUsage(display=True, search=True, sort=True, suggest=True),
        "description": FieldUsage(display=True, search=True),
        "creators": FieldUsage(display=True, search=True),
    }


class LevelOverride(BaseModel):
    """Expert acknowledgement that publishes a level C source (decision I-2).

    It covers a functional risk (experimental connector, untested version,
    a missing capability), never visibility: a source without a visibility
    proof is level D, which no acknowledgement publishes. It lives in the
    publication block, so it moves the revision and is shown in the
    dashboard's security zone.
    """

    model_config = _Strict

    level: Literal["C"] = "C"
    reason: str = Field(min_length=10, max_length=1000)
    acknowledged_at: datetime
    # Set by the server when the acknowledgement is accepted: a digest of
    # the source (type, URL, index, version) and of the level C reasons it
    # covers. Another source or other reasons need a new acknowledgement
    # (submit it without ``source``).
    source: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")


def _default_anonymous() -> list[Capability]:
    return ["search"]


class PublicationConfig(BaseModel):
    """The publication policy (spec V1 §8.2)."""

    model_config = _Strict

    # A fresh install publishes nothing (INS-05).
    status: PublicationStatus = "unpublished"
    # Status to restore when an emergency suspension is lifted.
    resume_status: PublicationStatus | None = None
    # Why the publication is suspended, when Silene suspended it (a
    # source that fell to level D); cleared on resume.
    suspension_reason: str | None = Field(default=None, max_length=1000)
    # Bumped by every change of this block: ETags and OAI tokens carry it.
    revision: int = Field(default=1, ge=1)
    scope: ScopeConfig = Field(default_factory=ScopeConfig)
    fields: dict[str, FieldUsage] = Field(default_factory=default_field_usage)
    # What an anonymous caller may do while ``status`` is ``public``.
    anonymous_capabilities: list[Capability] = Field(default_factory=_default_anonymous)
    # Expert acknowledgement of a level C source; ``None`` refuses C.
    level_override: LevelOverride | None = None

    @model_validator(mode="after")
    def _check(self) -> PublicationConfig:
        if self.status in SERVING_STATUSES and not self.published_collections():
            raise ValueError(
                f"publication.status {self.status!r} needs at least one published collection "
                "(publication.scope.collections[].published)"
            )
        if self.status in SERVING_STATUSES and self.scope.visibility.strategy == "undeclared":
            raise ValueError(
                f"publication.status {self.status!r} needs a declared visibility: set "
                "publication.scope.visibility (field_predicate or "
                "verified_public_surface). Refusal by default (SEC-01)."
            )
        if self.resume_status in {"suspended"}:
            raise ValueError("publication.resume_status cannot be 'suspended'")
        if self.status == "suspended" and self.resume_status is None:
            raise ValueError(
                "publication.status 'suspended' needs publication.resume_status: the "
                "status to restore when the suspension is lifted"
            )
        suggest = [name for name, usage in self.fields.items() if usage.suggest]
        if len(suggest) > 1:
            raise ValueError(f"publication.fields: only one field may have suggest: {suggest}")
        return self

    # -- Derived views ----------------------------------------------------
    def published_collections(self) -> list[CollectionScope]:
        """The collections the public surfaces show (decision I-37)."""
        return [c for c in self.scope.collections if c.published]

    def uses(self, usage: str) -> list[str]:
        """Public fields approved for ``usage``, in declaration order."""
        return [name for name, u in self.fields.items() if getattr(u, usage)]

    def displays(self, public_field: str) -> bool:
        """Whether a mapped field (possibly dotted) may appear in a record."""
        if public_field in STRUCTURAL_FIELDS:
            return True
        usage = self.fields.get(public_field)
        if usage is None and "." in public_field:
            usage = self.fields.get(public_field.split(".", 1)[0])
        return bool(usage and usage.display)

    def allowed_filters(self) -> list[str]:
        out = [p for p, f in FILTER_PARAM_FIELDS.items() if self._has(f, "filter")]
        out += [p for p, f in FLAG_PARAM_FIELDS.items() if self._has(f, "filter")]
        return out

    def allowed_facets(self) -> list[str]:
        return [p for p, f in FILTER_PARAM_FIELDS.items() if self._has(f, "facet")]

    def allowed_sorts(self) -> list[str]:
        out = ["relevance"]
        for name in self.uses("sort"):
            out += [f"{name}_asc", f"{name}_desc"]
        return out

    def approved_params(self) -> list[str]:
        """Query names that need a backend field: filters, facets, non-date sorts."""
        names = self.allowed_filters() + self.allowed_facets()
        names += [n for n in self.uses("sort") if n != DATE_FIELD]
        return list(dict.fromkeys(names))

    def allows_date_filter(self) -> bool:
        return self._has(DATE_FIELD, "filter")

    def collection(self, collection_id: str) -> CollectionScope | None:
        """A published collection by id (one that is not published is unknown)."""
        return next((c for c in self.published_collections() if c.id == collection_id), None)

    def _has(self, public_field: str, usage: str) -> bool:
        """Whether ``public_field`` (or, if dotted and absent, its head) has ``usage``."""
        u = self.fields.get(public_field)
        if u is None and "." in public_field:
            u = self.fields.get(public_field.split(".", 1)[0])
        return bool(u and getattr(u, usage))
