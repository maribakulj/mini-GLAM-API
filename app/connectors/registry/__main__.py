"""``python -m app.connectors.registry [--check]``: write docs/compatibility.md."""

from __future__ import annotations

import sys
from pathlib import Path

from app.connectors.registry.compat_doc import render

TARGET = Path(__file__).resolve().parents[3] / "docs" / "compatibility.md"


def main(argv: list[str]) -> int:
    page = render()
    if "--check" in argv:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != page:
            print(
                f"{TARGET} is out of date: run python -m app.connectors.registry", file=sys.stderr
            )
            return 1
        return 0
    TARGET.write_text(page, encoding="utf-8")
    print(f"wrote {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
