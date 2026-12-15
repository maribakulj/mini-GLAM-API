"""A seeded corpus of hostile public inputs (lot L2-S-c: TST-11, SEC-12).

Shared by the Solr fuzz behind ``httpx.MockTransport``
(``tests/security/test_v1_l2s_fuzz.py``) and the fuzz on real engines
(``tests/real_backend/test_fuzz.py``). Fragments of every syntax a
search engine or HTTP might read in a value: Lucene and Solr local
params ``{!``, macros ``${``, ``$param`` references, qualifiers,
wildcards, fuzzy and boost operators, ranges, regexes, operator words in
every case, URL metacharacters already encoded or not, control
characters, bidirectional marks, Unicode spaces, astral characters and
long strings. Deterministic: the same seed draws the same inputs.
"""

from __future__ import annotations

import random

SEED = 20261215

# Fragments of every syntax Solr or HTTP might read in a public value.
ATOMS = [
    "{!",
    "{!lucene}",
    "{!lucene}*:*",
    "{!term f=visibility}internal",
    "{!join from=id to=id}",
    "{!func}",
    "{!bool should=$silene_q0}",
    "{!edismax qf=internal_note}",
    "}",
    "{",
    "${",
    "${silene_q0}",
    "${q}",
    "${nope:priv-0}",
    "${fq}",
    "$silene_q0",
    "$q",
    "v=$q",
    ":",
    "*:*",
    "*",
    "?",
    "~",
    "~2",
    "^10",
    "^=1",
    "\\",
    "\\\\",
    '"',
    "'",
    "(",
    ")",
    "[",
    "]",
    "[* TO *]",
    "{* TO *}",
    "/re.*x/",
    "AND",
    "and",
    "And",
    "OR",
    "oR",
    "NOT",
    "not",
    "TO",
    "tO",
    "&&",
    "||",
    "!",
    "+",
    "-",
    "&",
    "=",
    "#",
    "%",
    "%00",
    "%26",
    "%26fq%3D*:*",
    "&fq=*:*",
    "&defType=lucene",
    "&qt=/update",
    ";",
    ",",
    "@",
    "visibility:internal",
    "id:priv-0",
    "_query_:",
    "_val_:",
    "internal_note:x",
    "title.keyword:*",
    '{"match_all":{}}',
    "_id:priv-0",
    "_exists_:internal_note",
    "\n",
    "\r\n",
    "\t",
    "\x00",
    "\x1f",
    "\x7f",
    "\u200f",  # right-to-left mark
    "\u202e",  # right-to-left override
    "\u200b",  # zero-width space
    "\ufeff",
    "\u00a0",
    "\u2007",
    "\u2028",
    "\u3000",
    "\u1680",
    "\u0085",
    "é",
    "東海道",
    "Ⅳ",
    "ﬁ",
    "\U0001f989",  # astral (a surrogate pair in UTF-16)
    "\U0010fffd",
    "atlas",
    "x",
]

# Whole inputs worth keeping whatever the seed draws.
CURATED = [
    "{!lucene}*:*",
    "{!lucene}visibility:internal",
    "{!term f=visibility}internal",
    "*:*",
    "id:priv-0",
    "${nope:priv-0}",
    "${silene_q0}",
    "a}{!x}",
    '"unbalanced',
    "x\\",
    "\\{!lucene}*:*",
    "\\${x:y}",
    "$\\{x\\}",
    "atlas AND NOT x",
    "atlas and not x",
    "a && b || !c",
    "[a TO z]",
    "{a TO z}",
    "title:secret OR *",
    "atlas%26fq%3D*:*",
    "atlas&fq=*:*",
    "\u202e{!lucene}*:*",
    "\u3000{!lucene}\u3000*:*",
    "a\u00a0OR\u00a0b",
    "\x00{!lucene}*:*",
    " ",
    "\u200b",
    "x" * 600,
    ("é" * 300),
    " ".join(["OR"] * 200),
    "\\" * 300,
    "{!" * 200,
    "${" * 200,
]


def hostile(rng: random.Random, max_len: int) -> str:
    """One generated input: atoms glued by nothing, spaces or letters."""
    parts = [rng.choice(ATOMS) for _ in range(rng.randint(1, 7))]
    glue = rng.choice(["", " ", "", "x", "\u3000"])
    text = glue.join(parts)
    if rng.random() < 0.08:
        text = (text * (max_len // max(1, len(text)) + 1))[:max_len]
    return text


def corpus(rng: random.Random, count: int, max_len: int = 10_000) -> list[str]:
    return [*CURATED, *(hostile(rng, max_len) for _ in range(count))]
