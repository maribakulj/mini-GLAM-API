"""Dates, numbers and sizes as each language writes them (spec V1 §14, lot L6-e).

The console shows the same instant and the same count to an English and
a French reader, each in their own conventions:

* dates: ``15 Dec 2026, 14:05 UTC`` and ``15 déc. 2026, 14:05 UTC``,
  always in UTC, to the minute (the server's own clock, never guessed in
  the reader's time zone);
* numbers: ``12,345.5`` and ``12 345,5`` (a narrow no-break space groups
  the thousands in French, so a number never breaks across two lines);
* sizes: ``1.5 MiB`` and ``1,5 Mio``.

A value that is not a date is shown as it came, never dropped.
"""

from __future__ import annotations

from datetime import datetime, timezone

_MONTHS: dict[str, tuple[str, ...]] = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "fr": (
        "janv.",
        "févr.",
        "mars",
        "avr.",
        "mai",
        "juin",
        "juil.",
        "août",
        "sept.",
        "oct.",
        "nov.",
        "déc.",
    ),
}
# Thousands and decimal separators.
_SEPARATORS: dict[str, tuple[str, str]] = {"en": (",", "."), "fr": ("\u202f", ",")}
_MEBIBYTE: dict[str, str] = {"en": "MiB", "fr": "Mio"}


def _lang(lang: str) -> str:
    return lang if lang in _MONTHS else "en"


def format_date(moment: str | datetime | None, lang: str, *, unknown: str = "") -> str:
    """``moment`` in UTC, to the minute, written the way ``lang`` writes dates."""
    if moment is None or moment == "":
        return unknown
    if isinstance(moment, datetime):
        parsed = moment
    else:
        try:
            parsed = datetime.fromisoformat(moment.replace("Z", "+00:00"))
        except ValueError:
            return moment
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc)
    month = _MONTHS[_lang(lang)][parsed.month - 1]
    return f"{parsed.day} {month} {parsed.year}, {parsed.hour:02d}:{parsed.minute:02d} UTC"


def format_number(value: int | float | None, lang: str, *, digits: int = 0) -> str:
    """``value`` with ``lang``'s grouping and decimal separators."""
    if value is None:
        return ""
    group, decimal = _SEPARATORS[_lang(lang)]
    text = f"{value:,.{digits}f}" if isinstance(value, float) or digits else f"{value:,}"
    return text.replace(",", "\x00").replace(".", decimal).replace("\x00", group)


def format_size(size_bytes: int | None, lang: str) -> str:
    """A size in mebibytes, to one decimal."""
    if size_bytes is None:
        return ""
    return f"{format_number(size_bytes / 1048576, lang, digits=1)} {_MEBIBYTE[_lang(lang)]}"
