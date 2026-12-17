"""The project is called Silene, and only Silene.

No tracked file names the project otherwise: not in the docs, the code,
the scripts or the tests. Python's own packaging words (``*.egg-info``,
``.eggs/``) and the English idiom "chicken-and-egg" are not names of
this project and stay allowed.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Built from pieces so that this file does not name what it forbids.
_OLD = "E" + "GG"
FORBIDDEN = re.compile(
    "|".join(
        [
            rf"\b{_OLD}\b",
            rf"{_OLD}[-_ ]?API",
            rf"{_OLD.lower()}[-_]api",
            rf"\b{_OLD}_[A-Z]",
            rf"\b{_OLD.lower()}_(?:lang|state|requests|backend|rate|home)",
            r"easy[-_ ]?glam(?:[-_ ]?gateway)?",
        ]
    ),
    re.IGNORECASE,
)
ALLOWED = re.compile(r"\.eggs?\b|eggs/|egg-info|chicken-and-egg", re.IGNORECASE)


def _tracked_text_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout.decode()
    files = []
    for name in filter(None, out.split("\0")):
        path = ROOT / name
        if not path.is_file():
            continue
        try:
            path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        files.append(path)
    return files


def test_no_tracked_file_names_the_project_otherwise() -> None:
    files = _tracked_text_files()
    assert len(files) > 500
    hits = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for match in FORBIDDEN.finditer(line):
                if not ALLOWED.search(line[max(0, match.start() - 12) : match.end() + 12]):
                    hits.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]}")
    assert hits == []


def test_the_scan_catches_the_old_name() -> None:
    # The guard itself: each form of the old name is caught, the allowed
    # packaging words and idiom are not.
    for text in (
        f"{_OLD}-API",
        f"{_OLD} API",
        f"{_OLD.lower()}-api check-config",
        f"{_OLD}_HOME",
        f"{_OLD.lower()}_lang",
        "Easy " + "GLAM " + "Gateway",
        f"named {_OLD} until",
    ):
        assert FORBIDDEN.search(text), text
    for text in ("*.egg-info", ".eggs/", "develop-eggs/", "the chicken-and-egg bug"):
        match = FORBIDDEN.search(text)
        assert match is None or ALLOWED.search(text), text
