"""Where the simple assistant stands (spec V1 §5.1: steps resumable after closing).

One state for the installation (the assistant sets up the single live
configuration), kept in the state database (``assistant_state``). It
holds what the configuration does not: the deployment chosen at screen
0, what screen 1 found, the collections screen 2 listed, the access
chosen at screen 4 and the verification of screen 5 with the fingerprint
it is bound to (INS-11). Never a secret: the simple assistant takes no
credentials (CON-05: anonymous reading), and an address is kept as the
detection normalised it (no user, password, query or fragment).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from app.dependencies import container

DEPLOYMENTS: tuple[str, ...] = ("local", "service")


@dataclass
class Found:
    """What screen 1 found at an address: the route it takes, and why."""

    address: str
    route: str  # omeka, koha, oai, expert or sheet
    product: str | None = None
    detection_class: str = "unknown"
    version: str | None = None
    reason: str | None = None  # why the support sheet: unknown, auth_required...
    # Koha: the MARC flavour its first records show, proposed for the
    # operator to confirm (I-46); ``None`` when they do not say.
    flavour: str | None = None
    # The host is expected on the local network (decision I-60): said, not
    # asked, for a name that is internal by itself.
    local_network: bool = False
    # ``internal`` once the operator confirmed that a qualified name leads
    # to the institution's network (I-60): the source is declared so.
    address_scope: str = "auto"


@dataclass
class Listed:
    """One collection as screen 2 lists it."""

    id: str
    label: str
    # The value of the record's ``@sets`` that puts it in this collection;
    # ``None``: every record of the source (a file, a source without sets).
    spec: str | None
    # Measured only (I-37): ``None`` is shown as unknown, never deduced.
    count: int | None
    examples: list[str] = field(default_factory=list)


@dataclass
class StagedFile:
    """A file given at screen 1, kept until its copy job ends (SEC-04)."""

    path: str
    format: str
    name: str
    records: int
    examples: list[str] = field(default_factory=list)


@dataclass
class AssistantState:
    deployment: str | None = None
    found: Found | None = None
    source_id: int | None = None
    collections: list[Listed] = field(default_factory=list)
    accepted_empty: list[str] = field(default_factory=list)
    file: StagedFile | None = None
    access: str | None = None
    # Screen 5: {"fingerprint", "at", "passed", "checks", "warnings"}.
    verification: dict[str, Any] | None = None
    # The fingerprint whose warnings the operator accepted (§5.2 screen 5).
    warnings_accepted: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AssistantState:
        found = data.get("found")
        staged = data.get("file")
        return cls(
            deployment=data.get("deployment") if data.get("deployment") in DEPLOYMENTS else None,
            found=Found(**found) if isinstance(found, dict) else None,
            source_id=data.get("source_id") if isinstance(data.get("source_id"), int) else None,
            collections=[Listed(**c) for c in data.get("collections") or [] if isinstance(c, dict)],
            accepted_empty=[str(c) for c in data.get("accepted_empty") or []],
            file=StagedFile(**staged) if isinstance(staged, dict) else None,
            access=data.get("access"),
            verification=data.get("verification"),
            warnings_accepted=data.get("warnings_accepted"),
        )


def load() -> AssistantState:
    data = container.store.load_assistant_state()
    if data is None:
        return AssistantState()
    try:
        return AssistantState.from_dict(data)
    except TypeError:
        # A state written by another version: start again, nothing is lost
        # (the configuration and the copy carry the work done).
        return AssistantState()


def save(state: AssistantState) -> None:
    container.store.save_assistant_state(state.as_dict())


def forget_source(state: AssistantState) -> None:
    """Everything that depended on the source (a new source starts at screen 2)."""
    state.source_id = None
    state.collections = []
    state.accepted_empty = []
    state.file = None
    state.access = None
    state.verification = None
    state.warnings_accepted = None
