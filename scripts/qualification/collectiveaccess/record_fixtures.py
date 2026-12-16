"""Record answers of the CollectiveAccess harness as test fixtures (lot L5-h).

Usage (with ``ca.sh install``'s instance running, before any change)::

    python scripts/qualification/collectiveaccess/record_fixtures.py \
        --instance-env "$SILENE_QUAL_WORKDIR/collectiveaccess/instance.env" [--out DIR]

Writes ``tests/fixtures/collectiveaccess-2.0.12/`` (or ``--out``):

* the answers of CollectiveAccess's OAI-PMH provider (``Identify``,
  ``ListMetadataFormats``, ``ListSets``, two pages of ``ListRecords``, one
  of ``ListIdentifiers``, ``GetRecord`` for each case of the projection,
  two errors);
* the answers of its GraphQL services to the documents of
  :mod:`app.sync.collectiveaccess`, as the dedicated account: ``Status``,
  a first page of ``search`` with the filter, and ``find`` on chosen
  objects (a relation to a private object, a restricted representation, a
  private collection, a private object) with the filter and without it
  (what a server that ignored ``checkAccess`` would send);

with ``manifest.json``. The ``login`` answer holds a token: it is never
recorded.

Only the dataset's records are recorded (D-5): every object, collection
and representation an answer names is checked against ``ca-ids.json``; an
answer naming anything else stops the recording. Answers are kept byte for
byte.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT))

from app.sync.collectiveaccess import (  # noqa: E402
    BUNDLES,
    LOGIN,
    OBJECTS,
    OBJECTS_BY_ID,
    SERVICE_PATH,
    STATUS,
)

OAI_ID = re.compile(r"<identifier>([^<]+)</identifier>")
TOKEN = re.compile(r"<resumptionToken[^>]*>([^<]+)</resumptionToken>")
NAMESPACE = "qualification.silene.example"


def read_env(path: Path) -> dict[str, str]:
    env = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            env[key.strip()] = value.strip()
    return env


class Recorder:
    def __init__(self, env: dict[str, str], out: Path) -> None:
        self.env = env
        self.out = out
        self.base = env["SILENE_QUAL_CA_URL"]
        self.oai = env["SILENE_QUAL_CA_OAI_URL"]
        self.projection: dict[str, Any] = json.loads(
            Path(env["SILENE_QUAL_CA_PROJECTION"]).read_text(encoding="utf-8")
        )
        self.ids: dict[str, Any] = json.loads(
            Path(env["SILENE_QUAL_CA_IDS"]).read_text(encoding="utf-8")
        )
        self.objects: dict[str, int] = self.ids["objects"]
        self.by_object_id = {str(v): k for k, v in self.objects.items()}
        self.collection_ids = {str(v) for v in self.ids["collections"].values()}
        self.representation_ids = {str(v) for v in self.ids["representations"].values()}
        self.files: dict[str, dict[str, Any]] = {}
        self.client = httpx.Client(timeout=60.0, follow_redirects=False)
        self.jwt: str | None = None

    # -- helpers ---------------------------------------------------------

    def identifier(self, dataset_id: str) -> str:
        found = self.objects.get(dataset_id)
        if found is None:
            raise SystemExit(f"{dataset_id} is not in ca-ids.json")
        return f"oai:{NAMESPACE}:{found}"

    def save(self, name: str, body: bytes, **meta: Any) -> None:
        (self.out / name).write_bytes(body)
        self.files[name] = meta

    # -- OAI-PMH ---------------------------------------------------------

    def check_oai(self, name: str, body: str) -> list[str]:
        """The dataset ids an OAI answer names; anything else stops the run."""
        named = []
        prefix = f"oai:{NAMESPACE}:"
        for identifier in OAI_ID.findall(body):
            local = identifier.removeprefix(prefix)
            dataset_id = self.by_object_id.get(local) if identifier != local else None
            if dataset_id is None:
                raise SystemExit(f"{name}: {identifier} is not a record of the dataset")
            named.append(dataset_id)
        return named

    def oai_call(self, name: str, params: dict[str, str], **meta: Any) -> str:
        resp = self.client.get(self.oai, params=params)
        if resp.status_code != 200:
            raise SystemExit(f"{resp.request.url}: {resp.status_code}, expected 200")
        body = resp.text
        named = self.check_oai(name, body)
        self.save(name, resp.content, request=params, records=named, **meta)
        return body

    def record_oai(self) -> None:
        self.oai_call("oai-identify.xml", {"verb": "Identify"})
        self.oai_call("oai-list-metadata-formats.xml", {"verb": "ListMetadataFormats"})
        self.oai_call("oai-list-sets.xml", {"verb": "ListSets"})
        page1 = self.oai_call(
            "oai-list-records-oai_dc-page1.xml",
            {"verb": "ListRecords", "metadataPrefix": "oai_dc"},
        )
        token = TOKEN.search(page1)
        if token is None:
            raise SystemExit("ListRecords: the repository fits on one page")
        self.oai_call(
            "oai-list-records-oai_dc-page2.xml",
            {"verb": "ListRecords", "resumptionToken": token.group(1)},
        )
        self.oai_call(
            "oai-list-identifiers-oai_dc-page1.xml",
            {"verb": "ListIdentifiers", "metadataPrefix": "oai_dc"},
        )
        for case, dataset_id in self.cases():
            self.oai_call(
                f"oai-get-record-oai_dc-{case}.xml",
                {
                    "verb": "GetRecord",
                    "metadataPrefix": "oai_dc",
                    "identifier": self.identifier(dataset_id),
                },
                case=case,
                dataset_id=dataset_id,
            )
        self.oai_call("oai-error-bad-verb.xml", {"verb": "NoSuchVerb"})
        self.oai_call(
            "oai-error-id-does-not-exist.xml",
            {
                "verb": "GetRecord",
                "metadataPrefix": "oai_dc",
                "identifier": f"oai:{NAMESPACE}:0",
            },
        )

    # -- GraphQL ---------------------------------------------------------

    def post(self, service: str, document: str, variables: dict[str, Any]) -> httpx.Response:
        headers = {"Accept": "application/json"}
        if self.jwt:
            headers["Authorization"] = f"Bearer {self.jwt}"
        return self.client.post(
            f"{self.base}{SERVICE_PATH}/{service}",
            json={"query": document, "variables": variables},
            headers=headers,
        )

    def login(self) -> None:
        password = Path(self.env["SILENE_QUAL_CA_PASSWORD_FILE"]).read_text(encoding="utf-8")
        resp = self.post(
            "Auth",
            LOGIN,
            {"username": self.env["SILENE_QUAL_CA_USER"], "password": password.strip()},
        )
        jwt = (resp.json().get("data") or {}).get("login", {}).get("jwt")
        if not isinstance(jwt, str) or not jwt:
            raise SystemExit("Auth: the dedicated account was refused")
        self.jwt = jwt

    def check_graphql(self, name: str, answer: dict[str, Any]) -> list[str]:
        """The dataset ids an answer names; any other object, collection or representation stops."""
        if answer.get("ok") is not True:
            raise SystemExit(f"{name}: CollectiveAccess refused the request")
        named: list[str] = []
        for block in (answer.get("data") or {}).values():
            for row in (block or {}).get("result") or []:
                for bundle in row.get("bundles") or []:
                    code = bundle["code"]
                    values = [str(v["value"]) for v in bundle.get("values") or []]
                    if code.endswith("object_id"):
                        known = set(self.by_object_id)
                    elif code.endswith("collection_id"):
                        known = self.collection_ids
                    elif code.endswith("representation_id"):
                        known = self.representation_ids
                    else:
                        continue
                    for value in values:
                        if value not in known:
                            raise SystemExit(f"{name}: {code} {value} is not of the dataset")
                named.append(self.by_object_id[str(row["id"])])
        return named

    def graphql_call(
        self, name: str, service: str, document: str, variables: dict[str, Any], **meta: Any
    ) -> dict[str, Any]:
        resp = self.post(service, document, variables)
        answer: dict[str, Any] = resp.json()
        named = self.check_graphql(name, answer)
        self.save(
            name,
            resp.content,
            service=service,
            variables=variables,
            status=resp.status_code,
            records=named,
            **meta,
        )
        return answer

    def record_graphql(self) -> None:
        self.login()
        self.graphql_call("graphql-status.json", "Status", STATUS, {})
        public = self.projection["public_codes"]
        self.graphql_call(
            "graphql-search-page1.json",
            "Search",
            OBJECTS,
            {"access": public, "bundles": list(BUNDLES), "start": 0, "limit": 5},
        )
        for case, dataset_id in self.cases():
            ids = [str(self.objects[dataset_id])]
            for checked, access in (("checked", public), ("unchecked", None)):
                self.graphql_call(
                    f"graphql-find-{case}-{checked}.json",
                    "Search",
                    OBJECTS_BY_ID,
                    {"access": access, "bundles": list(BUNDLES), "ids": ids},
                    case=case,
                    dataset_id=dataset_id,
                )

    # -- cases -----------------------------------------------------------

    def cases(self) -> list[tuple[str, str]]:
        objects = self.projection["objects"]
        access = {o["idno"]: o["access"] for o in objects}
        public = [o for o in objects if o["access"] == 1]
        private_collections = {
            c["idno"] for c in self.projection["collections"] if c["access"] != 1
        }
        marked = {c["record"] for c in self.projection["canaries"]}

        def first(test: Any) -> str:
            return str(next(o["idno"] for o in public if test(o)))

        return [
            ("public", first(lambda o: o["idno"] not in marked and o["collections"])),
            ("private-relation", first(lambda o: any(access[r] != 1 for r in o["related"]))),
            (
                "restricted-representation",
                first(lambda o: any(r["access"] != 1 for r in o["representations"])),
            ),
            (
                "private-collection",
                first(lambda o: set(o["collections"]) & private_collections),
            ),
            ("private", self.projection["cases"]["private"][0]),
            ("restricted", self.projection["cases"]["restricted"][0]),
        ]

    def manifest(self) -> None:
        p = self.projection
        info = {
            "ca_version": self.env["SILENE_QUAL_CA_VERSION"],
            "base_url": self.base,
            "oai_url": self.oai,
            "dataset": p["dataset"],
            "fingerprint_sha256": p["fingerprint_sha256"],
            "public_codes": p["public_codes"],
            "identifier_prefix": f"oai:{NAMESPACE}:",
            "cases": p["cases"],
            "objects": dict(sorted(self.objects.items())),
            "files": dict(sorted(self.files.items())),
        }
        (self.out / "manifest.json").write_text(
            json.dumps(info, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--instance-env", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    env = read_env(args.instance_env)
    out = args.out or FIXTURES / f"collectiveaccess-{env['SILENE_QUAL_CA_VERSION']}"
    out.mkdir(parents=True, exist_ok=True)
    recorder = Recorder(env, out)
    with recorder.client:
        recorder.record_oai()
        recorder.record_graphql()
    recorder.manifest()
    for name in sorted(recorder.files):
        print(out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
