"""Record answers of the Zebra SRU harness as test fixtures (lot L5-a).

Usage (with install.sh's instance running)::

    python scripts/qualification/sru_zebra/record_fixtures.py \
        --url http://127.0.0.1:8210/public --bare-url http://127.0.0.1:8211/public

Writes ``tests/fixtures/sru/zebra-2.2.7/`` (explain, a few pages, the
diagnostics the client maps) and the detection corpus entries: the real
explain (positive), the empty explain of a server without an explain
record and YAZ's HTML 404 page, which a search of an unknown database
gets (negatives). Every record is one of
``silene-synthetic-v1`` (CC0): nothing else is recorded.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures"


def _get(client: httpx.Client, url: str, params: dict[str, str], status: int = 200) -> bytes:
    resp = client.get(url, params=params)
    if resp.status_code != status:
        raise SystemExit(f"{resp.request.url}: {resp.status_code}, expected {status}")
    return resp.content


def _search(version: str, query: str, **extra: str) -> dict[str, str]:
    return {
        "operation": "searchRetrieve",
        "version": version,
        "query": query,
        "recordPacking": "xml",
        **extra,
    }


def record(url: str, bare_url: str) -> list[Path]:
    out = FIXTURES / "sru" / "zebra-2.2.7"
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    parts = urlsplit(url)
    unknown_db = urlunsplit((parts.scheme, parts.netloc, "/no-such-database", "", ""))
    every = "cql.allRecords = 1"
    answers: dict[str, tuple[str, dict[str, str], int]] = {
        "explain-1.2.xml": (url, {"operation": "explain", "version": "1.2"}, 200),
        "explain-1.1.xml": (url, {"operation": "explain", "version": "1.1"}, 200),
        "explain-without-version.xml": (url, {"operation": "explain"}, 200),
        "search-marcxml-1.2.xml": (
            url,
            _search("1.2", every, startRecord="1", maximumRecords="3", recordSchema="marcxml"),
            200,
        ),
        "search-dc-1.1.xml": (
            url,
            _search("1.1", every, startRecord="4", maximumRecords="3", recordSchema="dc"),
            200,
        ),
        "search-count-1.2.xml": (url, _search("1.2", every, maximumRecords="0"), 200),
        "search-id-1.2.xml": (
            url,
            _search(
                "1.2", 'rec.id == "silene-v1-0007"', maximumRecords="2", recordSchema="marcxml"
            ),
            200,
        ),
        "diagnostic-unknown-schema.xml": (
            url,
            _search("1.2", every, maximumRecords="1", recordSchema="mods"),
            200,
        ),
        "diagnostic-unsupported-index.xml": (
            url,
            _search("1.2", 'dc.nosuchindex = "x"', maximumRecords="1"),
            200,
        ),
        "diagnostic-out-of-range.xml": (
            url,
            _search("1.2", every, startRecord="9999", maximumRecords="1"),
            200,
        ),
        "diagnostic-syntax.xml": (
            url,
            _search("1.2", "cql.allRecords = ", maximumRecords="1"),
            200,
        ),
        "search-exact-1.1-finds-nothing.xml": (
            url,
            _search("1.1", 'rec.id exact "silene-v1-0007"', maximumRecords="1"),
            200,
        ),
    }
    with httpx.Client(timeout=10.0, follow_redirects=False) as client:
        for name, (target, params, status) in answers.items():
            path = out / name
            path.write_bytes(_get(client, target, params, status))
            written.append(path)
        detection = FIXTURES / "detection"
        positive = detection / "sru-zebra-2.2.7-explain.xml"
        positive.write_bytes(_get(client, url, {"operation": "explain", "version": "1.2"}))
        empty = detection / "negative" / "sru-zebra-empty-explain.xml"
        empty.write_bytes(_get(client, bare_url, {"operation": "explain", "version": "1.2"}))
        not_found = detection / "negative" / "yaz-404.html"
        not_found.write_bytes(
            _get(client, unknown_db, _search("1.2", every, maximumRecords="1"), status=404)
        )
        written += [positive, empty, not_found]
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--url", required=True, help="the `public` database of the harness")
    parser.add_argument("--bare-url", required=True, help="the listener without an explain")
    args = parser.parse_args(argv)
    for path in record(args.url, args.bare_url):
        print(path.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
