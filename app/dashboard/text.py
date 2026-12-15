"""The dashboard in words, through the console's catalogue (lot L6-d).

``dashboard.msg.<message>`` is a sentence with ``{name}`` fields taken
from the indicator's value. A value that was not measured is said as
unknown, never left out; dates are shown in UTC, to the minute, as the
language writes them.
"""

from __future__ import annotations

import string
from collections.abc import Callable
from typing import Any

from app.dashboard.models import Indicator
from app.l10n import format_date, format_number

Translate = Callable[[str], str]


def show_date(moment: str | None, t: Translate) -> str:
    """``moment`` in UTC, as the language of ``t`` writes dates (lot L6-e)."""
    if not moment:
        return t("dashboard.unknown")
    return format_date(moment, getattr(t, "lang", "en"))


def _show(key: str, value: Any, t: Translate) -> str:
    if value is None:
        return t("dashboard.unknown")
    if key in {"status", "resume_status"} and isinstance(value, str):
        return t(f"dashboard.status.{value}")
    if isinstance(value, bool):
        return t("dashboard.yes") if value else t("dashboard.no")
    if isinstance(value, list):
        shown = [_show(key, v, t) for v in value if not isinstance(v, dict)]
        return "; ".join(shown) if shown else t("dashboard.none")
    if isinstance(value, str) and (key.endswith("_at") or key in {"last_success", "deadline"}):
        return show_date(value, t)
    if isinstance(value, int | float):
        lang = getattr(t, "lang", "en")
        return format_number(value, lang, digits=1 if isinstance(value, float) else 0)
    return str(value)


class _Values(dict[str, str]):
    """Fields of a message; a missing one reads "unknown"."""

    def __init__(self, values: dict[str, str], unknown: str) -> None:
        super().__init__(values)
        self.unknown = unknown

    def __missing__(self, key: str) -> str:
        return self.unknown


def say(indicator: Indicator, t: Translate) -> str:
    """The indicator's message, in the language of ``t``."""
    template = t(f"dashboard.msg.{indicator.message}")
    values = {k: _show(k, v, t) for k, v in indicator.value.items()}
    return string.Formatter().vformat(template, (), _Values(values, t("dashboard.unknown")))


def when(indicator: Indicator, t: Translate) -> str:
    """ "Measured on …", or that it was never measured."""
    if not indicator.measured_at:
        return t("dashboard.measured.never")
    return t("dashboard.measured.at").format(date=show_date(indicator.measured_at, t))
