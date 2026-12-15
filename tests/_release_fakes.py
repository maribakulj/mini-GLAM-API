"""Stand-ins for gh, cosign, skopeo, docker and sleep (release scripts, lot L7-e).

The release scripts talk to GitHub, Sigstore and registries; the tests put
these fakes first on ``PATH`` instead. Every call is appended to
``calls.log`` (one JSON list of arguments per line) in the state
directory, so a test can check what was called, with what and in which
order.

``gh`` serves:

- static answers from ``routes.json`` (``{"GET <endpoint>": {"status": 200,
  "body": ...}}``), e.g. the ``release`` environment as GitHub's REST API
  describes it (``tests/fixtures/github``);
- a small releases API kept in ``releases.json`` and ``assets/``: list,
  by tag (published only, like GitHub), by id, create, upload to
  ``uploads.github.com``, list and download assets, edit, delete.

Unknown endpoints answer ``HTTP 404`` as gh reports it.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

FAKE_GH = r"""
import json, os, re, sys
from pathlib import Path

state = Path(os.environ["FAKE_STATE"])
with open(state / "calls.log", "a") as log:
    log.write(json.dumps(["gh", *sys.argv[1:]]) + "\n")

def fail(status, message):
    sys.stderr.write(f"gh: {message} (HTTP {status})\n")
    sys.exit(1)

args = sys.argv[1:]
if not args or args[0] != "api":
    fail(400, "only `gh api` is faked")
method, endpoint, fields, headers, source = "GET", None, {}, [], None
i = 1
while i < len(args):
    arg = args[i]
    if arg == "-X":
        method = args[i + 1]; i += 2
    elif arg in ("-f", "-F"):
        key, _, value = args[i + 1].partition("=")
        if arg == "-F":
            if value.startswith("@"):
                value = Path(value[1:]).read_text()
            elif value in ("true", "false"):
                value = value == "true"
        fields[key] = value; i += 2
    elif arg == "-H":
        headers.append(args[i + 1]); i += 2
    elif arg == "--input":
        source = args[i + 1]; i += 2
    elif arg == "--paginate":
        i += 1
    elif arg.startswith("-"):
        fail(400, f"unexpected option {arg}")
    else:
        endpoint = arg; i += 1

routes_file = state / "routes.json"
routes = json.loads(routes_file.read_text()) if routes_file.exists() else {}
route = routes.get(f"{method} {endpoint}")
if route is not None:
    if route["status"] != 200:
        fail(route["status"], route.get("message", "error"))
    print(json.dumps(route["body"]))
    sys.exit(0)

releases_file = state / "releases.json"
releases = json.loads(releases_file.read_text()) if releases_file.exists() else []
assets_dir = state / "assets"
assets_dir.mkdir(exist_ok=True)

def save():
    releases_file.write_text(json.dumps(releases))

def find(release_id):
    for release in releases:
        if release["id"] == int(release_id):
            return release
    fail(404, "Not Found")

def public(release):
    return {k: v for k, v in release.items()}

def next_id():
    counter = state / "next_id"
    value = int(counter.read_text()) if counter.exists() else 1000
    counter.write_text(str(value + 1))
    return value

m = re.fullmatch(r"(?:https://uploads\.github\.com/)?repos/([^/]+/[^/]+)/releases(.*)", endpoint or "")
if not m:
    fail(404, "Not Found")
rest = m.group(2)
if method == "GET" and rest == "?per_page=100":
    print(json.dumps([public(r) for r in releases]))
elif method == "GET" and rest.startswith("/tags/"):
    tag = rest[len("/tags/"):]
    found = [r for r in releases if r["tag_name"] == tag and not r["draft"]]
    if not found:
        fail(404, "Not Found")
    print(json.dumps(public(found[0])))
elif method == "GET" and re.fullmatch(r"/\d+", rest):
    print(json.dumps(public(find(rest[1:]))))
elif method == "GET" and re.fullmatch(r"/\d+/assets\?per_page=100", rest):
    print(json.dumps(find(rest[1:].split("/")[0])["assets"]))
elif method == "GET" and re.fullmatch(r"/assets/\d+", rest):
    if "Accept: application/octet-stream" not in headers:
        fail(400, "asset metadata is not faked")
    sys.stdout.buffer.write((assets_dir / rest.split("/")[-1]).read_bytes())
elif method == "POST" and rest == "":
    release = {"id": next_id(), "tag_name": fields["tag_name"], "name": fields.get("name"),
               "body": fields.get("body"), "draft": fields.get("draft", False),
               "prerelease": fields.get("prerelease", False),
               "make_latest": fields.get("make_latest"), "assets": []}
    releases.append(release); save()
    print(json.dumps(release))
elif method == "POST" and re.fullmatch(r"/\d+/assets\?name=.+", rest):
    release = find(rest[1:].split("/")[0])
    name = rest.split("?name=", 1)[1]
    if "Content-Type: application/octet-stream" not in headers:
        fail(400, "no content type")
    asset_id = next_id()
    data = Path(source).read_bytes()
    if os.environ.get("FAKE_GH_CORRUPT") == name:
        data += b"corrupted in transit"
    if os.environ.get("FAKE_GH_DROP") == name:
        print(json.dumps({"id": asset_id, "name": name})); sys.exit(0)
    (assets_dir / str(asset_id)).write_bytes(data)
    release["assets"].append({"id": asset_id, "name": name, "state": "uploaded"})
    save()
    print(json.dumps({"id": asset_id, "name": name}))
elif method == "PATCH" and re.fullmatch(r"/\d+", rest):
    release = find(rest[1:])
    release.update(fields); save()
    print(json.dumps(public(release)))
elif method == "DELETE" and re.fullmatch(r"/\d+", rest):
    release = find(rest[1:])
    releases.remove(release); save()
else:
    fail(404, "Not Found")
"""

FAKE_COSIGN = r"""
import json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
with open(state / "calls.log", "a") as log:
    log.write(json.dumps(["cosign", *sys.argv[1:]]) + "\n")
sys.exit(int(os.environ.get("FAKE_COSIGN_EXIT", "0")))
"""

FAKE_SKOPEO = r"""
import json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
with open(state / "calls.log", "a") as log:
    log.write(json.dumps(["skopeo", *sys.argv[1:]]) + "\n")
error = os.environ.get("FAKE_SKOPEO_ERROR")
if error:
    sys.stderr.write(error + "\n")
    sys.exit(1)
sys.stdout.buffer.write(Path(os.environ["FAKE_SKOPEO_MANIFEST"]).read_bytes())
"""

FAKE_DOCKER = r"""
import json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
with open(state / "calls.log", "a") as log:
    log.write(json.dumps(["docker", *sys.argv[1:]]) + "\n")
args = sys.argv[1:]
if args[:1] == ["pull"]:
    sys.exit(0 if os.environ.get("FAKE_DOCKER_PULL") == "ok" else 1)
if args[:2] == ["image", "inspect"]:
    pulled = any(json.loads(line)[1:2] == ["pull"] for line in open(state / "calls.log"))
    if not pulled:
        sys.exit(1)
    if "--format" in args:
        print(os.environ.get("FAKE_DOCKER_REPO_DIGEST", ""))
    sys.exit(0)
if args[:1] == ["run"]:
    sys.exit(1)  # the backend never starts: the tests stop before it
sys.exit(0)
"""

FAKE_SLEEP = r"""
import json, os, sys
from pathlib import Path
state = Path(os.environ["FAKE_STATE"])
with open(state / "calls.log", "a") as log:
    log.write(json.dumps(["sleep", *sys.argv[1:]]) + "\n")
"""


class Fakes:
    """A ``bin`` directory of fakes and their state directory."""

    def __init__(self, root: Path) -> None:
        self.bin = root / "bin"
        self.state = root / "state"
        self.bin.mkdir(parents=True)
        self.state.mkdir(parents=True)
        for name, source in (
            ("gh", FAKE_GH),
            ("cosign", FAKE_COSIGN),
            ("skopeo", FAKE_SKOPEO),
            ("docker", FAKE_DOCKER),
            ("sleep", FAKE_SLEEP),
        ):
            path = self.bin / name
            path.write_text(f"#!{sys.executable} -I\n{source}")
            path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def env(self, **extra: str) -> dict[str, str]:
        variables = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("GITHUB_", "GH_", "SIGNPATH_", "FAKE_"))
            and key not in {"DRY_RUN", "MACOS_SIGNING", "PREVIOUS_IMAGE", "PREVIOUS_IDENTITY"}
        }
        return {
            **variables,
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "FAKE_STATE": str(self.state),
            **extra,
        }

    def route(self, method: str, endpoint: str, body: Any = None, status: int = 200) -> None:
        path = self.state / "routes.json"
        routes = json.loads(path.read_text()) if path.exists() else {}
        routes[f"{method} {endpoint}"] = {"status": status, "body": body, "message": "Not Found"}
        path.write_text(json.dumps(routes))

    def releases(self) -> list[dict[str, Any]]:
        path = self.state / "releases.json"
        return json.loads(path.read_text()) if path.exists() else []

    def set_releases(self, releases: list[dict[str, Any]]) -> None:
        (self.state / "releases.json").write_text(json.dumps(releases))

    def add_asset(self, release_id: int, name: str, data: bytes) -> None:
        releases = self.releases()
        counter = self.state / "next_id"
        asset_id = int(counter.read_text()) if counter.exists() else 1000
        counter.write_text(str(asset_id + 1))
        (self.state / "assets").mkdir(exist_ok=True)
        (self.state / "assets" / str(asset_id)).write_bytes(data)
        for release in releases:
            if release["id"] == release_id:
                release["assets"].append({"id": asset_id, "name": name, "state": "uploaded"})
        self.set_releases(releases)

    def calls(self, tool: str | None = None) -> list[list[str]]:
        path = self.state / "calls.log"
        if not path.exists():
            return []
        calls = [json.loads(line) for line in path.read_text().splitlines()]
        return [c for c in calls if tool is None or c[0] == tool]
