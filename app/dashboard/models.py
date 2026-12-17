"""What the dashboard shows: indicators in seven zones (spec V1 §13.1, lot L6-d).

An indicator is ``ok``, ``conseil`` (advice), ``incident`` or ``inconnu``
(unknown), with the date of the measurement it rests on, a message code
(``dashboard.msg.<code>`` in the console's catalogue, the same code for
API readers) and, when there is one, an action. The rules that keep the
dashboard honest are checked when an indicator is built, not trusted to
each zone:

* ``ok``, ``conseil`` and ``incident`` need a dated measurement: a check
  that did not run is ``inconnu``, never green (no constant "running");
* the message belongs to the indicator (``<indicator id>.<state>``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

Level = Literal["ok", "conseil", "incident", "inconnu"]
LEVELS: tuple[Level, ...] = ("ok", "conseil", "incident", "inconnu")
# The zone's level is its worst indicator's, in this order.
_SEVERITY: dict[str, int] = {"ok": 0, "inconnu": 1, "conseil": 2, "incident": 3}

ZONES: tuple[str, ...] = (
    "publication",
    "source",
    "collections",
    "sync",
    "usage",
    "security",
    "maintenance",
)

# Where each proposed action is done. A form action (``check_source``,
# ``confirm_internal``, ``acknowledge_level_c``) is drawn by the page itself.
ACTIONS: dict[str, str] = {
    "setup": "/admin/ui/setup",
    "check_source": "/admin/ui#zone-source",
    # The source's name leads to the internal network (decision I-60).
    "confirm_internal": "/admin/ui#zone-source",
    "credentials": "/admin/ui/setup",
    "config": "/admin/ui/config",
    "network": "/admin/ui/network",
    "imports": "/admin/ui/imports",
    "history": "/admin/ui/config/history",
    "keys": "/admin/ui/keys",
    "usage": "/admin/ui/usage",
    "resume": "/admin/ui#zone-publication",
    "acknowledge_level_c": "/admin/ui#level-c",
    "maintenance": "/admin/ui/maintenance",
    "release_check": "/admin/ui#zone-maintenance",
    "release_notes": "/admin/ui#zone-maintenance",
}


@dataclass(frozen=True)
class Indicator:
    """One measured fact, its level and when it was measured."""

    id: str
    level: Level
    message: str
    measured_at: str | None
    value: dict[str, Any] = field(default_factory=dict)
    action: str | None = None

    def __post_init__(self) -> None:
        if self.level not in LEVELS:
            raise ValueError(f"{self.id}: unknown level {self.level!r}")
        if self.level != "inconnu" and not self.measured_at:
            raise ValueError(f"{self.id}: {self.level} without a dated measurement")
        if not self.message.startswith(self.id + "."):
            raise ValueError(f"{self.id}: message {self.message!r} of another indicator")
        if self.action is not None and self.action not in ACTIONS:
            raise ValueError(f"{self.id}: unknown action {self.action!r}")

    @property
    def href(self) -> str | None:
        return ACTIONS[self.action] if self.action else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "level": self.level,
            "message": self.message,
            "measured_at": self.measured_at,
            "value": self.value,
            "action": self.action,
            "href": self.href,
        }


@dataclass(frozen=True)
class Zone:
    id: str
    indicators: tuple[Indicator, ...]

    @property
    def level(self) -> Level:
        if not self.indicators:
            return "inconnu"
        return max((i.level for i in self.indicators), key=lambda lv: _SEVERITY[lv])

    def get(self, indicator_id: str) -> Indicator | None:
        return next((i for i in self.indicators if i.id == indicator_id), None)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "level": self.level,
            "indicators": [i.as_dict() for i in self.indicators],
        }


@dataclass(frozen=True)
class Dashboard:
    generated_at: str
    zones: tuple[Zone, ...]
    # What the page needs beyond the indicators (forms, links); not
    # part of the API body.
    context: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if tuple(z.id for z in self.zones) != ZONES:
            raise ValueError("the dashboard has exactly the seven zones of §13.1, in order")

    def zone(self, zone_id: str) -> Zone:
        return next(z for z in self.zones if z.id == zone_id)

    def indicator(self, indicator_id: str) -> Indicator | None:
        for zone in self.zones:
            found = zone.get(indicator_id)
            if found is not None:
                return found
        return None

    def indicators(self) -> list[Indicator]:
        return [i for z in self.zones for i in z.indicators]

    def as_dict(self) -> dict[str, Any]:
        return {"generated_at": self.generated_at, "zones": [z.as_dict() for z in self.zones]}
