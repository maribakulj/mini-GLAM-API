"""Every ``os.open`` in the application asks for binary mode.

On Windows a descriptor from ``os.open`` is in text mode unless
``O_BINARY`` is given, and ``os.fdopen(fd, "wb")`` keeps that mode: every
LF written becomes CRLF. The desktop install test caught it as a
configuration revision that no longer matched its manifest digest
(``config_store_invalid``); backups, uploads and restores share the same
pattern. POSIX has no such flag (``getattr(os, "O_BINARY", 0)`` is 0), so
only this static guard can catch a regression on a Linux runner.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[2] / "app"


def _os_open_calls() -> list[tuple[Path, ast.Call]]:
    calls: list[tuple[Path, ast.Call]] = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "open"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "os"
            ):
                calls.append((path, node))
    return calls


def test_the_scan_finds_the_known_calls() -> None:
    assert len(_os_open_calls()) >= 10


def test_every_os_open_passes_the_binary_flag() -> None:
    missing = []
    for path, call in _os_open_calls():
        flags = ast.unparse(call.args[1]) if len(call.args) > 1 else ""
        if "O_BINARY" not in flags:
            missing.append(f"{path.relative_to(APP.parent)}:{call.lineno}")
    assert not missing, f"os.open without O_BINARY (text mode on Windows): {missing}"
