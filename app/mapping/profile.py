"""What each field path of a sample holds (spec V1 §7.1 step 3).

A path is a dotted walk into nested objects (``properties.dcterms:title``);
a list holds the values of its path (a list of objects is walked with the
same prefix). For each path: the types seen, how many records hold a
value, an empty value, ``null`` or nothing at all, the cardinality, the
number of distinct values, up to three examples (80 characters at most)
and the value patterns most values follow (dates, URIs, ARK, ISBN, ISSN,
DOI, language codes).
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

MAX_PATHS = 500
MAX_DEPTH = 8
MAX_DISTINCT = 1000
EXAMPLES = 3
EXAMPLE_CHARS = 80
# A pattern describes a path when at least this share of its values follow it.
DOMINANT = 0.8

_EMPTY = object()  # an empty list or object, as a value of its path

_DATE_RES = (
    re.compile(r"^\d{4}$"),  # 1850
    re.compile(r"^\d{4}\s*\?$"),  # 1850?
    re.compile(r"^\[?\d{2}[\d.]{2}\??\]?$"),  # [18..], 18.., [1850]
    re.compile(r"^(ca\.?|c\.|circa|vers|env\.?|environ|about)\s*\[?\d{3,4}", re.IGNORECASE),
    re.compile(r"^\d{4}\s*[-/]\s*\d{2,4}\??$"),  # 1850-1860, 1850/60
    re.compile(r"^\d{4}-\d{2}(-\d{2})?([T ]\d{2}:\d{2}.*)?$"),  # ISO 8601
    re.compile(r"^\d{1,2}[/.]\d{1,2}[/.]\d{4}$"),  # 03/05/1850
    re.compile(r"^[XVI]+e\s+(s\.|siècle)", re.IGNORECASE),  # XIXe siècle
)
_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_URI_RE = re.compile(r"^(https?://|urn:)\S+$", re.IGNORECASE)
_ARK_RE = re.compile(r"ark:/?\d{5}/\S+", re.IGNORECASE)
_ISSN_RE = re.compile(r"^(issn[:\s]*)?\d{4}-\d{3}[\dX]$", re.IGNORECASE)
_ISBN_RE = re.compile(r"^(isbn[:\s-]*)?([\d][\d\s-]{8,16}[\dX])$", re.IGNORECASE)
_DOI_RE = re.compile(r"^(doi:\s*|https?://(dx\.)?doi\.org/)?10\.\d{4,9}/\S+$", re.IGNORECASE)
# ISO 639-1, 639-2/B and /T codes and names found in cultural heritage data.
_LANGUAGES = frozenset(
    [
        "fr",
        "fre",
        "fra",
        "en",
        "eng",
        "de",
        "ger",
        "deu",
        "es",
        "spa",
        "it",
        "ita",
        "la",
        "lat",
        "pt",
        "por",
        "nl",
        "dut",
        "nld",
        "ar",
        "ara",
        "ru",
        "rus",
        "zh",
        "chi",
        "zho",
        "ja",
        "jpn",
        "el",
        "gre",
        "ell",
        "grc",
        "oc",
        "oci",
        "br",
        "bre",
        "ca",
        "cat",
        "eu",
        "baq",
        "eus",
        "co",
        "cos",
        "pl",
        "pol",
        "sv",
        "swe",
        "da",
        "dan",
        "no",
        "nor",
        "fi",
        "fin",
        "cs",
        "cze",
        "ces",
        "hu",
        "hun",
        "ro",
        "rum",
        "ron",
        "tr",
        "tur",
        "he",
        "heb",
        "ga",
        "gle",
        "cy",
        "wel",
        "cym",
        "mul",
        "und",
        "zxx",
        "français",
        "francais",
        "anglais",
        "allemand",
        "espagnol",
        "italien",
        "latin",
        "english",
        "french",
        "german",
        "spanish",
        "italian",
        "latin",
    ]
)
_LANGUAGE_TAG_RE = re.compile(r"^([a-z]{2,3})([-_][a-z]{2,4})?$", re.IGNORECASE)

PATTERNS: tuple[str, ...] = ("date", "datetime", "uri", "ark", "isbn", "issn", "doi", "language")


def _isbn(text: str) -> bool:
    match = _ISBN_RE.match(text)
    if not match:
        return False
    digits = re.sub(r"[\s-]", "", match.group(2))
    return len(digits) in {10, 13}


def _language(text: str) -> bool:
    lowered = text.lower()
    if lowered in _LANGUAGES:
        return True
    match = _LANGUAGE_TAG_RE.match(lowered)
    return bool(match and match.group(1) in _LANGUAGES)


def value_patterns(value: Any) -> set[str]:
    """The patterns a single value follows."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        return set()
    text = str(value).strip()
    found: set[str] = set()
    if any(r.match(text) for r in _DATE_RES):
        found.add("date")
    if _DATETIME_RE.match(text):
        found.update({"date", "datetime"})
    if _URI_RE.match(text):
        found.add("uri")
    if _ARK_RE.search(text):
        found.add("ark")
    if _ISSN_RE.match(text):
        found.add("issn")
    elif _isbn(text):
        found.add("isbn")
    if _DOI_RE.match(text):
        found.add("doi")
    if _language(text):
        found.add("language")
    return found


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if value is _EMPTY:
        return "empty"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    return "other"


def _non_empty(value: Any) -> bool:
    if value is None or value is _EMPTY:
        return False
    return not (isinstance(value, str) and not value.strip())


def _walk(node: Any, prefix: str, out: dict[str, list[Any]], depth: int) -> None:
    if depth > MAX_DEPTH:
        return
    if isinstance(node, dict):
        if not node and prefix:
            out.setdefault(prefix, []).append(_EMPTY)
        for key, value in node.items():
            if not prefix and str(key).startswith("@"):
                continue  # Silene's own annotation (``@sets``), not the source's
            path = f"{prefix}.{key}" if prefix else str(key)
            if path in out or len(out) < MAX_PATHS:
                _walk(value, path, out, depth + 1)
    elif isinstance(node, list | tuple):
        if not node and prefix:
            out.setdefault(prefix, []).append(_EMPTY)
        for item in node:
            _walk(item, prefix, out, depth + 1)
    elif prefix:
        out.setdefault(prefix, []).append(node)


@dataclass
class FieldProfile:
    """What one path holds across the sample."""

    path: str
    sampled: int
    present: int = 0  # records with at least one non-empty value
    empty: int = 0  # records with only empty strings, lists or objects
    null: int = 0  # records with only ``null``
    multi: int = 0  # records with more than one non-empty value
    values: int = 0  # non-empty values in all
    types: set[str] = field(default_factory=set)
    distinct_values: set[str] = field(default_factory=set)
    examples: list[str] = field(default_factory=list)
    hits: Counter[str] = field(default_factory=Counter)
    chars: int = 0
    semicolons: int = 0
    digest: Any = field(default_factory=hashlib.sha256)

    @property
    def absent(self) -> int:
        return self.sampled - self.present - self.empty - self.null

    @property
    def cardinality(self) -> str:
        return "multi" if self.multi else "single"

    @property
    def distinct(self) -> int:
        return len(self.distinct_values)

    @property
    def avg_length(self) -> float:
        return self.chars / self.values if self.values else 0.0

    @property
    def patterns(self) -> list[str]:
        """Patterns most values follow (:data:`DOMINANT`)."""
        if not self.values:
            return []
        return [p for p in PATTERNS if self.hits[p] >= DOMINANT * self.values]

    @property
    def value_types(self) -> set[str]:
        """Types of the non-empty values (``null`` and empty left out)."""
        return self.types - {"null", "empty"}

    @property
    def fingerprint(self) -> str:
        """Equal for two paths holding the same values in every record."""
        return str(self.digest.hexdigest())

    def add(self, index: int, raw: list[Any]) -> None:
        kept = [v for v in raw if _non_empty(v)]
        self.types.update(_type_name(v) for v in raw)
        if kept:
            self.present += 1
        elif any(v is None for v in raw):
            self.null += 1
        else:
            self.empty += 1
        if len(kept) > 1:
            self.multi += 1
        self.digest.update(repr((index, [str(v) for v in kept])).encode())
        for value in kept:
            text = str(value)
            self.values += 1
            self.chars += len(text)
            if ";" in text:
                self.semicolons += 1
            if len(self.distinct_values) < MAX_DISTINCT:
                self.distinct_values.add(text)
            if len(self.examples) < EXAMPLES and text not in self.examples:
                self.examples.append(text)
            self.hits.update(value_patterns(value))

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "types": sorted(self.types),
            "present": self.present,
            "empty": self.empty,
            "null": self.null,
            "absent": self.absent,
            "presence": round(self.present / self.sampled, 2) if self.sampled else 0.0,
            "cardinality": self.cardinality,
            "distinct": self.distinct,
            "examples": [_truncate(e, EXAMPLE_CHARS) for e in self.examples],
            "patterns": self.patterns,
        }


def _truncate(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def profile_documents(documents: list[dict[str, Any]]) -> dict[str, FieldProfile]:
    """Every path of ``documents``, in order of first appearance."""
    profiles: dict[str, FieldProfile] = {}
    sampled = len(documents)
    for index, doc in enumerate(documents):
        found: dict[str, list[Any]] = {}
        _walk(doc, "", found, 0)
        for path, raw in found.items():
            if path not in profiles:
                if len(profiles) >= MAX_PATHS:
                    continue
                profiles[path] = FieldProfile(path, sampled)
            profiles[path].add(index, raw)
    return profiles
