"""Every way ``app/`` could open a network client of its own (decision I-58, F9).

A source is reached only through ``app.network.egress.source_client``.
This scan lists, outside type annotations, each place in ``app/`` that
could open a client another way:

* ``Client``, ``AsyncClient``, ``HTTPTransport``, ``AsyncHTTPTransport``
  as an attribute of anything (an aliased ``httpx``, a call, a
  ``functools.partial(httpx.Client, ...)``);
* the module-level helpers of httpx (``httpx.get``, ``httpx.stream``...);
* the ``httpx`` module itself handed on as a value (``getattr(httpx, ...)``);
* any of those names imported from ``httpx``, aliased or not;
* ``urllib.request``, ``http.client``, ``requests``, ``urllib3``,
  ``aiohttp``.

Each finding is ``(path, enclosing function, what)``; the enclosing
function is ``Class.method`` or ``function`` (``<module>`` at the top).
"""

from __future__ import annotations

import ast
from pathlib import Path

OPENERS = frozenset({"Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport"})
HELPERS = frozenset(
    {"get", "post", "put", "patch", "delete", "head", "options", "stream", "request"}
)
OTHER_CLIENTS = ("urllib.request", "http.client", "requests", "urllib3", "aiohttp")

Finding = tuple[str, str, str]


def _annotation_nodes(tree: ast.AST) -> set[int]:
    inside: set[int] = set()
    roots: list[ast.AST] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.arg) and node.annotation is not None:
            roots.append(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns:
            roots.append(node.returns)
        elif isinstance(node, ast.AnnAssign):
            roots.append(node.annotation)
    for root in roots:
        inside.update(id(n) for n in ast.walk(root))
    return inside


def _other_client(module: str) -> bool:
    return any(module == name or module.startswith(name + ".") for name in OTHER_CLIENTS)


def scan(source: str, rel: str) -> list[Finding]:
    tree = ast.parse(source)
    annotations = _annotation_nodes(tree)
    found: list[Finding] = []

    aliases = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                if name.name == "httpx":
                    aliases.add(name.asname or "httpx")

    def visit(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            inner = where
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                inner = child.name if where == "<module>" else f"{where}.{child.name}"
            check(child, node, inner)
            visit(child, inner)

    def check(node: ast.AST, parent: ast.AST, where: str) -> None:
        if id(node) in annotations:
            return
        if isinstance(node, ast.Attribute):
            if node.attr in OPENERS:
                found.append((rel, where, node.attr))
            elif (
                node.attr in HELPERS
                and isinstance(node.value, ast.Name)
                and node.value.id in aliases
            ):
                found.append((rel, where, f"httpx.{node.attr}"))
        elif isinstance(node, ast.Name) and node.id in aliases:
            if not (isinstance(parent, ast.Attribute) and parent.value is node):
                found.append((rel, where, "httpx as a value"))
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "httpx" or module.startswith("httpx."):
                for name in node.names:
                    if name.name in OPENERS | HELPERS or name.name == "*":
                        found.append((rel, where, f"from httpx import {name.name}"))
            for name in node.names:
                if _other_client(f"{module}.{name.name}") or _other_client(module):
                    found.append((rel, where, f"from {module} import {name.name}"))
        elif isinstance(node, ast.Import):
            for name in node.names:
                if _other_client(name.name):
                    found.append((rel, where, f"import {name.name}"))

    visit(tree, "<module>")
    return found


def scan_tree(root: Path, folder: str = "app") -> list[Finding]:
    found: list[Finding] = []
    for path in sorted((root / folder).rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        found.extend(scan(path.read_text(encoding="utf-8"), rel))
    return found


# The closed list (decision I-58): each entry is one function, never a
# whole file, and none of them reaches a source.
ALLOWED: frozenset[Finding] = frozenset(
    {
        # The factory: the guarded client class and its transport.
        ("app/network/egress.py", "SourceClient", "Client"),
        ("app/network/egress.py", "source_client", "HTTPTransport"),
        # Silene's own public address, checked by the network assistant.
        ("app/network/probe.py", "fetch", "Client"),
        # GitHub's release API, a fixed host.
        ("app/admin_api/releases.py", "_fetch_latest_from_github", "Client"),
        # The local loopback of an update's health check.
        ("app/update/install.py", "SystemRunner.healthy", "Client"),
        # The performance bench drives the Silene it started itself.
        ("app/perf/bench.py", "wait_ready", "Client"),
        ("app/perf/bench.py", "drive", "Client"),
        ("app/perf/bench.py", "overload", "Client"),
        ("app/perf/load.py", "closed_loop.caller", "Client"),
    }
)
