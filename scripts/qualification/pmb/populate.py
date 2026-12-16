"""Set up and populate a PMB 8.1 instance through its own forms (lot L5-j0, decision I-47).

Usage (by ``pmb.sh``)::

    python scripts/qualification/pmb/populate.py setup --base-url URL --database DB \
        --projection DIR/projection.json --import-dir DOCROOT/admin/import --out DIR
    python scripts/qualification/pmb/populate.py refresh --out DIR
    python scripts/qualification/pmb/populate.py delete --base-url URL --database DB \
        --notice-id ID [...]

Everything goes through the forms an administrator fills in PMB's
administration, as a browser posts them (session cookie, CSRF token read
from each form), in this order:

1. log in as ``admin`` (the password PMB's installer sets);
2. update the database (Administration > Outils > Mise à jour de la base)
   until PMB says it is current, then open the home page once, which
   applies PMB's minor changes;
3. add the record status "Réservé (jeu synthétique)", hidden at the OPAC
   (Administration > Notices > Statuts);
4. import ``public.mrc`` with the default status, then ``reserved.mrc``
   with the reserved one (Administration > Imports > Notices, function
   ``func_pmb``, UTF-8): each file is put where PMB's form reads a file
   transferred by FTP (``admin/import/unimarc_<database>.fic``);
5. add a multi-criteria set (Administration > Connecteurs > Sets) and give
   it the catalogue's search "Statut de la notice = Sans statut
   particulier" (Catalogue > Recherche multi-critères, then the result's
   "Transférer dans un set" form), then refresh its cache;
6. add the outgoing OAI connector's source (Administration > Connecteurs >
   Connecteurs sortants > OAI): repository name, administrator address,
   repository identifier, the set, 50 records per page, records cached
   one second, persistent deletions, datestamp = last change;
7. write ``DIR/pmb-setup.json``: the status and set ids, the source id and
   the OAI base URL.

``refresh`` has the repository refresh the set's cache (an Identify
request once the cache has expired), which is how PMB records a record
leaving the set as deleted. ``delete``
deletes records by the catalogue's own deletion (Catalogue > notice >
Supprimer). Only the harness changes PMB: Silene never writes to it.

Standard library only.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

ADMIN_USER = "admin"
ADMIN_PASSWORD = "admin"  # noqa: S105 - PMB's installer sets it; a throwaway local instance
STATUS_RESERVED = "Réservé (jeu synthétique)"
STATUS_PUBLIC_ID = 1  # "Sans statut particulier", created by PMB's installer
SET_CAPTION = "Notices publiques (jeu synthétique)"
SET_TYPE_MULTICRITERIA = "2"
OAI_CONNECTOR_ID = "3"
SEARCH_FIELD_STATUS = "f_31"  # includes/search_queries/search_fields.xml, id 31
REPOSITORY_NAME = "Silene qualification (PMB, silene-synthetic-v1)"
REPOSITORY_IDENTIFIER = "qualification.silene.example"
ADMIN_EMAIL = "pmb@qualification.silene.example"
CHUNK_SIZE = "50"
DELETION_PERSISTENT = "2"
TIMEOUT = 600
# Where the harness's web server answers for ws/connector_out.php?source_id=N
# (pmb.sh, router.php), the address the source declares as its base URL.
SET_CACHE_WAIT = 1.2
RECORD_CACHE_SECONDS = "1"
OAI_ALIAS = "ws/oai/{source_id}"


class PmbError(RuntimeError):
    """PMB did not do what its form was asked to."""


@dataclass
class Form:
    name: str | None
    id: str | None
    action: str
    multipart: bool = False
    fields: list[tuple[str, str]] = field(default_factory=list)
    # File inputs: a browser posts each one, empty when no file is chosen.
    files: list[str] = field(default_factory=list)

    def values(self, **overrides: str | list[str] | None) -> list[tuple[str, str]]:
        """The form's values as a browser posts them, with ``overrides``."""
        out = [(k, v) for k, v in self.fields if k not in overrides]
        for key, value in overrides.items():
            if value is None:
                continue
            if isinstance(value, list):
                out.extend((key, v) for v in value)
            else:
                out.append((key, value))
        return out


class _FormParser(HTMLParser):
    """Every form of a page and the values a browser would post."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.forms: list[Form] = []
        self._form: Form | None = None
        self._select: tuple[str, bool] | None = None
        self._options: list[tuple[str, bool]] = []
        self._textarea: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v if v is not None else "") for k, v in attrs}
        tag = tag.lower()
        if tag == "form":
            self._form = Form(
                a.get("name"),
                a.get("id"),
                a.get("action", ""),
                multipart=a.get("enctype", "").lower() == "multipart/form-data",
            )
            self.forms.append(self._form)
            return
        if self._form is None or (tag != "option" and not a.get("name")):
            return
        if tag == "input":
            kind = a.get("type", "text").lower()
            if kind == "file" and "disabled" not in a:
                self._form.files.append(a["name"])
                return
            if kind in {"submit", "button", "image", "reset", "file"} or "disabled" in a:
                return
            if kind in {"checkbox", "radio"} and "checked" not in a:
                return
            value = a.get("value", "on" if kind in {"checkbox", "radio"} else "")
            self._form.fields.append((a["name"], value))
        elif tag == "select" and "disabled" not in a:
            self._select = (a["name"], "multiple" in a)
            self._options = []
        elif tag == "option" and self._select is not None:
            self._options.append((a.get("value", ""), "selected" in a))
        elif tag == "textarea" and "disabled" not in a:
            self._textarea = a["name"]
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._textarea is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "select" and self._select is not None and self._form is not None:
            name, multiple = self._select
            chosen = [v for v, selected in self._options if selected]
            if not chosen and not multiple and self._options:
                chosen = [self._options[0][0]]
            self._form.fields.extend((name, v) for v in chosen)
            self._select = None
        elif tag == "textarea" and self._textarea is not None and self._form is not None:
            self._form.fields.append((self._textarea, "".join(self._text)))
            self._textarea = None
        elif tag == "form":
            self._form = None


def forms(page: str) -> list[Form]:
    parser = _FormParser()
    parser.feed(page)
    return parser.forms


def text_of(page: str) -> str:
    page = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S | re.I)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", page))).strip()


class Pmb:
    """A browser session on PMB's administration."""

    def __init__(self, base_url: str, database: str) -> None:
        self.base = base_url.rstrip("/") + "/"
        self.default_base_url = ""
        self.database = database
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookies))

    def url(self, path: str) -> str:
        return urllib.parse.urljoin(self.base, path)

    def request(
        self, path: str, data: list[tuple[str, str]] | None = None, files: list[str] | None = None
    ) -> tuple[str, str]:
        """``(final URL, page)``; ``data`` posts the form values.

        With ``files`` (the names of a form's file inputs), the values go
        as ``multipart/form-data`` with each file input empty, as a browser
        posts a form whose file inputs were left alone: PMB reads
        ``$_FILES`` of such a form without checking that it exists.
        """
        headers = {}
        if files is not None:
            boundary = "----silene-qualification-" + uuid.uuid4().hex
            parts = []
            for key, value in data or []:
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'
                )
            for key in files:
                parts.append(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename=""\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n\r\n"
                )
            body: bytes | None = ("".join(parts) + f"--{boundary}--\r\n").encode("utf-8")
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        else:
            body = urllib.parse.urlencode(data, encoding="utf-8").encode("ascii") if data else None
        req = urllib.request.Request(self.url(path), data=body, headers=headers)  # noqa: S310 - harness URL
        with self.opener.open(req, timeout=TIMEOUT) as resp:
            raw = resp.read()
            return resp.geturl(), raw.decode("utf-8", errors="replace")

    def form(
        self, path: str, *, name: str | None = None, id: str | None = None
    ) -> tuple[str, Form]:
        url, page = self.request(path)
        for f in forms(page):
            if (name is None or f.name == name) and (id is None or f.id == id):
                return url, f
        raise PmbError(f"no form name={name!r} id={id!r} at {path}: {text_of(page)[-400:]}")

    def submit(self, url: str, form: Form, **overrides: str | list[str] | None) -> str:
        return self.request(
            urllib.parse.urljoin(url, unescape(form.action)),
            form.values(**overrides),
            form.files if form.multipart else None,
        )[1]

    def follow(self, path: str, data: list[tuple[str, str]], limit: int = 2000) -> str:
        """Post, then the forms PMB submits itself (``document.X.submit()``)."""
        url = self.url(path)
        for _ in range(limit):
            url, page = self.request(url, data)
            auto = re.search(r"document\.(\w+)\.submit\(\)", page)
            if auto is None:
                return page
            nxt = [f for f in forms(page) if f.name == auto.group(1)]
            if not nxt:
                raise PmbError(f"form {auto.group(1)} submitted by script is missing")
            url = urllib.parse.urljoin(url, unescape(nxt[0].action))
            data = nxt[0].fields
        raise PmbError(f"more than {limit} pages from {path}")

    # -- steps ---------------------------------------------------------------

    def login(self) -> None:
        _url, page = self.request(
            "main.php",
            [
                ("database", self.database),
                ("user", ADMIN_USER),
                ("password", ADMIN_PASSWORD),
                ("ret_url", ""),
            ],
        )
        if "PhpMyBibli-SESSID" not in {c.name for c in self.cookies} and "Quitter" not in page:
            raise PmbError(f"login refused: {text_of(page)[:300]}")

    def update_database(self) -> list[str]:
        steps = []
        action = "lancement"
        for _ in range(100):
            _url, page = self.request(f"admin/misc/alter.php?categ=alter&sub=&action={action}")
            found = re.findall(r'action=([^"&\'\s]+)["\']', page)
            nxt = found[-1] if found else ""
            steps.append(action)
            if not nxt or nxt == action:
                break
            action = nxt
        else:
            raise PmbError("the database update did not end")
        # The home page applies PMB's minor changes ("Minor changes in database").
        _url, page = self.request("main.php")
        if "n'est pas à jour" in text_of(page):
            raise PmbError(f"database still out of date after {steps}")
        return steps

    def add_status(self) -> int:
        url, form = self.form("admin.php?categ=notices&sub=statut&action=add", name="statutform")
        page = self.submit(
            url,
            form,
            form_gestion_libelle=STATUS_RESERVED,
            form_opac_libelle="",
            form_visible_gestion="1",
            form_visible_opac=None,
            form_visu_expl=None,
            form_explnum_visu=None,
            form_visu_abon=None,
            form_expl_visu_abon=None,
            form_class_html="statutnot4",
        )
        found = [
            int(m)
            for m, label in re.findall(
                r"sub=statut&(?:amp;)?action=(?:edit|modif)&(?:amp;)?id=(\d+)['\"][^>]*>\s*([^<]*)",
                page,
            )
            if unescape(label).strip() == STATUS_RESERVED
        ]
        if not found:
            found = self._status_id()
        if not found:
            raise PmbError(f"status not created: {text_of(page)[-400:]}")
        return found[0]

    def _status_id(self) -> list[int]:
        _url, page = self.request("admin.php?categ=notices&sub=statut")
        out = []
        for m in re.finditer(r"id=(\d+)[^>]*>(?:\s*<[^>]+>)*\s*([^<]+)", page):
            if unescape(m.group(2)).strip() == STATUS_RESERVED:
                out.append(int(m.group(1)))
        return out

    def import_file(self, mrc: Path, import_dir: Path, status_id: int) -> str:
        target = import_dir / f"unimarc_{self.database}.fic"
        shutil.copyfile(mrc, target)
        page = self.follow(
            "admin/import/iimport_expl.php",
            [
                ("categ", "import"),
                ("sub", "import"),
                ("action", "preload"),
                ("func_import", "func_pmb.inc"),
                ("encodage_fic_source", "utf8"),
                ("isbn_mandatory", "0"),
                ("isbn_dedoublonnage", "0"),
                ("statutnot", str(status_id)),
                ("link_generate", "0"),
                ("import_force_notice_is_new", "0"),
                ("authorities_notices", "0"),
                ("import_notice_existing_replace", "0"),
            ],
        )
        target.unlink(missing_ok=True)
        return text_of(page)

    def add_set(self) -> int:
        url, form = self.form("admin.php?categ=connecteurs&sub=out_sets&action=add")
        page = self.submit(url, form, set_caption=SET_CAPTION, set_type=SET_TYPE_MULTICRITERIA)
        ids = [
            int(i)
            for i, caption in re.findall(
                r"sub=out_sets&(?:amp;)?action=edit&(?:amp;)?id=(\d+)['\"][^>]*>(?:\s*<[^>]+>)*\s*([^<]+)",
                page,
            )
            if unescape(caption).strip() == SET_CAPTION
        ]
        if not ids:
            ids = self._set_ids()
        if not ids:
            raise PmbError(f"set not created: {text_of(page)[-400:]}")
        set_id = ids[0]
        # The catalogue's multi-criteria search, then its "export to set" form.
        url, page = self.request(
            "catalog.php?categ=search&mode=6",
            [("search[]", SEARCH_FIELD_STATUS), ("add_field", SEARCH_FIELD_STATUS)],
        )
        search = [f for f in forms(page) if f.name == "search_form"]
        if not search:
            raise PmbError(f"no multi-criteria search form: {text_of(page)[-400:]}")
        # The form's "Rechercher" button posts it to the launch address.
        overrides: dict[str, str | list[str] | None] = {
            f"field_0_{SEARCH_FIELD_STATUS}[]": [str(STATUS_PUBLIC_ID)],
            "launch_search": "1",
            "id_connector_set": str(set_id),
            "page": "0",
        }
        _url, page = self.request(
            "catalog.php?categ=search&mode=6&sub=launch",
            search[0].values(
                **overrides,
            ),
        )
        export = [f for f in forms(page) if f.name == "export_to_outset"]
        if not export:
            raise PmbError(f"no export-to-set form on the search result: {text_of(page)[-400:]}")
        _url, page = self.request(
            urllib.parse.urljoin(self.url("catalog.php"), unescape(export[0].action)),
            export[0].fields,
        )
        confirm = [
            f for f in forms(page) if "import_notice_search_into_set_do" in unescape(f.action)
        ]
        if not confirm:
            raise PmbError(f"no set confirmation form: {text_of(page)[-400:]}")
        self.request(
            urllib.parse.urljoin(self.url("admin.php"), unescape(confirm[0].action)),
            confirm[0].values(set_id=str(set_id)),
        )
        return set_id

    def _set_ids(self) -> list[int]:
        _url, page = self.request("admin.php?categ=connecteurs&sub=out_sets")
        return [
            int(m.group(1))
            for m in re.finditer(r"id=(\d+)[^>]*>(?:\s*<[^>]+>)*\s*([^<]+)", page)
            if unescape(m.group(2)).strip() == SET_CAPTION
        ]

    def refresh_set(self, set_id: int) -> None:
        _url, page = self.request(
            f"admin.php?categ=connecteurs&sub=out_sets&action=manual_update&id={set_id}"
        )
        if "Liste des sets" not in text_of(page):
            raise PmbError(f"set {set_id} not refreshed: {text_of(page)[-300:]}")

    def add_oai_source(self, set_id: int) -> int:
        url, form = self.form(
            f"admin.php?categ=connecteurs&sub=out&action=source_add&connector_id={OAI_CONNECTOR_ID}"
        )
        values: dict[str, str | list[str] | None] = {
            "repo_name": REPOSITORY_NAME,
            "admin_email": ADMIN_EMAIL,
            "repositoryIdentifier": REPOSITORY_IDENTIFIER,
            "included_sets[]": [str(set_id)],
            "chunksize": CHUNK_SIZE,
            # PMB caches each converted record, header included, for this
            # many seconds whatever the checkbox (``oai.class.php`` reads only
            # the duration; 0 or an unticked box means 86400): a record
            # changed meanwhile keeps its old datestamp. One second keeps
            # the datestamps exact for the qualification's changes.
            "cache_complete_records": "on",
            "cache_complete_records_seconds": RECORD_CACHE_SECONDS,
            "link_status_to_deletion": None,
            "deletion_management": DELETION_PERSISTENT,
            "header_datestamp": "update_date",
            "include_items": None,
        }
        name_fields = [k for k, _v in form.fields if k in {"source_name", "name"}]
        for key in name_fields:
            values[key] = "Entrepôt OAI (jeu synthétique)"
        page = self.submit(url, form, **values)
        sources = self.oai_sources()
        if not sources:
            raise PmbError(f"OAI source not created: {text_of(page)[-400:]}")
        source_id = sources[-1]
        # The base URL is offered once the source exists ("baseURL_sourceadd"):
        # the edit form proposes ws/connector_out.php?source_id=N under PMB's
        # address. That address carries a query string, which OAI-PMH 2.0
        # does not provide for (§3.1.1: host, port and path; arguments are
        # appended after "?") and Silene refuses: the harness's web server
        # also answers at ws/oai/N, as an administrator's rewrite rule would,
        # and the source declares that address (PMB's form takes any).
        url, form = self.form(
            "admin.php?categ=connecteurs&sub=out&action=source_edit"
            f"&connector_id={OAI_CONNECTOR_ID}&source_id={source_id}",
            name="form_connectorout",
        )
        base = dict(form.fields).get("baseURL", "")
        if not base.endswith(f"ws/connector_out.php?source_id={source_id}"):
            raise PmbError(f"unexpected base URL proposed: {base!r}")
        self.default_base_url = base
        self.submit(url, form, **values, baseURL=self.url(OAI_ALIAS.format(source_id=source_id)))
        return source_id

    def oai_sources(self) -> list[int]:
        _url, page = self.request("admin.php?categ=connecteurs&sub=out")
        return sorted(
            {
                int(i)
                for i in re.findall(
                    rf"connector_id={OAI_CONNECTOR_ID}&(?:amp;)?source_id=(\d+)", page
                )
            }
            | {
                int(i)
                for i in re.findall(
                    rf"source_id=(\d+)&(?:amp;)?connector_id={OAI_CONNECTOR_ID}", page
                )
            }
        )

    def delete_record(self, notice_id: int) -> None:
        _url, page = self.request(f"catalog.php?categ=delete&id={int(notice_id)}")
        if "erreur" in text_of(page).lower() and "supprim" not in text_of(page).lower():
            raise PmbError(f"record {notice_id} not deleted: {text_of(page)[-300:]}")


def _setup(args: argparse.Namespace) -> int:
    projection = json.loads(args.projection.read_text(encoding="utf-8"))
    pmb = Pmb(args.base_url, args.database)
    started = time.monotonic()
    pmb.login()
    steps = pmb.update_database()
    print(f"[pmb] database updated: {' -> '.join(steps)}", file=sys.stderr)
    reserved = pmb.add_status()
    print(f"[pmb] status {STATUS_RESERVED!r}: id {reserved}", file=sys.stderr)
    reports = {}
    for case, status in (("public", STATUS_PUBLIC_ID), ("reserved", reserved)):
        mrc = args.projection.parent / projection["files"][case]
        reports[case] = pmb.import_file(mrc, args.import_dir, status)[-300:]
        print(
            f"[pmb] imported {mrc.name} with status {status}: {reports[case][-160:]}",
            file=sys.stderr,
        )
    set_id = pmb.add_set()
    pmb.refresh_set(set_id)
    print(f"[pmb] set {SET_CAPTION!r}: id {set_id}", file=sys.stderr)
    source_id = pmb.add_oai_source(set_id)
    oai_url = pmb.url(OAI_ALIAS.format(source_id=source_id))
    print(f"[pmb] OAI source {source_id}: {oai_url}", file=sys.stderr)
    out = {
        "status_public": STATUS_PUBLIC_ID,
        "status_reserved": reserved,
        "set_id": set_id,
        "set_spec": f"set_{set_id}",
        "source_id": source_id,
        "oai_url": oai_url,
        "oai_url_pmb_default": pmb.default_base_url,
        "repository_identifier": REPOSITORY_IDENTIFIER,
        "import_reports": reports,
        "seconds": round(time.monotonic() - started, 1),
    }
    (args.out / "pmb-setup.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False) + "\n", "utf-8"
    )
    return 0


def _refresh(args: argparse.Namespace) -> int:
    setup = json.loads((args.out / "pmb-setup.json").read_text(encoding="utf-8"))
    # The set's cache lasts 0 seconds (PMB's default): the repository
    # refreshes it on its next request once a second has passed, and only
    # that refresh records the records that left the set as deleted
    # (``updateDeletedRecords`` needs the repository as caller; the form's
    # "Mise à jour manuelle" passes none and would lose them). Identify
    # reads every set's earliest datestamp, which refreshes it.
    time.sleep(SET_CACHE_WAIT)
    request = urllib.request.Request(str(setup["oai_url"]) + "?verb=Identify")  # noqa: S310
    with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - harness URL
        body = response.read().decode("utf-8", "replace")
    if "<Identify>" not in body:
        print(f"[pmb] Identify did not answer: {body[:300]}", file=sys.stderr)
        return 1
    return 0


def _delete(args: argparse.Namespace) -> int:
    pmb = Pmb(args.base_url, args.database)
    pmb.login()
    for notice_id in args.notice_id:
        pmb.delete_record(notice_id)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("setup", "refresh", "delete"):
        p = sub.add_parser(name)
        if name in {"setup", "delete"}:
            p.add_argument("--base-url", required=True)
            p.add_argument("--database", required=True)
        if name == "setup":
            p.add_argument("--projection", type=Path, required=True)
            p.add_argument("--import-dir", type=Path, required=True)
        if name in {"setup", "refresh"}:
            p.add_argument("--out", type=Path, required=True)
        if name == "delete":
            p.add_argument("--notice-id", type=int, nargs="+", required=True)
    args = parser.parse_args(argv)
    try:
        return {"setup": _setup, "refresh": _refresh, "delete": _delete}[args.command](args)
    except PmbError as exc:
        print(f"[pmb] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
