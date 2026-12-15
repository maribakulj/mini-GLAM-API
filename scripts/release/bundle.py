"""Write and verify the SHA256SUMS of a release directory (lot L7-c).

    python3 -I scripts/release/bundle.py sums DIR
    python3 -I scripts/release/bundle.py verify DIR

``sums`` writes ``DIR/SHA256SUMS`` over every regular file of DIR (sorted,
``sha256sum`` format) except SHA256SUMS itself and the signature bundles
(``*.sigstore.json``), which are made from it afterwards.

``verify`` refuses the directory, listing every problem, unless:

- SHA256SUMS lists plain file names, each once, each present, with a
  matching SHA-256, and every other file of DIR (signature bundles
  excepted) is listed: nothing unverified travels with the release;
- each server archive ``silene-server-*.tar.gz`` has its CycloneDX SBOM
  ``<archive name without .tar.gz>.cdx.json``, and at least one image SBOM
  ``silene-image-*.cdx.json`` is present;
- each ``*.cdx.json`` is a CycloneDX JSON document (``bomFormat``,
  ``specVersion`` 1.4 or later, ``metadata.component``) whose components
  include the ``silene-api`` package.

Standard library only; exit code 0 or 1.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

SUMS = "SHA256SUMS"
SIGNATURE_SUFFIX = ".sigstore.json"
SBOM_SUFFIX = ".cdx.json"
ARCHIVE = re.compile(r"^silene-server-.+-linux-(x86_64|aarch64)\.tar\.gz$")
IMAGE_SBOM = re.compile(r"^silene-image-.+-linux-(amd64|arm64)\.cdx\.json$")
LINE = re.compile(r"^([0-9a-f]{64}) [ *](.+)$")
PACKAGE = "silene-api"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _payload(directory: Path) -> list[Path]:
    return sorted(
        p
        for p in directory.iterdir()
        if p.is_file() and p.name != SUMS and not p.name.endswith(SIGNATURE_SUFFIX)
    )


def write_sums(directory: Path) -> Path:
    files = _payload(directory)
    if not files:
        raise SystemExit(f"bundle: {directory} holds nothing to sum")
    lines = [f"{_sha256(p)}  {p.name}\n" for p in files]
    target = directory / SUMS
    target.write_text("".join(lines), encoding="utf-8")
    return target


def _check_sbom(path: Path) -> list[str]:
    try:
        bom: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"{path.name}: not JSON ({exc})"]
    if not isinstance(bom, dict) or bom.get("bomFormat") != "CycloneDX":
        return [f"{path.name}: not a CycloneDX document"]
    problems: list[str] = []
    match = re.fullmatch(r"1\.(\d+)", str(bom.get("specVersion", "")))
    if not match or int(match.group(1)) < 4:
        problems.append(f"{path.name}: specVersion {bom.get('specVersion')!r}, 1.4 or later needed")
    if not isinstance(bom.get("metadata"), dict) or not bom["metadata"].get("component"):
        problems.append(f"{path.name}: no metadata.component")
    components = bom.get("components")
    if not isinstance(components, list) or not components:
        problems.append(f"{path.name}: no components")
    elif not any(isinstance(c, dict) and c.get("name") == PACKAGE for c in components):
        problems.append(f"{path.name}: the {PACKAGE} package is not among its components")
    return problems


def verify(directory: Path) -> list[str]:
    problems: list[str] = []
    sums = directory / SUMS
    if not sums.is_file():
        return [f"{SUMS} is missing"]
    listed: dict[str, str] = {}
    for number, line in enumerate(sums.read_text(encoding="utf-8").splitlines(), 1):
        match = LINE.match(line)
        if not match:
            problems.append(f"{SUMS} line {number}: not '<sha256>  <name>'")
            continue
        digest, name = match.groups()
        if "/" in name or "\\" in name or name in {".", ".."} or name.startswith("-"):
            problems.append(f"{SUMS} line {number}: {name!r} is not a plain file name")
        elif name in listed:
            problems.append(f"{SUMS} line {number}: {name} listed twice")
        else:
            listed[name] = digest
    for name, digest in sorted(listed.items()):
        path = directory / name
        if not path.is_file():
            problems.append(f"{name}: listed in {SUMS} but missing")
        elif _sha256(path) != digest:
            problems.append(f"{name}: SHA-256 does not match {SUMS}")
    names = [p.name for p in _payload(directory)]
    problems += [f"{name}: not listed in {SUMS}" for name in names if name not in listed]
    for name in names:
        if ARCHIVE.match(name):
            sbom = name.removesuffix(".tar.gz") + SBOM_SUFFIX
            if sbom not in names:
                problems.append(f"{name}: no SBOM {sbom}")
    if not any(IMAGE_SBOM.match(name) for name in names):
        problems.append("no image SBOM (silene-image-<version>-linux-<arch>.cdx.json)")
    for name in names:
        if name.endswith(SBOM_SUFFIX):
            problems += _check_sbom(directory / name)
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["sums", "verify"])
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    if not args.directory.is_dir():
        print(f"bundle: {args.directory} is not a directory", file=sys.stderr)
        return 1
    if args.command == "sums":
        print(write_sums(args.directory).read_text(encoding="utf-8"), end="")
        return 0
    problems = verify(args.directory)
    for problem in problems:
        print(f"bundle: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"bundle: {args.directory}: {SUMS}, SBOMs and file list verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
