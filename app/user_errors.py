"""Errors in words: the catalogue keys of the error codes (Sprint 16, decision I-35).

The API, the OAI-PMH provider and the command line keep their English
message and a stable machine code (``invalid_parameter``,
``backend_unavailable``, ...). The texts for humans live in the i18n
catalogue, under ``errors.<code>`` (:mod:`app.admin_ui.messages.errors`):

* this module is the table (code, subject) -> catalogue key: a subject
  is the ``details`` key that tells two cases of one code apart;
* the console shows that text in the operator's language
  (:func:`ui_error`), the English message only in expert mode, beside it;
* ``silene`` commands print the English text (:func:`format_for_terminal`).

A code without an entry is said with a generic text and the code, never
with the English message alone, and logged: the static test of L6-e makes
that an anomaly.
"""

from __future__ import annotations

import string
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.errors import AppError
from app.logging import get_logger

logger = get_logger("silene.user_errors")

Translate = Callable[[str], str]

# (code, subject) -> catalogue key, the most specific first. A subject is
# matched against the keys of ``details``, in their order.
ERROR_SUBJECTS: dict[tuple[str, str], str] = {
    ("invalid_parameter", "key_id"): "errors.invalid_parameter.key_id",
    ("invalid_parameter", "field"): "errors.invalid_parameter.field",
    ("invalid_parameter", "parameter"): "errors.invalid_parameter.parameter",
    ("not_found", "key_id"): "errors.not_found.key_id",
    ("conflict", "key_id"): "errors.conflict.key_id",
    # The destination guard refused the source's address (decision I-58).
    ("backend_unavailable", "address_class"): "errors.backend_unavailable.address_class",
}

# (code, value of ``details["why"]``) -> catalogue key: the declared
# perimeter of a source (decision I-60) told apart by why it refused,
# before any subject.
ERROR_REASONS: dict[tuple[str, str], str] = {
    ("backend_unavailable", "internal_not_confirmed"): (
        "errors.backend_unavailable.internal_not_confirmed"
    ),
    (
        "backend_unavailable",
        "public_not_expected",
    ): "errors.backend_unavailable.public_not_expected",
    ("invalid_parameter", "internal_not_confirmed"): (
        "errors.invalid_parameter.internal_not_confirmed"
    ),
    ("invalid_parameter", "public_not_expected"): "errors.invalid_parameter.public_not_expected",
    ("invalid_parameter", "special_address"): "errors.invalid_parameter.special_address",
}

# Codes a job ends with that are not raised as an AppError: the job
# executor's own (``app.jobs.executor``), shown on the imports and
# dashboard pages beside the codes of the errors a job raised.
JOB_CODES: frozenset[str] = frozenset(
    {"job_failed", "interrupted", "upload_interrupted", "cancelled"}
)

UNKNOWN_KEY = "errors.unknown"


def _catalogue() -> Mapping[str, str]:
    from app.i18n import EN

    return EN


def catalogue_key(code: str, details: Mapping[str, object] | None = None) -> str | None:
    """The catalogue key of ``code`` (and its subject), ``None`` when it has none."""
    known = _catalogue()
    why = (details or {}).get("why")
    if isinstance(why, str):
        key = ERROR_REASONS.get((code, why))
        if key is not None and key in known:
            return key
    for subject in details or {}:
        key = ERROR_SUBJECTS.get((code, subject))
        if key is not None and key in known:
            return key
    key = f"errors.{code}"
    return key if key in known else None


class _Fields(dict[str, str]):
    """The fields of a catalogue text; one it does not get stays empty."""

    def __missing__(self, key: str) -> str:
        return ""


def _fill(template: str, code: str, details: Mapping[str, object]) -> str:
    fields = _Fields(
        {k: str(v) for k, v in details.items() if isinstance(v, str | int | float)} | {"code": code}
    )
    return string.Formatter().vformat(template, (), fields)


def error_text(code: str, t: Translate, details: Mapping[str, object] | None = None) -> str:
    """The text of ``code`` in the language of ``t``; generic, with the code, when unknown.

    Values of ``details`` are interpolated as they are: the console's
    templates escape what they show.
    """
    key = catalogue_key(code, details)
    if key is None:
        logger.warning("error_code_not_in_catalogue", code=code)
        key = UNKNOWN_KEY
    return _fill(t(key), code, details or {})


@dataclass(frozen=True)
class UiError:
    """An error as the console shows it: translated text, code, English detail in expert mode."""

    text: str
    code: str | None = None
    detail: str | None = None

    def __str__(self) -> str:
        return self.text


def ui_error(exc: AppError, t: Translate, *, expert: bool = False) -> UiError:
    """``exc`` for the console: the catalogue's text; its English message only in expert mode."""
    detail = exc.message if expert and exc.message else None
    return UiError(error_text(exc.code, t, exc.details), exc.code, detail)


def translate_app_error(exc: AppError) -> dict[str, Any]:
    """Return a ``{code, message, key, user_message, details}`` dict, in English.

    Keeps the original machine-readable code and message so logs and
    integrators still see the same payload.
    """
    from app.i18n import translator

    details = dict(exc.details or {})
    return {
        "code": exc.code,
        "message": exc.message,
        "key": catalogue_key(exc.code, details) or UNKNOWN_KEY,
        "user_message": error_text(exc.code, translator("en"), details),
        "details": details,
    }


def translate_validation_error(exc: ValidationError) -> str:
    """Format a Pydantic ``ValidationError`` for a terminal reader.

    Collapses every sub-error into a single indented bullet list so
    operators can eyeball the field name and the reason without
    scrolling through a Python traceback.
    """
    lines = ["Configuration has the following problems:"]
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ())) or "(root)"
        msg = str(err.get("msg", "invalid value"))
        lines.append(f"  - {loc}: {msg}")
    lines.append(
        "Fix these in the admin console (or re-run the setup wizard at "
        "/admin/ui/setup), or in the file you import with `silene config import`, "
        "and try again."
    )
    return "\n".join(lines)


def format_for_terminal(exc: Exception) -> str:
    """Best-effort rendering of *any* error for ``silene`` commands."""
    if isinstance(exc, AppError):
        payload = translate_app_error(exc)
        return f"{payload['user_message']}\n{payload['message']}\n(code: {payload['code']})"
    if isinstance(exc, ValidationError):
        return translate_validation_error(exc)
    # Fallback: keep the original representation but trim common noise.
    return f"Error: {exc}"


def safe_error_text(exc: BaseException) -> str:
    """A description of ``exc`` that never repeats the submitted values.

    ``str(ValidationError)`` embeds every rejected input, a backend
    password included (review, finding 11): only field paths and
    messages are kept. Other exceptions are reduced to their type.
    """
    if isinstance(exc, ValidationError):
        problems = [
            f"{'.'.join(str(p) for p in err.get('loc', ())) or '(root)'}: "
            f"{err.get('msg', 'invalid value')}"
            for err in exc.errors(include_url=False, include_input=False, include_context=False)
        ]
        return "; ".join(problems) or "invalid configuration"
    if isinstance(exc, AppError):
        return exc.message
    return type(exc).__name__
