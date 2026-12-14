"""Regression tests for the phase 2 consolidation (docs/remediation-plan.md).

One section per task id (R2.x). Each test fails on the code before its fix.
"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.dependencies import container
from app.main import app

# ---------------------------------------------------------------------------
# R2.1 — no public cursor
# ---------------------------------------------------------------------------


def test_r2_1_cursor_is_an_unknown_parameter(client: TestClient) -> None:
    response = client.get("/v1/search", params={"q": "x", "cursor": "WyJhIl0"})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_parameter"


def test_r2_1_max_depth_has_no_bypass(client: TestClient) -> None:
    depth = container.policy.profile.max_depth
    response = client.get("/v1/search", params={"q": "x", "page": depth, "page_size": 50})
    assert response.status_code == 400


def test_r2_1_no_cursor_in_any_public_representation(client: TestClient) -> None:
    for params, headers in (
        ({"q": "x"}, {}),
        ({"q": "x", "include_fields": "title"}, {}),
        ({"q": "x"}, {"accept": "application/ld+json"}),
    ):
        response = client.get("/v1/search", params=params, headers=headers)
        assert response.status_code == 200, response.text
        assert "cursor" not in response.text
    assert "cursor" not in json.dumps(app.openapi())
