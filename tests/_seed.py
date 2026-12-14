"""Seed a disposable real-backend index for the integration suites.

Silene never writes to the engine it reads (decision D-2): the test
fixtures fill their indices themselves, through ``_bulk``.
"""

from __future__ import annotations

import json
from typing import Any

import httpx


def seed(es: httpx.Client, index: str, docs: list[dict[str, Any]]) -> None:
    """Index ``docs`` (``_id`` from ``id`` when present), then refresh."""
    lines: list[str] = []
    for doc in docs:
        action: dict[str, Any] = {}
        if doc.get("id") not in (None, ""):
            action["_id"] = str(doc["id"])
        lines += [json.dumps({"index": action}), json.dumps(doc)]
    resp = es.post(
        f"/{index}/_bulk",
        content="\n".join(lines) + "\n",
        headers={"content-type": "application/x-ndjson"},
    )
    resp.raise_for_status()
    assert not resp.json()["errors"], resp.text[:500]
    es.post(f"/{index}/_refresh").raise_for_status()
