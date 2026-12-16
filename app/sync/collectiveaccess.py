"""CollectiveAccess, read through its GraphQL services (lot L5-i; D-5, I-43, I-45).

Silene reads a Providence installation (2.0.12 qualified) with a
dedicated account: ``Auth`` gives a token, ``Search`` lists the objects.
That account is not public and can read private records, and the access
filter of CollectiveAccess's GraphQL search (``checkAccess``) is supplied
by the client. So the filter is Silene's, and it is applied twice
(decision I-45):

* every request sends ``checkAccess`` with the public access codes:
  ``1`` (``public_access``) by default, another code only as a widening
  the operator declares (I-32);
* every object, relation, collection and representation of the answer is
  read again for its ``access`` code: a value outside the public codes,
  or no value at all, is private. An object outside them means the
  server did not filter: the job fails (``source_access_breach``) and
  nothing it read is activated. A relation, collection or representation
  outside them is removed whole: no identifier, no label;
* the GraphQL documents are the constants of this module, and none is a
  mutation: Silene never writes to CollectiveAccess, and never tries to
  write to check a role;
* credentials go over HTTPS, or to this machine only (CON-05), and live
  in Silene's secrets (:mod:`app.importers.source_credentials`), never in
  a job's parameters.

The read is exhaustive and checked: ``search`` lists the public objects
by pages (``start``, ``limit``); what was read must add up to the count
the last page announced, with no object twice, or the run fails
(``409 source_changed``) and nothing is withdrawn. A full run then asks
again, by id (``find``, with ``checkAccess``), for each published object
it did not read (:func:`still_public`): one still public joins the new
generation; the others are confirmed withdrawals. There is no
incremental run: the GraphQL search tells nothing of deletions.

CollectiveAccess writes ``[BLANK]`` as the label of an object with no
title: Silene reads it as no title. What Silene keeps of an object: its
title, description and date, its public collections (the ``@sets``
field), the titles of its public related objects and of its public
representations (no media file is read in V1).

Level (I-2, I-43): CollectiveAccess is identified through the profile's
interface only (an answer of ``Status`` for the dedicated account); no
answer the account can read names the installed version, and the CI
shows that its role cannot be made read-only in 2.0.12 (GraphQL
``Edit`` accepts its writes, lot L5-h). The entry is experimental: C,
with an expert acknowledgement, and the generic OAI-PMH connector on the
provider of CollectiveAccess as the fallback (I-45).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.connectors.contracts import Capabilities
from app.connectors.detection import require_safe_credential_transport
from app.connectors.levels import LevelAssessment, LiveChecks, SourceIdentity, support_level
from app.connectors.registry import load_registry
from app.errors import AppError
from app.importers.source_credentials import SourceCredential
from app.sync.harvest import NO_SET, SETS_FIELD

COLLECTIVEACCESS = "collectiveaccess"
SERVICE_PATH = "/service.php"
# ``public_access``: the only public code unless the operator widens (I-45).
DEFAULT_PUBLIC_CODES: tuple[int, ...] = (1,)
BLANK_LABEL = "[BLANK]"
PAGE_SIZE = 100
MAX_PAGES = 10_000
MAX_SECONDS = 6 * 3600
MAX_RESPONSE_BYTES = 32 * 1024 * 1024
# Objects asked for by id in one ``find``, and how many a run may check.
ID_BATCH = 50
MAX_CHECKED = 100_000
CHECK_SECONDS = 3600.0
# Codes are integers: this delimiter never occurs in one.
_DELIMITER = "|"

# ---------------------------------------------------------------------------
# The GraphQL documents: constants, none a mutation (decision I-45)
# ---------------------------------------------------------------------------

LOGIN = (
    "query Login($username: String, $password: String) "
    "{ login(username: $username, password: $password) { jwt } }"
)
STATUS = "query Status { info { status apiversion } }"
_RESULT = "{ count result { id idno bundles { code values { value } } } }"
OBJECTS = (
    "query Objects($access: [Int], $bundles: [String], $start: Int, $limit: Int) "
    '{ search(table: "ca_objects", search: "*", checkAccess: $access, bundles: $bundles, '
    f"start: $start, limit: $limit) {_RESULT} }}"
)
OBJECTS_BY_ID = (
    "query ObjectsById($access: [Int], $bundles: [String], $ids: [String]) "
    '{ find(table: "ca_objects", criteria: [{name: "object_id", operator: IN, '
    f"valueList: $ids}}], checkAccess: $access, bundles: $bundles) {_RESULT} }}"
)
DOCUMENTS: tuple[str, ...] = (LOGIN, STATUS, OBJECTS, OBJECTS_BY_ID)

# What is asked of each object. An access code with an explicit delimiter
# (CollectiveAccess joins the codes of related rows in one value); the
# identifiers and labels of related rows come one value each.
_ACCESS = f"access%convertCodesToIdno=0&delimiter={_DELIMITER}"
BUNDLES: tuple[str, ...] = (
    "ca_objects.object_id",
    "ca_objects.idno",
    f"ca_objects.{_ACCESS}",
    "ca_objects.preferred_labels.name",
    "ca_objects.description",
    "ca_objects.date.dates_value",
    "ca_objects.related.object_id",
    f"ca_objects.related.{_ACCESS}",
    "ca_objects.related.preferred_labels.name",
    "ca_collections.collection_id",
    f"ca_collections.{_ACCESS}",
    "ca_collections.preferred_labels.name",
    "ca_object_representations.representation_id",
    f"ca_object_representations.{_ACCESS}",
    "ca_object_representations.preferred_labels.name",
)


def installation_url(raw: str) -> str:
    """The installation's address: scheme, host, port and path, nothing else.

    ``https://ca.example.org/providence/service.php/Search`` and
    ``https://ca.example.org/providence/`` both give
    ``https://ca.example.org/providence``.
    """
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        parts = None
    if parts is None or parts.scheme not in {"http", "https"} or not parts.hostname:
        raise AppError(
            "invalid_parameter",
            "The address of a CollectiveAccess installation starts with https:// "
            "(or http:// on this machine)",
            {"field": "url"},
            status_code=400,
        )
    if parts.username or parts.password or parts.query or parts.fragment:
        raise AppError(
            "invalid_parameter",
            "The address of a CollectiveAccess installation holds no credentials, query "
            "or fragment",
            {"field": "url"},
            status_code=400,
        )
    path = parts.path
    if SERVICE_PATH in path:
        path = path.split(SERVICE_PATH, 1)[0]
    return urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"), "", ""))


def _bad_answer(message: str) -> AppError:
    return AppError("backend_unavailable", message, {"scope": COLLECTIVEACCESS}, status_code=502)


def _changed(read: int, total: int) -> AppError:
    return AppError(
        "source_changed",
        "The CollectiveAccess catalogue changed while it was read: nothing was withdrawn; "
        "run the synchronisation again",
        {"scope": COLLECTIVEACCESS, "read": read, "total": total},
        status_code=409,
    )


def _breach(what: str) -> AppError:
    return AppError(
        "source_access_breach",
        f"CollectiveAccess answered {what} outside the public access codes: its access filter "
        "was not applied. Nothing read in this run is published",
        {"scope": COLLECTIVEACCESS},
        status_code=502,
    )


# ---------------------------------------------------------------------------
# The session: a token from Auth, every request through one place
# ---------------------------------------------------------------------------


class Session:
    """GraphQL requests to one installation, as the dedicated account.

    Refuses to send credentials but over HTTPS or to this machine
    (CON-05). A token that expires during a run (``401``) is renewed once
    from the stored credentials.
    """

    def __init__(
        self,
        client: httpx.Client,
        url: str,
        credential: SourceCredential,
        *,
        max_bytes: int = MAX_RESPONSE_BYTES,
    ) -> None:
        self.client = client
        self.base = installation_url(url)
        require_safe_credential_transport(self.base, has_credentials=True)
        self.credential = credential
        self.max_bytes = max_bytes
        self._jwt: str | None = credential.token

    def _post(self, service: str, document: str, variables: dict[str, Any], jwt: str | None) -> Any:
        if document not in DOCUMENTS:
            raise ValueError("only the documents of this module are sent")
        headers = {"Accept": "application/json"}
        if jwt:
            headers["Authorization"] = f"Bearer {jwt}"
        body = {"query": document, "variables": variables}
        try:
            with self.client.stream(
                "POST", f"{self.base}{SERVICE_PATH}/{service}", json=body, headers=headers
            ) as resp:
                chunks: list[bytes] = []
                size = 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise _bad_answer("A CollectiveAccess answer went past the size limit")
                    chunks.append(chunk)
                status = resp.status_code
        except httpx.HTTPError as exc:
            raise AppError(
                "backend_unavailable",
                f"CollectiveAccess could not be reached: {type(exc).__name__}",
                {"scope": COLLECTIVEACCESS},
                status_code=502,
            ) from None
        if status in {401, 403}:
            return _Refused(status)
        try:
            answer = json.loads(b"".join(chunks))
        except ValueError:
            raise _bad_answer(f"CollectiveAccess answered {status} without JSON") from None
        if not isinstance(answer, dict) or answer.get("ok") is not True:
            raise _bad_answer(f"CollectiveAccess refused the request ({status})")
        return answer.get("data")

    def login(self) -> str:
        if self.credential.username is None or self.credential.password is None:
            raise AppError(
                "backend_access_denied",
                "The CollectiveAccess token was refused: store a new one for this source",
                {"scope": COLLECTIVEACCESS},
                status_code=502,
            )
        data = self._post(
            "Auth",
            LOGIN,
            {"username": self.credential.username, "password": self.credential.password},
            None,
        )
        jwt = ((data or {}).get("login") or {}).get("jwt") if isinstance(data, dict) else None
        if not isinstance(jwt, str) or not jwt:
            raise AppError(
                "backend_access_denied",
                "CollectiveAccess refused the dedicated account's credentials",
                {"scope": COLLECTIVEACCESS},
                status_code=502,
            )
        self._jwt = jwt
        return jwt

    def query(self, service: str, document: str, variables: dict[str, Any]) -> dict[str, Any]:
        jwt = self._jwt or self.login()
        data = self._post(service, document, variables, jwt)
        if isinstance(data, _Refused):
            data = self._post(service, document, variables, self.login())
        if isinstance(data, _Refused):
            raise AppError(
                "backend_access_denied",
                f"CollectiveAccess refused the dedicated account ({data.status})",
                {"scope": COLLECTIVEACCESS},
                status_code=502,
            )
        if not isinstance(data, dict):
            raise _bad_answer("CollectiveAccess answered no data")
        return data


@dataclass(frozen=True)
class _Refused:
    status: int


# ---------------------------------------------------------------------------
# Reading an object again, on Silene's side
# ---------------------------------------------------------------------------


def _bundles(row: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for bundle in row.get("bundles") or []:
        if not isinstance(bundle, dict) or not isinstance(bundle.get("code"), str):
            raise _bad_answer("CollectiveAccess answered a bundle without its code")
        values = [
            str(v.get("value"))
            for v in bundle.get("values") or []
            if isinstance(v, dict) and v.get("value") is not None
        ]
        out[bundle["code"]] = values
    return out


def _codes(values: list[str]) -> list[int | None]:
    """The access codes of one bundle: one value, or one value per row; ``None`` unreadable."""
    out: list[int | None] = []
    for value in values:
        for part in value.split(_DELIMITER):
            text = part.strip()
            out.append(int(text) if text.isascii() and text.isdigit() else None)
    return out


def _related(
    found: dict[str, list[str]], prefix: str, key: str, public: frozenset[int]
) -> list[tuple[str, str]]:
    """``(id, label)`` of the related rows of ``prefix`` whose own code is public.

    The identifiers, codes and labels come as parallel lists: lists that
    do not line up are an error (nothing is guessed). A row with no code,
    or another code than a public one, is dropped whole; rows with no
    codes at all are all dropped (absence is private).
    """
    ids = found.get(f"{prefix}.{key}", [])
    codes = _codes(found.get(f"{prefix}.access", []))
    labels = found.get(f"{prefix}.preferred_labels.name", [])
    if not ids and not codes and not labels:
        return []
    if not codes:
        return []  # no code at all: every row is private
    if not (len(ids) == len(codes) == len(labels)):
        raise _bad_answer(
            f"CollectiveAccess answered {prefix} lists that do not line up: nothing was guessed"
        )
    return [
        (rid, label)
        for rid, code, label in zip(ids, codes, labels, strict=True)
        if code is not None and code in public
    ]


def _single(found: dict[str, list[str]], code: str) -> str | None:
    values = [v for v in found.get(code, []) if v.strip()]
    return values[0] if values else None


def flatten_object(row: dict[str, Any], public: frozenset[int]) -> tuple[str, dict[str, Any]]:
    """One object of an answer → ``(source_record_id, flat document)``.

    Raises ``source_access_breach`` when the object itself is not public
    (absent code included): the server did not filter, and the run stops.
    """
    found = _bundles(row)
    oid = _single(found, "ca_objects.object_id")
    if oid is None or not oid.isdigit() or str(row.get("id")) != oid:
        raise _bad_answer("CollectiveAccess answered an object without its identifier")
    codes = _codes(found.get("ca_objects.access", []))
    if len(codes) != 1 or codes[0] is None or codes[0] not in public:
        raise _breach("an object")
    doc: dict[str, Any] = {"id": oid, "type": "object"}
    idno = _single(found, "ca_objects.idno")
    if idno is not None:
        doc["identifiers"] = [idno]
    title = _single(found, "ca_objects.preferred_labels.name")
    if title is not None and title.strip() != BLANK_LABEL:
        doc["title"] = title
    descriptions = [v for v in found.get("ca_objects.description", []) if v.strip()]
    if descriptions:
        doc["description"] = "\n\n".join(descriptions)
    date = _single(found, "ca_objects.date.dates_value")
    if date is not None:
        doc["date"] = date
    related = _related(found, "ca_objects.related", "object_id", public)
    if related:
        doc["related"] = [label for _rid, label in related]
    collections = _related(found, "ca_collections", "collection_id", public)
    if collections:
        doc["collection"] = collections[0][1]
        doc["collections"] = [label for _cid, label in collections]
    # The public collections, for the collections of the scope (I-37).
    doc[SETS_FIELD] = [cid for cid, _label in collections] or [NO_SET]
    representations = _related(found, "ca_object_representations", "representation_id", public)
    if representations:
        doc["representations"] = [label for _rid, label in representations]
    return oid, doc


def _objects(data: dict[str, Any], key: str) -> tuple[list[dict[str, Any]], int]:
    block = data.get(key)
    if not isinstance(block, dict):
        raise _bad_answer(f"CollectiveAccess answered no {key} result")
    rows = block.get("result") or []
    count = block.get("count")
    if not isinstance(rows, list) or not isinstance(count, int) or isinstance(count, bool):
        raise _bad_answer(f"CollectiveAccess answered a {key} result without its count")
    return [r for r in rows if isinstance(r, dict)], count


def _variables(public: frozenset[int], **extra: Any) -> dict[str, Any]:
    return {"access": sorted(public), "bundles": list(BUNDLES), **extra}


def public_codes(codes: Iterable[int] | None) -> frozenset[int]:
    """The public access codes: ``1`` unless the operator widened them (I-32, I-45).

    ``0`` (« not accessible to public » in CollectiveAccess) is refused.
    """
    found = frozenset(int(c) for c in (codes or DEFAULT_PUBLIC_CODES))
    if not found or any(c < 1 for c in found):
        raise AppError(
            "invalid_configuration",
            "The public access codes of a CollectiveAccess source are positive integers "
            "(0 is CollectiveAccess's 'not accessible to public')",
            {"scope": COLLECTIVEACCESS},
            status_code=409,
        )
    return found


# ---------------------------------------------------------------------------
# Reading the catalogue
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Position:
    """Where a paged read stands: the next offset, what was read, the total seen."""

    start: int = 0
    read: int = 0
    total: int | None = None
    done: bool = False

    def as_dict(self) -> dict[str, int | bool | None]:
        out: dict[str, int | bool | None] = {
            "start": self.start,
            "read": self.read,
            "total": self.total,
        }
        if self.done:
            out["done"] = True
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Position:
        total = data.get("total")
        return cls(
            start=int(data.get("start", 0)),
            read=int(data.get("read", 0)),
            total=int(total) if total is not None else None,
            done=bool(data.get("done", False)),
        )


def object_pages(
    session: Session,
    public: frozenset[int],
    *,
    start: Position | None = None,
    seen: set[str] | None = None,
    page_size: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
    max_seconds: float = MAX_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[tuple[Position, list[tuple[str, dict[str, Any]]]]]:
    """``(position after the page, [(object_id, flat document)])`` of the public objects.

    Raises ``409 source_changed`` when an object comes twice (``seen``
    holds those a resumed run already read) or when what was read does
    not add up to the count the last page announced.
    """
    if page_size < 1:
        raise ValueError("a page holds at least one object")
    position = start or Position()
    if position.done:
        return
    seen = set() if seen is None else seen
    limit = clock() + max_seconds
    for _ in range(max_pages):
        if clock() > limit:
            break
        data = session.query(
            "Search", OBJECTS, _variables(public, start=position.start, limit=page_size)
        )
        rows, total = _objects(data, "search")
        if len(rows) > page_size:
            raise _bad_answer("CollectiveAccess answered more objects than a page holds")
        flat = [flatten_object(row, public) for row in rows]
        for oid, _doc in flat:
            if oid in seen:
                raise _changed(position.read, total)
            seen.add(oid)
        read = position.read + len(flat)
        if len(rows) < page_size:
            if read != total:
                raise _changed(read, total)
            yield Position(position.start + len(rows), read, total, done=True), flat
            return
        position = Position(position.start + len(rows), read, total)
        yield position, flat
    raise AppError(
        "backend_unavailable",
        "The CollectiveAccess read went past its page or time limit",
        {"scope": COLLECTIVEACCESS, "max_pages": max_pages},
        status_code=502,
    )


def still_public(
    session: Session,
    public: frozenset[int],
    record_ids: Sequence[str],
    *,
    batch: int = ID_BATCH,
    max_checked: int = MAX_CHECKED,
    max_seconds: float = CHECK_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> Iterator[list[tuple[str, dict[str, Any]]]]:
    """Of the published objects a full run did not read, those still public.

    Each is asked for again by id (``find``, with ``checkAccess``), by
    batches: one CollectiveAccess still serves is kept (a page shifted
    while read); one it no longer serves is a confirmed withdrawal. An
    answer holding an object not asked for is an error; past
    ``max_checked`` objects or ``max_seconds``, the run fails and
    withdraws nothing.
    """
    ids = sorted({r for r in record_ids if r.isascii() and r.isdigit()}, key=int)
    if len(ids) > max_checked:
        raise AppError(
            "source_changed",
            f"{len(ids)} published objects are no longer listed by CollectiveAccess: Silene "
            f"checks at most {max_checked} one by one before withdrawing them; nothing was "
            "withdrawn",
            {"scope": COLLECTIVEACCESS, "absent": len(ids), "max_checked": max_checked},
            status_code=409,
        )
    deadline = clock() + max_seconds
    for offset in range(0, len(ids), batch):
        if clock() > deadline:
            raise _bad_answer("The CollectiveAccess check went past its time limit")
        chunk = ids[offset : offset + batch]
        data = session.query("Search", OBJECTS_BY_ID, _variables(public, ids=chunk))
        rows, _count = _objects(data, "find")
        flat = [flatten_object(row, public) for row in rows]
        if any(oid not in chunk for oid, _doc in flat):
            raise _bad_answer("CollectiveAccess did not filter its answer by id")
        yield flat


# ---------------------------------------------------------------------------
# Level
# ---------------------------------------------------------------------------


def capabilities() -> Capabilities:
    """What a CollectiveAccess catalogue read into the store offers."""
    return Capabilities(
        text_search=False,
        lookup=False,
        filters=False,
        facets=False,
        sorts=False,
        suggest=False,
        date_range=False,
        enumeration=True,
        exact_totals=True,
        deletions=False,
        max_depth=None,
        visibility="predicate",
        evidence=("checkAccess sent and access read again on every row",),
    )


def recognised(session: Session) -> SourceIdentity:
    """CollectiveAccess as its GraphQL ``Status`` service shows it to the account.

    The structure of the profile's interface, without a version: no answer
    the dedicated account can read names it (lot L5-h): probable at best.
    """
    data = session.query("Status", STATUS, {})
    info = data.get("info")
    if isinstance(info, dict) and info.get("status") and info.get("apiversion"):
        return SourceIdentity(COLLECTIVEACCESS, "probable")
    return SourceIdentity(COLLECTIVEACCESS, "unknown")


def assess(session: Session) -> LevelAssessment:
    """The level of a CollectiveAccess source read by its profile (I-2, I-43, I-45)."""
    entry = load_registry()[COLLECTIVEACCESS]
    return support_level(recognised(session), entry, LiveChecks(capabilities()), "passed")
