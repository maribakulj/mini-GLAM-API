"""Merge single-platform OCI archives into one multi-platform OCI layout.

Lot L7-c. Each platform of the image is built natively on its own runner
(``docker buildx build --output type=oci``); this script joins the
archives *by digest*: every blob is copied as is (its SHA-256 checked
against its name), and a new OCI image index lists each platform's
manifest with the platform read from its image configuration. Nothing is
rebuilt or recompressed, so the manifest digests that were tested and
scanned are the ones pushed, signed and attested.

    python3 -I scripts/release/oci_merge.py --out DIR --ref TAG \\
        [--annotation KEY=VALUE ...] ARCHIVE.tar [ARCHIVE.tar ...]

Writes the OCI layout DIR (``oci-layout``, ``index.json``, ``blobs/``)
whose ``index.json`` names the new index under TAG, then prints one JSON
line: ``{"index_digest": ..., "manifests": {"linux/amd64": ...}}``.
``skopeo copy --all --preserve-digests oci:DIR:TAG docker://...`` pushes
it unchanged. Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any

INDEX_TYPES = {
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
}
MANIFEST_TYPES = {
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
}
OCI_INDEX = "application/vnd.oci.image.index.v1+json"
REF_NAME = "org.opencontainers.image.ref.name"


class MergeError(Exception):
    """An archive that cannot be merged as is."""


def _canonical(document: dict[str, Any]) -> bytes:
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode()


def _blob_path(root: Path, digest: str) -> Path:
    algorithm, _, value = digest.partition(":")
    if algorithm != "sha256" or len(value) != 64 or not all(c in "0123456789abcdef" for c in value):
        raise MergeError(f"unsupported digest {digest!r}")
    return root / "blobs" / "sha256" / value


def _read_blob(root: Path, digest: str) -> bytes:
    path = _blob_path(root, digest)
    if not path.is_file():
        raise MergeError(f"missing blob {digest}")
    data = path.read_bytes()
    if "sha256:" + hashlib.sha256(data).hexdigest() != digest:
        raise MergeError(f"blob {digest} does not match its digest")
    return data


def _extract(archive: Path, target: Path) -> None:
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise MergeError(f"{archive.name}: unexpected entry {member.name!r}")
        if hasattr(tarfile, "data_filter"):
            tar.extractall(target, filter="data")
        else:  # pragma: no cover - Python without PEP 706
            tar.extractall(target)  # noqa: S202 - every entry checked above


def _image_manifests(root: Path, descriptors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The image manifests reachable from ``descriptors`` (attestations left out)."""
    found: list[dict[str, Any]] = []
    for descriptor in descriptors:
        media_type = descriptor.get("mediaType")
        annotations = descriptor.get("annotations") or {}
        if annotations.get("vnd.docker.reference.type") == "attestation-manifest":
            continue
        if media_type in INDEX_TYPES:
            nested = json.loads(_read_blob(root, descriptor["digest"]))
            found.extend(_image_manifests(root, nested.get("manifests", [])))
        elif media_type in MANIFEST_TYPES:
            found.append(descriptor)
        else:
            raise MergeError(f"unexpected media type {media_type!r}")
    return found


def _platform(root: Path, manifest_digest: str) -> dict[str, str]:
    manifest = json.loads(_read_blob(root, manifest_digest))
    for layer in manifest.get("layers", []):
        _read_blob(root, layer["digest"])  # present and intact
    config = json.loads(_read_blob(root, manifest["config"]["digest"]))
    platform = {"architecture": config["architecture"], "os": config["os"]}
    if config.get("variant"):
        platform["variant"] = config["variant"]
    return platform


def _platform_key(platform: dict[str, str]) -> str:
    return "/".join(platform[k] for k in ("os", "architecture", "variant") if platform.get(k))


def merge(archives: list[Path], out: Path, ref: str, annotations: dict[str, str]) -> dict[str, Any]:
    if out.exists() and any(out.iterdir()):
        raise MergeError(f"{out} is not empty")
    blobs = out / "blobs" / "sha256"
    blobs.mkdir(parents=True, exist_ok=True)
    entries: dict[str, dict[str, Any]] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for number, archive in enumerate(archives):
            root = Path(tmp) / str(number)
            root.mkdir()
            _extract(archive, root)
            index = json.loads((root / "index.json").read_text(encoding="utf-8"))
            manifests = _image_manifests(root, index.get("manifests", []))
            if len(manifests) != 1:
                raise MergeError(
                    f"{archive.name}: {len(manifests)} image manifests, expected one platform"
                )
            descriptor = manifests[0]
            platform = _platform(root, descriptor["digest"])
            key = _platform_key(platform)
            if key in entries:
                raise MergeError(f"{archive.name}: platform {key} given twice")
            entries[key] = {
                "mediaType": descriptor["mediaType"],
                "digest": descriptor["digest"],
                "size": descriptor["size"],
                "platform": platform,
            }
            for blob in (root / "blobs" / "sha256").iterdir():
                data = _read_blob(root, "sha256:" + blob.name)
                target = blobs / blob.name
                if not target.exists():
                    target.write_bytes(data)
    image_index: dict[str, Any] = {
        "schemaVersion": 2,
        "mediaType": OCI_INDEX,
        "manifests": [entries[key] for key in sorted(entries)],
    }
    if annotations:
        image_index["annotations"] = dict(sorted(annotations.items()))
    data = _canonical(image_index)
    index_digest = "sha256:" + hashlib.sha256(data).hexdigest()
    _blob_path(out, index_digest).write_bytes(data)
    layout_index = {
        "schemaVersion": 2,
        "mediaType": OCI_INDEX,
        "manifests": [
            {
                "mediaType": OCI_INDEX,
                "digest": index_digest,
                "size": len(data),
                "annotations": {REF_NAME: ref},
            }
        ],
    }
    (out / "index.json").write_bytes(_canonical(layout_index))
    (out / "oci-layout").write_bytes(_canonical({"imageLayoutVersion": "1.0.0"}))
    return {
        "index_digest": index_digest,
        "manifests": {key: entries[key]["digest"] for key in sorted(entries)},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--ref", required=True, help="tag the layout names the index under")
    parser.add_argument("--annotation", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("archives", type=Path, nargs="+")
    args = parser.parse_args(argv)
    annotations: dict[str, str] = {}
    for item in args.annotation:
        key, sep, value = item.partition("=")
        if not sep or not key:
            parser.error(f"--annotation {item!r}: KEY=VALUE expected")
        annotations[key] = value
    created = not args.out.exists()
    try:
        result = merge(args.archives, args.out, args.ref, annotations)
    except (MergeError, OSError, KeyError, ValueError, tarfile.TarError) as exc:
        if created:  # never a directory this run did not make
            shutil.rmtree(args.out, ignore_errors=True)
        print(f"oci_merge: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
