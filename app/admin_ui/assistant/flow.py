"""Where the operator stands in the seven screens, and screen 0 (spec V1 §5.1, §5.2).

The steps are resumable after closing (§5.1): the welcome screen offers
to go on at the first screen whose work is not done, measured from the
live configuration, the copy and the assistant's state, never from a
step number kept aside.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.admin_ui.assistant import copy as copying, records, system, verification
from app.admin_ui.assistant.source import resumable
from app.admin_ui.assistant.state import DEPLOYMENTS, AssistantState
from app.dependencies import container
from app.errors import AppError

SCREENS: tuple[str, ...] = (
    "welcome",
    "connect",
    "collections",
    "records",
    "publication",
    "verification",
    "service",
)
PREFIX = "/admin/ui/setup"


def source_path(source_id: int, screen: str) -> str:
    return f"{PREFIX}/sources/{source_id}/{screen}"


def next_screen(src: Any, state: AssistantState) -> str:
    """The first screen whose work is not done, for the assistant's source."""
    live = container.config_manager.config
    if not live.publication.published_collections() or not state.collections:
        return "collections"
    if not records.shown_fields(live):
        return "records"
    if not copying.store_matches(src):
        return "copy"
    if state.access is None:
        return "publication"
    if not verification.readiness(src, state).ok:
        return "verification"
    return "service"


@dataclass(frozen=True)
class Welcome:
    system: system.SystemReport
    deployment: str | None
    resume: Any | None
    resume_path: str | None
    status: str


def welcome(port: int | None, state: AssistantState) -> Welcome:
    """What screen 0 shows: the system check, the deployment, where to go on."""
    live = container.config_manager.config
    src = resumable(live)
    path = None
    if src is not None:
        try:
            path = source_path(src.id, next_screen(src, state))
        except AppError:
            path = source_path(src.id, "collections")
    return Welcome(
        system=system.check(port),
        deployment=state.deployment,
        resume=src,
        resume_path=path,
        status=live.publication.status,
    )


def choose_deployment(state: AssistantState, value: str, port: int | None) -> None:
    """Keep the deployment chosen at screen 0, once the system check passes."""
    if value not in DEPLOYMENTS:
        raise AppError(
            "invalid_parameter",
            "Choose where Silene runs",
            {"field": "deployment"},
            status_code=400,
        )
    report = system.check(port)
    if not report.ready:
        raise AppError(
            "system_not_ready",
            "This computer is not ready for Silene: see the checks",
            {"checks": [c.key for c in report.checks if c.blocking and not c.ok]},
            status_code=409,
        )
    state.deployment = value
