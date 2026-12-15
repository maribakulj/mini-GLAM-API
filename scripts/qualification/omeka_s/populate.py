"""Populate an Omeka S qualification instance with ``silene-synthetic-v1``.

Decision D-5. Reads the dataset written by
``scripts/qualification/make_dataset.py`` and creates, through the Omeka S
REST API and the bootstrap key that ``install.sh`` inserted:

* one item set per collection (``o:is_public`` per collection);
* one item per record (``o:is_public`` per record), its Dublin Core values
  (private values with ``is_public: false``), its item sets, its
  ``resource:item`` links and its HTML media (``o:ingester: html``, no
  file, ``o:is_public`` per media, in dataset order);
* ``o:primary_media`` when the record names one.

Idempotent: records already present (matched by ``dcterms:identifier``)
are left alone. Writes ``omeka-ids.json`` next to the instance: dataset
id -> Omeka ``o:id`` for item sets, items and media.

Usage::

    python scripts/qualification/omeka_s/populate.py \\
        --dataset PATH --instance-dir DIR [--url URL]

The API key is used for population only: Silene reads anonymously.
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


class OmekaClient:
    """Minimal Omeka S REST client, authenticated by key_identity/credential."""

    def __init__(self, base_url: str, identity: str, credential: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.auth = {"key_identity": identity, "key_credential": credential}

    def _url(self, path: str, params: dict[str, str] | None = None) -> str:
        query = {**(params or {}), **self.auth}
        return f"{self.base_url}/api/{path}?{urllib.parse.urlencode(query)}"

    def request(
        self,
        method: str,
        path: str,
        params: dict[str, str] | None = None,
        body: Json | None = None,
    ) -> Any:
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(  # noqa: S310 - local instance URL
            self._url(path, params), data=data, method=method
        )
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                payload = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:2000]
            raise RuntimeError(f"{method} /api/{path}: HTTP {exc.code}: {detail}") from exc
        return json.loads(payload) if payload else None

    def get_all(self, path: str, params: dict[str, str] | None = None) -> list[Json]:
        results: list[Json] = []
        page = 1
        while True:
            batch = self.request(
                "GET", path, {**(params or {}), "page": str(page), "per_page": "100"}
            )
            if not batch:
                return results
            results.extend(batch)
            page += 1


def _literal(property_id: int, value: str, public: bool = True) -> Json:
    return {"type": "literal", "property_id": property_id, "@value": value, "is_public": public}


def _identifier(resource: Json) -> str | None:
    for value in resource.get("dcterms:identifier", []):
        if "@value" in value:
            return str(value["@value"])
    return None


def property_ids(client: OmekaClient, terms: list[str]) -> dict[str, int]:
    ids: dict[str, int] = {}
    for term in terms:
        found = client.request("GET", "properties", {"term": term})
        if not found:
            raise RuntimeError(f"property {term} not found")
        ids[term] = int(found[0]["o:id"])
    return ids


def resource_class_ids(client: OmekaClient, types: set[str]) -> dict[str, int]:
    ids: dict[str, int] = {}
    for name in sorted(types):
        found = client.request("GET", "resource_classes", {"term": f"dctype:{name}"})
        if found:
            ids[name] = int(found[0]["o:id"])
    return ids


def item_set_payload(collection: Json, props: dict[str, int], pmap: dict[str, str]) -> Json:
    return {
        "o:is_public": bool(collection["public"]),
        pmap["id"]: [_literal(props[pmap["id"]], collection["id"])],
        pmap["title"]: [_literal(props[pmap["title"]], collection["title"])],
        pmap["description"]: [_literal(props[pmap["description"]], collection["description"])],
    }


def item_payload(
    record: Json,
    props: dict[str, int],
    pmap: dict[str, str],
    classes: dict[str, int],
    item_set_ids: dict[str, int],
    item_ids: dict[str, int],
) -> Json:
    values: dict[str, list[Json]] = {}

    def add(field: str, value: str, public: bool = True, first: bool = False) -> None:
        term = pmap[field]
        entry = _literal(props[term], value, public)
        bucket = values.setdefault(term, [])
        if first:
            bucket.insert(0, entry)
        else:
            bucket.append(entry)

    add("id", record["id"])
    if record["title"] is not None:
        add("title", record["title"])
    for field in ("creators", "subjects", "dates", "language"):
        for value in record[field]:
            add(field, value)
    for field in ("type", "description", "rights", "internal_note"):
        if record.get(field) is not None:
            add(field, record[field])
    for private in record["private_values"]:
        add(private["field"], private["value"], public=False, first=bool(private["first"]))
    for target in record["relations"]:
        term = pmap["relation"]
        values.setdefault(term, []).append(
            {
                "type": "resource:item",
                "property_id": props[term],
                "value_resource_id": item_ids[target],
                "is_public": True,
            }
        )

    payload: Json = {
        "o:is_public": bool(record["public"]),
        "o:item_set": [{"o:id": item_set_ids[c]} for c in record["collections"]],
        "o:media": [
            {
                "o:ingester": "html",
                "html": media["html"],
                "o:is_public": bool(media["public"]),
                pmap["title"]: [_literal(props[pmap["title"]], media["title"])],
                pmap["id"]: [_literal(props[pmap["id"]], media["id"])],
            }
            for media in record["media"]
        ],
        **values,
    }
    if record["type"] in classes:
        payload["o:resource_class"] = {"o:id": classes[record["type"]]}
    return payload


def populate(client: OmekaClient, dataset: Json) -> Json:
    pmap: dict[str, str] = dataset["projections"]["omeka_s"]["property_map"]
    props = property_ids(client, sorted(set(pmap.values())))
    classes = resource_class_ids(client, {r["type"] for r in dataset["records"]})

    existing_sets = {_identifier(s): int(s["o:id"]) for s in client.get_all("item_sets")}
    item_set_ids: dict[str, int] = {}
    for collection in dataset["collections"]:
        if collection["id"] in existing_sets:
            item_set_ids[collection["id"]] = existing_sets[collection["id"]]
            continue
        created = client.request(
            "POST", "item_sets", body=item_set_payload(collection, props, pmap)
        )
        item_set_ids[collection["id"]] = int(created["o:id"])

    existing_items = {_identifier(i): i for i in client.get_all("items")}
    item_ids: dict[str, int] = {}
    media_ids: dict[str, int] = {}
    created_count = 0
    # Link targets first, so that resource:item values can name them.
    records = sorted(dataset["records"], key=lambda r: bool(r["relations"]))
    for record in records:
        item = existing_items.get(record["id"])
        if item is None:
            payload = item_payload(record, props, pmap, classes, item_set_ids, item_ids)
            item = client.request("POST", "items", body=payload)
            created_count += 1
        item_ids[record["id"]] = int(item["o:id"])
        omeka_media = [int(m["o:id"]) for m in item.get("o:media", [])]
        if len(omeka_media) != len(record["media"]):
            raise RuntimeError(f"{record['id']}: media count mismatch")
        for media, media_oid in zip(record["media"], omeka_media, strict=True):
            media_ids[media["id"]] = media_oid
        primary = record.get("primary_media")
        if primary is not None:
            current = (item.get("o:primary_media") or {}).get("o:id")
            if current != media_ids[primary]:
                client.request(
                    "PATCH",
                    f"items/{item['o:id']}",
                    body={"o:primary_media": {"o:id": media_ids[primary]}},
                )

    return {
        "dataset": dataset["dataset"],
        "fingerprint_sha256": dataset["fingerprint_sha256"],
        "omeka_url": client.base_url,
        "item_sets": item_set_ids,
        "items": {r["id"]: item_ids[r["id"]] for r in dataset["records"]},
        "media": media_ids,
        "created_items": created_count,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Populate Omeka S with silene-synthetic-v1")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--instance-dir", type=Path, required=True)
    parser.add_argument("--url", default=None, help="instance URL (default: credentials.json)")
    parser.add_argument(
        "--out", type=Path, default=None, help="id map (default: DIR/omeka-ids.json)"
    )
    args = parser.parse_args(argv)

    credentials = json.loads((args.instance_dir / "credentials.json").read_text("utf-8"))
    dataset = json.loads(args.dataset.read_text("utf-8"))
    client = OmekaClient(
        args.url or credentials["url"], credentials["key_identity"], credentials["key_credential"]
    )
    mapping = populate(client, dataset)
    mapping["omeka_version"] = credentials.get("version")
    out = args.out or args.instance_dir / "omeka-ids.json"
    out.write_text(json.dumps(mapping, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    records = dataset["records"]
    print(
        f"populated {mapping['omeka_url']}: "
        f"{len(mapping['item_sets'])} item sets "
        f"({sum(not c['public'] for c in dataset['collections'])} private), "
        f"{len(records)} items ({sum(not r['public'] for r in records)} private, "
        f"{mapping['created_items']} created now), "
        f"{len(mapping['media'])} media "
        f"({sum(not m['public'] for r in records for m in r['media'])} private); "
        f"dataset sha256 {dataset['fingerprint_sha256']}; id map {out}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
