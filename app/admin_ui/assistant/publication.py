"""Screen 4: who may use the API, and the candidate configuration (spec V1 §5.2; INS-05).

The access chosen here (private, partners or public; private is
recommended, nothing is published by default) is kept in the assistant's
state, not applied: the configuration to publish, the *candidate*, is the
live one with that access, and screen 5 tests it whole before screen 6
applies it. Passing needs a declared visibility (§5.3: "we cannot tell
internal records from public ones; publication is blocked") and a copy
that matches the configuration.
"""

from __future__ import annotations

from pydantic import ValidationError

from app.config.models import AppConfig
from app.errors import AppError

ACCESS_CHOICES: tuple[str, ...] = ("private", "partners", "public")


def visibility_known(live: AppConfig) -> bool:
    return live.publication.scope.visibility.strategy != "undeclared"


def check_access(access: str) -> str:
    if access not in ACCESS_CHOICES:
        raise AppError(
            "invalid_parameter",
            "Choose who may use the API",
            {"field": "access"},
            status_code=400,
        )
    return access


def refuse_unknown_visibility(live: AppConfig) -> None:
    if not visibility_known(live):
        raise AppError(
            "visibility_undeclared",
            "Silene cannot tell internal records from public ones: publication is blocked",
            status_code=409,
        )


def refuse_copy_pending(ready: bool) -> None:
    """``409 sync_pending`` until the copy matches the configuration."""
    if not ready:
        raise AppError(
            "sync_pending",
            "The copy of the source with the information chosen is not finished",
            status_code=409,
        )


def candidate(live: AppConfig, access: str) -> AppConfig:
    """``live`` with the publication status ``access``: what screen 6 would apply."""
    check_access(access)
    payload = live.model_dump(mode="python")
    payload["publication"].update(
        {"status": access, "resume_status": None, "suspension_reason": None}
    )
    try:
        return AppConfig.model_validate(payload)
    except ValidationError as exc:
        problems = [str(e["msg"]) for e in exc.errors(include_url=False, include_input=False)]
        raise AppError(
            "publication_invalid",
            "This publication would not be valid",
            {"issues": problems},
            status_code=409,
        ) from None
