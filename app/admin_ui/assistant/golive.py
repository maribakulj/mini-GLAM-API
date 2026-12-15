"""Screen 6: the go-live (spec V1 §5.2; INS-11, §4.2).

Publishing applies the candidate verified at screen 5, through
``apply_config`` (one new revision, atomic), and only if the verification
was made for the candidate as it stands now (INS-11: ``409
verification_required`` otherwise, with the reason). Publishing a
configuration identical to the live one does nothing: no revision, no
change (idempotent). After the activation, a record is looked up and a
word searched through the live publication, as the public API answers:
the health of what was just published, on its announced scope.

A local trial is said to work on this computer only (§5.3); a service
points to the network check (lot L7-b) for the external test.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.admin_ui.assistant import copy as copying, verification
from app.admin_ui.assistant.publication import candidate
from app.admin_ui.assistant.source import refuse_suspended
from app.admin_ui.assistant.state import AssistantState
from app.config.models import AppConfig
from app.config.revisions import RevisionNote
from app.dependencies import container
from app.errors import AppError


@dataclass(frozen=True)
class Outcome:
    status: str
    changed: bool
    record_id: str | None
    health: verification.Probe


def _same(live: AppConfig, target: AppConfig) -> bool:
    a = live.model_dump(mode="json")
    b = target.model_dump(mode="json")
    a["publication"].pop("revision", None)
    b["publication"].pop("revision", None)
    return a == b


def health(src: Any) -> verification.Probe:
    """A lookup and a search through the live publication, as the public API reads."""
    record_id = copying.first_public_id(src)
    try:
        return verification.probe(container.config_manager.config, container.adapter, record_id)
    except AppError:
        return verification.Probe(record_id=record_id)


def go_live(src: Any, state: AssistantState, *, key_id: str | None = None) -> Outcome:
    """Apply the verified candidate; the outcome and the health after it."""
    from app.publication.service import apply_config

    # One reading of the live configuration: the one whose fingerprint is
    # checked is the one the candidate is built from, and the base of the
    # compare-and-swap (a change landing meanwhile is a 409 conflict).
    live = container.config_manager.config
    ready = verification.readiness(src, state, live)
    if not ready.ok:
        raise AppError(
            "verification_required",
            "Verify the configuration as it stands now before publishing",
            {"reason": ready.reason},
            status_code=409,
        )
    assert state.access is not None  # readiness checked it
    target = candidate(live, state.access)
    changed = not _same(live, target)
    if changed:
        refuse_suspended(live)
        apply_config(
            target,
            base=live,
            note=RevisionNote(reason=f"assistant: go-live ({state.access})", key_id=key_id),
        )
    return Outcome(
        status=container.config_manager.config.publication.status,
        changed=changed,
        record_id=copying.first_public_id(src),
        health=health(src),
    )
