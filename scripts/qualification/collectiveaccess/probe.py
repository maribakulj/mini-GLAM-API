"""What the dedicated account may do on CollectiveAccess, and which version it can read.

Lot L5-h (decisions I-45, I-43). Run by ``ca.sh install`` once the
instance is populated, never by Silene::

    python scripts/qualification/collectiveaccess/probe.py \
        --base-url URL --user USER --password-file FILE \
        --admin-user ADMIN --admin-password-file FILE --version 2.0.12 --out DIR

Writes two facts for the preflight and the report:

``DIR/write-points.json``
    The dedicated account (role ``silene_reader``: GraphQL services and
    search only), logged in through GraphQL ``Auth``, tries each write
    point decision I-45 names, on CollectiveAccess 2.0.12's GraphQL
    services:

    * ``Edit`` (``/service.php/Edit``): ``add`` creates the probe object
      ``silene-write-probe`` (never a dataset object), then ``edit``
      changes its access code;
    * ``MetadataImport``: the GraphQL import service of 2.0.12
      (``/service.php/DataImport``) is asked for its mutations;
    * ``Config`` (``/service.php/Configuration``): ``configurationFile``
      reads ``app.conf``.

    Each is ``refused`` or ``accepted``, with CollectiveAccess's answer;
    the administrator asked the same is the control (a point that refuses
    everyone is not closed by the role).
    The harness then removes the probe object for good (``mutate.php
    purge``). A read-only role is proven only if every write point is
    refused.

``DIR/version-search.json``
    Every place the dedicated account (or anyone, anonymously) could read
    the installed version at the same origin: GraphQL ``Status.info``,
    the OAI-PMH ``Identify`` of CollectiveAccess's provider, the health
    check ``/hc/`` without its key, and the static ``/README.md`` of the
    installation. Each is recorded with what it gave; the conclusion says
    whether the exact version is readable through the profile's
    interface (GraphQL) by the dedicated account (I-43).

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import re
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PROBE_IDNO = "silene-write-probe"
AUTH = (
    "query Login($username: String, $password: String) "
    "{ login(username: $username, password: $password) { jwt refresh } }"
)
EDIT_ADD = (
    'mutation Probe($idno: String) { add(table: "ca_objects", type: "document", '
    'idno: $idno, bundles: [{name: "preferred_labels", value: "Silene write probe"}]) '
    "{ id changed errors { code message } } }"
)
EDIT_EDIT = (
    'mutation Probe($idno: String) { edit(table: "ca_objects", idno: $idno, '
    'bundles: [{name: "access", value: "1"}]) { id changed errors { code message } } }'
)
IMPORT_MUTATIONS = "query { __schema { mutationType { fields { name } } } }"
CONFIG_READ = (
    'query { configurationFile(file: "app.conf", key: "app_name") { file values { key value } } }'
)
STATUS_INFO = "query { info { status datetime timezone apiversion } }"
VERSION = re.compile(r"\b2\.\d+\.\d+\b")


def _call(url: str, body: bytes | None, headers: dict[str, str]) -> tuple[int, str]:
    request = urllib.request.Request(url, data=body, headers=headers)  # noqa: S310 - harness URL
    try:
        with urllib.request.urlopen(request, timeout=60) as resp:  # noqa: S310 - harness URL
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def graphql(
    base: str, service: str, query: str, variables: dict[str, Any] | None, jwt: str | None
) -> tuple[int, Any]:
    headers = {"Content-Type": "application/json"}
    if jwt:
        headers["Authorization"] = f"Bearer {jwt}"
    body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    status, text = _call(f"{base}/service.php/{service}", body, headers)
    try:
        return status, json.loads(text)
    except ValueError:
        return status, {"unparsed": text[:500]}


def _ok(answer: Any) -> bool:
    return isinstance(answer, dict) and answer.get("ok") is True


def _messages(answer: Any) -> list[str]:
    if not isinstance(answer, dict):
        return []
    return [str(e.get("message")) for e in answer.get("errors") or [] if isinstance(e, dict)]


def login(base: str, user: str, password: str) -> str:
    status, answer = graphql(base, "Auth", AUTH, {"username": user, "password": password}, None)
    jwt = ((answer.get("data") or {}).get("login") or {}).get("jwt") if _ok(answer) else None
    if not jwt:
        raise SystemExit(f"the dedicated account cannot log in: {status} {answer}")
    return str(jwt)


def write_points(base: str, jwt: str, admin_jwt: str) -> dict[str, Any]:
    """Each write point, for the dedicated account; the administrator as the control.

    A refusal counts only if the administrator, asked the same, is not
    refused: otherwise the point is broken, not closed by the role.
    """
    points: dict[str, Any] = {}

    def edit(query: str, name: str) -> dict[str, Any]:
        status, answer = graphql(base, "Edit", query, {"idno": PROBE_IDNO}, jwt)
        result = ((answer.get("data") or {}).get(name) or {}) if _ok(answer) else {}
        changed = int(result.get("changed") or 0)
        return {
            "http_status": status,
            "outcome": "accepted" if changed > 0 else "refused",
            "changed": changed,
            "errors": _messages(answer) + [str(e) for e in result.get("errors") or []],
        }

    points["Edit"] = {
        "service": "/service.php/Edit",
        "add": edit(EDIT_ADD, "add"),
        "edit": edit(EDIT_EDIT, "edit"),
    }
    accepted = any(points["Edit"][m]["outcome"] == "accepted" for m in ("add", "edit"))
    points["Edit"]["outcome"] = "accepted" if accepted else "refused"

    def mutations(token: str) -> tuple[int, list[str], Any]:
        status, answer = graphql(base, "DataImport", IMPORT_MUTATIONS, None, token)
        data = (answer.get("data") or {}) if _ok(answer) else {}
        found = ((data.get("__schema") or {}).get("mutationType") or {}).get("fields") or []
        return status, [str(f.get("name")) for f in found if isinstance(f, dict)], answer

    status, fields, answer = mutations(jwt)
    admin_status, admin_fields, _admin = mutations(admin_jwt)
    points["MetadataImport"] = {
        "service": "/service.php/DataImport",
        "http_status": status,
        "mutations": fields,
        "outcome": "accepted" if fields else "refused",
        "answer": json.dumps(answer)[:300],
        "control": {"who": "administrator", "http_status": admin_status, "mutations": admin_fields},
        "note": (
            "CollectiveAccess 2.0.12's GraphQL import service declares no mutation, for the "
            "administrator either: nothing can be written through it, whatever the role"
        ),
    }

    status, answer = graphql(base, "Configuration", CONFIG_READ, None, jwt)
    admin_status, admin_answer = graphql(base, "Configuration", CONFIG_READ, None, admin_jwt)
    points["Config"] = {
        "service": "/service.php/Configuration",
        "http_status": status,
        "outcome": "accepted" if _ok(answer) else "refused",
        "errors": _messages(answer),
        "control": {
            "who": "administrator",
            "http_status": admin_status,
            "outcome": "accepted" if _ok(admin_answer) else "refused",
        },
    }
    if points["Config"]["control"]["outcome"] != "accepted":
        raise SystemExit(f"Config refuses the administrator too: {admin_answer}")
    refused = all(points[p]["outcome"] == "refused" for p in ("Edit", "MetadataImport", "Config"))
    return {
        "probe_idno": PROBE_IDNO,
        "points": points,
        "read_only_role_proven": refused,
    }


def version_search(base: str, jwt: str, expected: str) -> dict[str, Any]:
    places: dict[str, Any] = {}
    status, answer = graphql(base, "Status", STATUS_INFO, None, jwt)
    info = (answer.get("data") or {}).get("info") if _ok(answer) else None
    text = json.dumps(info)
    places["graphql_status_info"] = {
        "who": "dedicated account",
        "http_status": status,
        "answer": info,
        "versions": sorted(set(VERSION.findall(text))),
    }
    status, text = _call(f"{base}/service.php/OAI/dc?verb=Identify", None, {})
    places["oai_identify"] = {
        "who": "anonymous",
        "http_status": status,
        "toolkit_version": (re.findall(r"<version>([^<]*)</version>", text) or [None])[0],
        "versions": sorted(set(VERSION.findall(text))),
    }
    status, text = _call(f"{base}/hc/index.php", None, {})
    places["health_check"] = {
        "who": "anonymous",
        "http_status": status,
        "answer": text[:80],
        "versions": sorted(set(VERSION.findall(text))),
    }
    status, text = _call(f"{base}/README.md", None, {})
    first = text.splitlines()[0] if text else ""
    places["readme"] = {
        "who": "anonymous (a static file of the installation)",
        "http_status": status,
        "first_line": first[:120],
        "versions": sorted(set(VERSION.findall(first))),
    }
    by_graphql = expected in places["graphql_status_info"]["versions"]
    return {
        "expected": expected,
        "places": places,
        "exact_version_through_graphql": by_graphql,
        "conclusion": (
            "the dedicated account reads the exact version through GraphQL"
            if by_graphql
            else (
                "no GraphQL answer the dedicated account can read names the installed "
                "version (Status.info gives the API version only); the OAI-PMH toolkit "
                "names the major version only; the health check gives it only with its "
                "secret key; the static README.md names it, but a static file is a string "
                "of a page, removable by any installation, never a proof alone (I-43)"
            )
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--password-file", type=Path, required=True)
    parser.add_argument("--admin-user", required=True)
    parser.add_argument("--admin-password-file", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    base = args.base_url.rstrip("/")
    password = args.password_file.read_text(encoding="utf-8").strip()
    jwt = login(base, args.user, password)
    admin = args.admin_password_file.read_text(encoding="utf-8").strip()
    points = write_points(base, jwt, login(base, args.admin_user, admin))
    (args.out / "write-points.json").write_text(json.dumps(points, indent=2) + "\n", "utf-8")
    version = version_search(base, jwt, args.version)
    (args.out / "version-search.json").write_text(json.dumps(version, indent=2) + "\n", "utf-8")
    print(
        "write points:",
        {p: v["outcome"] for p, v in points["points"].items()},
        "read-only role proven:",
        points["read_only_role_proven"],
    )
    print("exact version through GraphQL:", version["exact_version_through_graphql"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
