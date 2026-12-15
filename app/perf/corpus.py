"""A synthetic catalogue for performance runs (decision I-14).

Deterministic for a seed and never stored in the repository: the same
``(count, seed)`` always yields the same records. It is not a
qualification set (its text is made of invented words); it only has the
shape of a textual catalogue of spec V1 §15.1: titles, descriptions,
creators, subjects, types and dates, with a median record well under
2 KiB.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from typing import Any

TYPES = ("book", "map", "manuscript", "photograph", "print", "object")
_SYLLABLES = (
    "ba", "ce", "di", "fo", "gu", "la", "me", "ni", "po", "ru",
    "sa", "te", "vi", "zo", "an", "er", "in", "or", "ul", "ys",
)  # fmt: skip
VOCABULARY_SIZE = 4000
SUBJECT_COUNT = 300
CREATOR_COUNT = 5000


def vocabulary(seed: int = 1) -> list[str]:
    """Invented words, frequent ones first (a Zipf-like draw favours them)."""
    rng = random.Random(f"silene-perf-words-{seed}")  # noqa: S311 - a reproducible corpus, not a secret
    words: list[str] = []
    seen: set[str] = set()
    while len(words) < VOCABULARY_SIZE:
        word = "".join(rng.choice(_SYLLABLES) for _ in range(rng.randint(2, 4)))
        if word not in seen:
            seen.add(word)
            words.append(word)
    return words


def _zipf_index(rng: random.Random, size: int) -> int:
    # Inverse-transform draw of a rank with a heavy head: a few words are
    # in many records, most are rare, as in real catalogues.
    return min(size - 1, int(size ** rng.random()) - 1)


def records(count: int, *, seed: int = 1) -> Iterator[dict[str, Any]]:
    """``count`` stored documents (``source_record_id``, ``record``, ``collections``)."""
    words = vocabulary(seed)
    rng = random.Random(f"silene-perf-records-{seed}")  # noqa: S311 - a reproducible corpus, not a secret
    subjects = [f"{words[i].capitalize()} {words[i + 1]}" for i in range(0, 2 * SUBJECT_COUNT, 2)]
    creators = [
        f"{words[(7 * i) % len(words)].capitalize()}, {words[(11 * i + 3) % len(words)].capitalize()}"
        for i in range(CREATOR_COUNT)
    ]

    def text(low: int, high: int) -> str:
        return " ".join(words[_zipf_index(rng, len(words))] for _ in range(rng.randint(low, high)))

    for n in range(count):
        year = rng.randint(1450, 2020)
        record: dict[str, Any] = {
            "id": f"perf-{n:07d}",
            "type": rng.choice(TYPES),
            "title": text(2, 9).capitalize(),
            "description": text(15, 140).capitalize() + ".",
            "creators": [
                creators[_zipf_index(rng, CREATOR_COUNT)] for _ in range(rng.randint(1, 3))
            ],
            "subjects": sorted(
                {subjects[_zipf_index(rng, SUBJECT_COUNT)] for _ in range(rng.randint(1, 4))}
            ),
            "date": {"start": str(year), "end": str(year + rng.choice((0, 0, 0, 1, 10)))},
        }
        yield {"source_record_id": record["id"], "record": record, "collections": ["main"]}


def query_words(seed: int = 1, count: int = 200) -> list[str]:
    """Search words for the load, drawn like the corpus: common and rare ones."""
    words = vocabulary(seed)
    rng = random.Random(f"silene-perf-queries-{seed}")  # noqa: S311 - a reproducible corpus, not a secret
    return [words[_zipf_index(rng, len(words))] for _ in range(count)]
