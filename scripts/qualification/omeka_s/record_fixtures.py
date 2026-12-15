"""Record anonymous Omeka S API responses as test fixtures (decision D-5).

Reads a populated qualification instance (``install.sh`` + ``populate.py``)
without any key, as Silene's connector does, and writes one JSON file per
response into ``tests/fixtures/omeka_s/<version>/``::

    {"url_path", "method", "status", "headers": {Content-Type,
     Omeka-S-Version, Omeka-S-Total-Results, Link}, "body" | "body_text",
     "dataset_id"?, "case"?}

Only records of ``silene-synthetic-v1`` are kept: list responses are
filtered by ``dcterms:identifier`` against the dataset, so nothing else an
instance may hold ends up in the repository. Never point this script at a
third party's production instance (D-5).

The fixtures serve fast unit tests. They qualify nothing.

Usage::

    python scripts/qualification/omeka_s/record_fixtures.py \\
        --dataset PATH --instance-dir DIR [--out tests/fixtures/omeka_s/VERSION]

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

Json = dict[str, Any]
KEPT_HEADERS = ("Content-Type", "Omeka-S-Version", "Omeka-S-Total-Results", "Link")
PAGE_SIZE = 5

# fixture name -> (dataset record id, case described)
ITEM_CASES: dict[str, tuple[str, str]] = {
    "item_public": ("silene-v1-0004", "public item with one public HTML media"),
    "item_private_value": ("silene-v1-0001", "public item, private dcterms:description value"),
    "item_private_media": ("silene-v1-0006", "public item, second media private"),
    "item_private_primary_media": (
        "silene-v1-0011",
        "public item, first (primary by position) media private",
    ),
    "item_private_primary_media_explicit": (
        "silene-v1-0013",
        "public item, o:primary_media explicitly set to a private media",
    ),
    "item_private_first_title": (
        "silene-v1-0014",
        "public item, two dcterms:title values, the first private",
    ),
    "item_link_to_private": (
        "silene-v1-0017",
        "public item, dcterms:relation resource:item to a private item",
    ),
    "item_only_in_private_set": ("silene-v1-0020", "public item, only in the private item set"),
    "item_in_public_and_private_set": (
        "silene-v1-0025",
        "public item in a public and the private item set",
    ),
    "item_unapproved_field": ("silene-v1-0221", "public item, public non-approved field"),
    "item_edge_ark_slash": ("ark:/99999/sln1e01/vol/2", "identifier: ARK with slashes"),
    "item_edge_ark_percent": ("ark:/99999/sln1e02%2F100%25", "identifier: ARK with %"),
    "item_edge_unicode_nfd": ("silene-v1-e04", "title in Unicode NFD"),
    "item_edge_date_uncertain": ("silene-v1-e06", "date 1850?"),
    "item_edge_multivalued": ("silene-v1-e09", "multi-valued fields, two item sets"),
    "item_edge_missing_title": ("silene-v1-e10", "no dcterms:title"),
    "item_private": ("silene-v1-0201", "private item, read anonymously"),
    "item_toggle_visibility": ("silene-v1-0190", "public item the TST-08 test makes private"),
    "item_delete": ("silene-v1-0195", "public item the TST-16 test deletes"),
}


def fetch(base_url: str, path: str, method: str = "GET") -> Json:
    request = urllib.request.Request(base_url + path, method=method)  # noqa: S310
    request.add_header("Accept", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            status, headers, raw = response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        status, headers, raw = exc.code, exc.headers, exc.read()
    selected = {name: headers.get(name) for name in KEPT_HEADERS if headers.get(name) is not None}
    entry: Json = {"url_path": path, "method": method, "status": status, "headers": selected}
    if not raw:
        entry["body"] = None
        return entry
    try:
        entry["body"] = json.loads(raw)
    except ValueError:
        entry["body_text"] = raw.decode("utf-8", "replace")
    return entry


def _identifiers(resource: Json) -> set[str]:
    return {str(v["@value"]) for v in resource.get("dcterms:identifier", []) if "@value" in v}


def keep_synthetic(entry: Json, synthetic_ids: set[str]) -> Json:
    """Drop from a list body every resource that is not in the dataset."""
    body = entry.get("body")
    if isinstance(body, list):
        kept = [r for r in body if _identifiers(r) & synthetic_ids]
        if len(kept) != len(body):
            entry["dropped_non_synthetic"] = len(body) - len(kept)
        entry["body"] = kept
    elif isinstance(body, dict) and "o:id" in body and not _identifiers(body) & synthetic_ids:
        raise RuntimeError(f"{entry['url_path']}: not a silene-synthetic-v1 resource")
    return entry


def record(base_url: str, dataset: Json, ids: Json) -> dict[str, Json]:
    synthetic = {r["id"] for r in dataset["records"]}
    synthetic |= {c["id"] for c in dataset["collections"]}
    synthetic |= {m["id"] for r in dataset["records"] for m in r["media"]}
    items: dict[str, int] = ids["items"]
    media: dict[str, int] = ids["media"]
    sets: dict[str, int] = ids["item_sets"]

    fixtures: dict[str, Json] = {
        "api_root": fetch(base_url, "/api"),
        "items_head": fetch(base_url, f"/api/items?per_page={PAGE_SIZE}", method="HEAD"),
        "items_page_1": fetch(base_url, f"/api/items?page=1&per_page={PAGE_SIZE}"),
        "items_page_2": fetch(base_url, f"/api/items?page=2&per_page={PAGE_SIZE}"),
        "items_sorted_by_title": fetch(
            base_url, f"/api/items?sort_by=title&sort_order=asc&per_page={PAGE_SIZE}"
        ),
        "items_in_private_set": fetch(
            base_url, f"/api/items?item_set_id={sets['silene-v1-col-private']}"
        ),
        "item_sets": fetch(base_url, "/api/item_sets"),
        "item_set_public": fetch(base_url, f"/api/item_sets/{sets['silene-v1-col-a']}"),
        "item_set_private": fetch(base_url, f"/api/item_sets/{sets['silene-v1-col-private']}"),
        "media_public": fetch(base_url, f"/api/media/{media['silene-v1-0006-m1']}"),
        "media_private": fetch(base_url, f"/api/media/{media['silene-v1-0006-m2']}"),
        "properties_dcterms_title": fetch(base_url, "/api/properties?term=dcterms:title"),
        "resource_classes_sample": fetch(base_url, "/api/resource_classes?per_page=3"),
        "items_unknown_id": fetch(base_url, "/api/items/999999"),
    }
    for name, (dataset_id, case) in ITEM_CASES.items():
        entry = fetch(base_url, f"/api/items/{items[dataset_id]}")
        entry["dataset_id"] = dataset_id
        entry["case"] = case
        fixtures[name] = entry
    for entry in fixtures.values():
        # Vocabulary resources (properties, classes) are Omeka's own, not records.
        if entry["url_path"].startswith(("/api/items", "/api/item_sets", "/api/media")):
            keep_synthetic(entry, synthetic)
    return fixtures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record anonymous Omeka S API fixtures")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--instance-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    dataset = json.loads(args.dataset.read_text("utf-8"))
    ids = json.loads((args.instance_dir / "omeka-ids.json").read_text("utf-8"))
    base_url = str(ids["omeka_url"]).rstrip("/")
    version = str(ids.get("omeka_version") or "unknown")
    out = args.out or Path("tests/fixtures/omeka_s") / version
    out.mkdir(parents=True, exist_ok=True)

    fixtures = record(base_url, dataset, ids)
    for name, entry in fixtures.items():
        text = json.dumps(entry, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        (out / f"{name}.json").write_text(text, encoding="utf-8")
    manifest = {
        "omeka_s_version": version,
        "base_url": base_url,
        "dataset": dataset["dataset"],
        "dataset_fingerprint_sha256": dataset["fingerprint_sha256"],
        "anonymous": True,
        "kept_headers": list(KEPT_HEADERS),
        "item_ids": ids["items"],
        "item_set_ids": ids["item_sets"],
        "media_ids": ids["media"],
        "fixtures": sorted(fixtures),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"recorded {len(fixtures)} fixtures from {base_url} into {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
