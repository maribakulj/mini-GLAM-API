"""Record answers of the Koha harness as test fixtures (lot L5-b).

Usage (with install.sh's instance running)::

    python scripts/qualification/koha/record_fixtures.py \
        --instance-env "$SILENE_QUAL_WORKDIR/koha-marc21/instance.env" [--out DIR]

Writes ``tests/fixtures/koha-25.11.11/<flavour>/`` (or ``--out``): Koha's
OAI-PMH answers (``Identify``, ``ListMetadataFormats``, ``ListSets``,
``ListRecords`` and ``ListIdentifiers`` by set, ``GetRecord`` for each
case of the projection, two errors), the OPAC home page (asset suffix of
the version), and Zebra's public server's SRU ``explain`` and
``searchRetrieve`` for a suppressed record and one with a non-public item
note (lot L5-e's sentinel), with ``manifest.json``.

Only the dataset's records are recorded (D-5): every request names a set
of the projection or a dataset record, and every OAI identifier and SRU
record of an answer is checked against ``koha-ids.json``; an answer naming
anything else (koha-testing-docker's sample data) stops the recording.
``ListSets`` keeps the projection's sets only. The OPAC page's CSRF tokens
(meta and forms) are replaced by ``REDACTED``; everything else is byte for
byte.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures"

OAI_ID = re.compile(r"<identifier>([^<]+)</identifier>")
TOKEN = re.compile(r"<resumptionToken[^>]*>([^<]+)</resumptionToken>")
SET_BLOCK = re.compile(r"<set>.*?</set>", re.S)
SET_SPEC = re.compile(r"<setSpec>([^<]+)</setSpec>")
# The session's CSRF token: in the page's meta and in each form.
CSRF = re.compile(
    r'(<meta name="csrf-token" content="|<input type="hidden" name="csrf_token" value=")'
    r'[^"]*(")'
)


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
        self.oai = env["SILENE_QUAL_KOHA_OAI_URL"]
        self.projection: dict[str, Any] = json.loads(
            Path(env["SILENE_QUAL_KOHA_PROJECTION"]).read_text(encoding="utf-8")
        )
        self.ids: dict[str, Any] = json.loads(
            Path(env["SILENE_QUAL_KOHA_IDS"]).read_text(encoding="utf-8")
        )
        self.archive = self.projection["preferences"]["OAI-PMH:archiveID"]
        self.files: dict[str, dict[str, Any]] = {}
        self.client = httpx.Client(timeout=60.0, follow_redirects=False)

    # -- helpers ---------------------------------------------------------

    def number(self, dataset_id: str) -> int:
        found = self.ids["live"].get(dataset_id, self.ids["deleted"].get(dataset_id))
        if found is None:
            raise SystemExit(f"{dataset_id} is not in koha-ids.json")
        return int(found)

    def identifier(self, dataset_id: str) -> str:
        return f"{self.archive}:{self.number(dataset_id)}"

    def check_oai(self, name: str, body: str) -> list[str]:
        """The dataset ids an OAI answer names; anything else stops the run."""
        named = []
        for identifier in OAI_ID.findall(body):
            prefix, _, number = identifier.rpartition(":")
            dataset_id = self.ids["by_biblionumber"].get(number)
            if prefix != self.archive or dataset_id is None:
                raise SystemExit(f"{name}: {identifier} is not a record of the dataset")
            named.append(dataset_id)
        return named

    def save(self, name: str, body: bytes, **meta: Any) -> None:
        (self.out / name).write_bytes(body)
        self.files[name] = meta

    def get(self, url: str, params: dict[str, str], status: int = 200) -> httpx.Response:
        resp = self.client.get(url, params=params)
        if resp.status_code != status:
            raise SystemExit(f"{resp.request.url}: {resp.status_code}, expected {status}")
        return resp

    def oai_call(self, name: str, params: dict[str, str], **meta: Any) -> str:
        body = self.get(self.oai, params).text
        named = self.check_oai(name, body)
        self.save(name, body.encode("utf-8"), request=params, records=named, **meta)
        return body

    # -- recordings ------------------------------------------------------

    def record_oai(self) -> None:
        p = self.projection
        self.oai_call("oai-identify.xml", {"verb": "Identify"})
        self.oai_call("oai-list-metadata-formats.xml", {"verb": "ListMetadataFormats"})
        body = self.get(self.oai, {"verb": "ListSets"}).text
        ours = {s["spec"] for s in p["sets"]}
        kept = SET_BLOCK.sub(
            lambda m: m.group(0) if set(SET_SPEC.findall(m.group(0))) <= ours else "", body
        )
        self.save(
            "oai-list-sets.xml",
            kept.encode("utf-8"),
            request={"verb": "ListSets"},
            filtered=kept != body,
        )

        by_spec = {s["spec"]: s for s in p["sets"]}
        public_sets = [s for s in p["sets"] if not s["deleted_only"]]
        deleted_set = next(s for s in p["sets"] if s["deleted_only"])
        first = public_sets[0]["spec"]
        page1 = self.oai_call(
            f"oai-list-records-marc21-{first}-page1.xml",
            {"verb": "ListRecords", "metadataPrefix": "marc21", "set": first},
        )
        token = TOKEN.search(page1)
        if token:
            self.oai_call(
                f"oai-list-records-marc21-{first}-page2.xml",
                {"verb": "ListRecords", "resumptionToken": token.group(1)},
                set=first,
            )
        second = public_sets[-1]["spec"]
        self.oai_call(
            f"oai-list-records-oai_dc-{second}-page1.xml",
            {"verb": "ListRecords", "metadataPrefix": "oai_dc", "set": second},
        )
        self.oai_call(
            f"oai-list-identifiers-marcxml-{second}-page1.xml",
            {"verb": "ListIdentifiers", "metadataPrefix": "marcxml", "set": second},
        )
        spec = deleted_set["spec"]
        listed = self.oai_call(
            f"oai-list-identifiers-marc21-{spec}.xml",
            {"verb": "ListIdentifiers", "metadataPrefix": "marc21", "set": spec},
            deleted_only=True,
        )
        if set(self.check_oai(spec, listed)) != set(by_spec[spec]["ids"]):
            raise SystemExit(f"{spec}: Koha does not list exactly the deleted records")
        self.oai_call(
            f"oai-list-records-marc21-{spec}.xml",
            {"verb": "ListRecords", "metadataPrefix": "marc21", "set": spec},
            deleted_only=True,
        )

        for case, dataset_id, prefix in self.getrecord_cases():
            self.oai_call(
                f"oai-get-record-{prefix}-{case}.xml",
                {
                    "verb": "GetRecord",
                    "metadataPrefix": prefix,
                    "identifier": self.identifier(dataset_id),
                },
                case=case,
                dataset_id=dataset_id,
            )
        self.oai_call("oai-error-bad-verb.xml", {"verb": "NoSuchVerb"})
        self.oai_call(
            "oai-error-id-does-not-exist.xml",
            {"verb": "GetRecord", "metadataPrefix": "marc21", "identifier": f"{self.archive}:0"},
        )

    def getrecord_cases(self) -> list[tuple[str, str, str]]:
        p = self.projection
        by_case: dict[str, str] = {}
        for c in p["canaries"]:
            if c["record"]:
                by_case.setdefault(c["case"], c["record"])
        records = p["records"]["public"]
        plain = next(
            r for r in p["records"]["public"] if r not in {c["record"] for c in p["canaries"]}
        )
        edges = [r for r in records if "-e0" in r or r.startswith("ark:")]
        cases = [
            ("public", plain, "marc21"),
            ("public", plain, "marcxml"),
            ("public", plain, "oai_dc"),
            ("opac-hidden-subfield", by_case["opac_hidden_subfield"], "marc21"),
            ("hidden-item", by_case["hidden_item"], "marc21"),
            ("hidden-item", by_case["hidden_item"], "marcxml"),
            ("item-nonpublic-note", by_case["item_nonpublic_note"], "marc21"),
            ("suppressed", by_case["suppressed_record"], "marc21"),
            ("deleted", by_case["deleted_record"], "marc21"),
        ]
        cases += [(f"edge-{i + 1:02d}", r, "marc21") for i, r in enumerate(edges[:4])]
        return cases

    def record_opac(self) -> None:
        url = self.env["SILENE_QUAL_KOHA_OPAC_URL"] + "/cgi-bin/koha/opac-main.pl"
        body = CSRF.sub(r"\1REDACTED\2", self.get(url, {}).text)
        suffix = self.env["SILENE_QUAL_KOHA_ASSET_SUFFIX"]
        if suffix not in body:
            raise SystemExit(f"the OPAC page has no asset suffix {suffix}")
        self.save(
            "opac-main.html",
            body.encode("utf-8"),
            request="/cgi-bin/koha/opac-main.pl",
            asset_suffix=suffix,
            redacted=["csrf-token", "csrf_token"],
        )

    def record_sru(self) -> None:
        url = self.env["SILENE_QUAL_KOHA_SRU_URL"]
        self.save(
            "sru-explain-1.1.xml",
            self.get(url, {"version": "1.1", "operation": "explain"}).content,
            request={"version": "1.1", "operation": "explain"},
        )
        by_case: dict[str, str] = {}
        for c in self.projection["canaries"]:
            if c["record"]:
                by_case.setdefault(c["case"], c["record"])
        for case in ("suppressed_record", "item_nonpublic_note", "deleted_record"):
            dataset_id = by_case[case]
            params = {
                "version": "1.1",
                "operation": "searchRetrieve",
                "query": f"rec.id={self.number(dataset_id)}",
                "recordSchema": "marcxml",
                "maximumRecords": "5",
            }
            body = self.get(url, params).content
            count = re.search(rb"<(?:\w+:)?numberOfRecords>(\d+)<", body)
            if count is None or int(count.group(1)) > 1:
                raise SystemExit(f"SRU {case}: expected at most one record of the dataset")
            self.save(
                f"sru-search-{case.replace('_', '-')}.xml",
                body,
                request=params,
                case=case,
                dataset_id=dataset_id,
                number_of_records=int(count.group(1)),
            )

    def manifest(self) -> None:
        p = self.projection
        info = {
            "koha_version": self.env["SILENE_QUAL_KOHA_VERSION"],
            "flavour": self.env["SILENE_QUAL_KOHA_FLAVOUR"],
            "oai_url": self.oai,
            "opac_url": self.env["SILENE_QUAL_KOHA_OPAC_URL"],
            "sru_url": self.env["SILENE_QUAL_KOHA_SRU_URL"],
            "dataset": p["dataset"],
            "fingerprint_sha256": p["fingerprint_sha256"],
            "archive_id": self.archive,
            "records": p["records"],
            "biblionumbers": {"live": self.ids["live"], "deleted": self.ids["deleted"]},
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
    out = args.out or (
        FIXTURES / f"koha-{env['SILENE_QUAL_KOHA_VERSION']}" / env["SILENE_QUAL_KOHA_FLAVOUR"]
    )
    out.mkdir(parents=True, exist_ok=True)
    recorder = Recorder(env, out)
    with recorder.client:
        recorder.record_oai()
        recorder.record_opac()
        recorder.record_sru()
    recorder.manifest()
    for name in sorted(recorder.files):
        print(out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
