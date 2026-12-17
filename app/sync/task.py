"""Synchronising a source into the mirror store, as a job (D-1, D-2, I-4 to I-8).

A source record goes through, before anything is stored (SEC-04, I-6):

1. **visibility**: a ``field_predicate`` is checked on the source record
   (a record without the field is excluded: ``unknown: deny``); a
   ``verified_public_surface`` source is public as a whole; an undeclared
   visibility refuses the job;
2. **collections**: the collection predicates the record matches;
3. **mapping**: :class:`~app.mappers.schema_mapper.SchemaMapper` keeps only
   the fields approved for display; what fails is quarantined.

Modes (SYN-04, SYN-06, I-8):

* ``full`` (OAI, Koha, AtoM, Omeka S, SRU, CollectiveAccess) and ``replace`` (file) build a new
  generation, activated when complete: what it no longer holds is deleted
  (tombstoned if served). An Omeka S run first asks again, by id, for each
  published record it did not read: one still public joins the generation
  (a page shifted while read skipped it), so absence alone withdraws
  nothing. An SRU run withdraws by difference once the count it read
  equals the server's, after the same by-id check when the operator chose
  an exact identifier index (I-40). An AtoM run likewise asks again, by
  ``GetRecord``, for each description it did not read (AtoM lists no
  deletion, I-44); a CollectiveAccess run, by id, for each object it did
  not read;
* ``incremental`` (OAI, Koha, AtoM) and ``upsert`` (file) write in place on the active
  generation: what the source does not list is kept; a ``status="deleted"``
  record, or one now out of the published scope, is deleted (I-7).

A job tells the store whether the publication is open before it writes:
only what is written or revealed while it is open is served, and only
that may leave a tombstone (I-7).

Counters: read, accepted, excluded, invalid, deleted.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import islice
from typing import Any

from app.config.models import AppConfig
from app.connectors.contracts import ChangeBatch, Generation
from app.errors import AppError
from app.jobs.executor import Job, JobContext, discard_staged
from app.mappers.schema_mapper import SchemaMapper
from app.network.egress import Perimeter, SourceClient, source_client
from app.publication.models import SERVING_STATUSES
from app.runtime_paths import staged_file
from app.store.mirror import MirrorStore
from app.store.writer import IndexSpec, MirrorWriter
from app.sync.files import iter_path
from app.sync.harvest import harvest_pages, incremental_from
from app.sync.projection import canonical, fingerprint, projection_spec

# ``rebuild``: a new generation from the active one's stored records, for a
# publication change that needs nothing from the source (I-15).
NEW_GENERATION_MODES = frozenset({"full", "replace", "rebuild"})
SYNC_MODES = frozenset({"full", "incremental", "replace", "upsert", "rebuild"})


def index_spec(config: AppConfig) -> IndexSpec:
    """What the store indexes: the publication matrix, by public name."""
    pub = config.publication
    values: set[str] = set()
    for use in ("filter", "facet", "suggest", "sort"):
        values.update(pub.uses(use))
    return IndexSpec(search=tuple(sorted(pub.uses("search"))), values=tuple(sorted(values)))


def _raw_value(doc: dict[str, Any], path: str) -> Any:
    node: Any = doc
    for part in path.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _matches(doc: dict[str, Any], field_name: str, values: list[Any]) -> bool:
    found = _raw_value(doc, field_name)
    items = found if isinstance(found, list) else [found]
    wanted = {str(v).lower() if isinstance(v, bool) else str(v) for v in values}
    for item in items:
        if item is None:
            continue
        text = str(item).lower() if isinstance(item, bool) else str(item)
        if text in wanted:
            return True
    return False


@dataclass
class Projector:
    """A source record → the public projection the store may hold."""

    config: AppConfig
    mapper: SchemaMapper = field(init=False)

    def __post_init__(self) -> None:
        visibility = self.config.publication.scope.visibility
        if visibility.strategy == "undeclared":
            raise AppError(
                "visibility_undeclared",
                "Declare how Silene knows a record is public before synchronising "
                "(publication.scope.visibility)",
                status_code=409,
            )
        self.mapper = SchemaMapper(self.config)

    def project(self, raw: dict[str, Any]) -> tuple[str, Any]:
        """``("excluded", None)``, ``("invalid", field)`` or ``("ok", upsert)``."""
        predicate = self.config.publication.scope.visibility.predicate()
        if predicate is not None and not _matches(raw, predicate.field, list(predicate.values)):
            return "excluded", None
        collections = [
            c.id
            for c in self.config.publication.scope.collections
            if c.predicate is None or _matches(raw, c.predicate.field, list(c.predicate.values))
        ]
        if not collections:
            return "excluded", None
        try:
            record = self.mapper.map_record(raw).model_dump(mode="json", exclude_none=True)
        except Exception:
            return "invalid", "record"
        return "ok", {"record": record, "collections": collections}


def _expand_deletions(store: MirrorStore, gen: Generation, ids: list[str]) -> list[str]:
    """A deleted OAI record also deletes the documents it produced (``id#child``)."""
    out: list[str] = []
    db = store.reader()
    for rid in ids:
        out.append(rid)
        # From ``rid#`` up to ``rid$`` ('$' follows '#'): a range on the
        # unique index, not a scan.
        rows = db.execute(
            "SELECT source_record_id FROM documents WHERE gen_id = ? AND source_id = ? "
            "AND source_record_id >= ? AND source_record_id < ?",
            (gen.number, gen.source, rid + "#", rid + "$"),
        )
        out.extend(str(r[0]) for r in rows)
    return out


def _oai_parser(parser: str, marc_flavor: str) -> Any:
    from app.importers import (
        ead_oai_record_to_docs,
        lido_oai_record_to_doc,
        oai_record_parser_for_flavor,
    )
    from app.importers.oaipmh import dc_record_to_doc

    if parser == "lido":
        return lido_oai_record_to_doc
    if parser == "marcxml":
        return oai_record_parser_for_flavor(marc_flavor)
    if parser == "ead":
        return ead_oai_record_to_docs
    return dc_record_to_doc


@dataclass
class _Page:
    upserts: list[tuple[str, dict[str, Any]]]
    deletions: list[str]
    checkpoint: dict[str, Any]
    # Records the source returned that cannot be keyed (no identifier).
    skipped: int = 0


class MirrorSyncTask:
    """The :class:`~app.jobs.executor.Task` for ``mirror_sync`` jobs."""

    def __init__(
        self,
        job: Job,
        *,
        store: MirrorStore,
        config: Callable[[], AppConfig],
        client_factory: Callable[[], SourceClient] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.job = job
        self.store = store
        self.config = config
        self.client_factory = client_factory or self._source_client
        self.sleep = sleep
        self.params = job.params
        self.mode = str(self.params.get("mode", "full"))
        if self.mode not in SYNC_MODES:
            raise AppError("invalid_parameter", f"Unknown sync mode: {self.mode}", status_code=400)

    def _source_client(self) -> SourceClient:
        """A client within the perimeter declared for the job's source (I-60).

        Read from the source as it stands when the client opens: a scope
        confirmed meanwhile applies to the next page's client.
        """
        url = self.params.get("url")
        scope = str(self.params.get("address_scope") or "auto")
        number = self.job.source_id.removeprefix("source-")
        if number.isdigit():
            from app.dependencies import container

            src = container.store.get_import_source(int(number))
            if src is not None:
                scope = src.address_scope
        return source_client(perimeter=Perimeter.of(url, scope), timeout=30.0)

    # -- generation --------------------------------------------------------

    def _visibility_checked_at(self) -> str | None:
        """When this job checks visibility at the source (I-6, I-15).

        A full harvest checks every record: its start (the job's creation,
        resumes included, so never later than the harvest). A file is a
        snapshot (``None``); a local rebuild inherits the active date.
        """
        if self.mode == "full":
            return self.job.created_at
        if self.mode == "rebuild":
            active = self.store.active_generation(self.job.source_id)
            return active.visibility_checked_at if active is not None else None
        return None

    def _generation(self, ctx: JobContext, config: AppConfig) -> Generation:
        source = self.job.source_id
        if self.mode in NEW_GENERATION_MODES:
            number = ctx.generation
            if number is None:
                number = self.store.begin_generation(
                    source,
                    policy_revision=config.publication.revision,
                    fingerprint=fingerprint(config),
                    projection=canonical(projection_spec(config)),
                    visibility_checked_at=self._visibility_checked_at(),
                )
                ctx.progress(generation=number)
            return Generation(source, number)
        active = self.store.active_generation(source)
        if active is None:
            raise AppError(
                "no_active_generation",
                "Nothing published from this source yet: run a full synchronisation first",
                status_code=409,
            )
        if active.fingerprint != fingerprint(config):
            # Rows projected now would join rows projected with another
            # publication in one generation (I-15).
            raise AppError(
                "resync_required",
                "The publication changed since this source was synchronised: "
                "a full synchronisation (or a new upload) is needed",
                status_code=409,
            )
        ctx.progress(generation=active.gen_id)
        return Generation(source, active.gen_id)

    def _stored_checkpoint(self, gen: Generation) -> dict[str, Any] | None:
        row = (
            self.store.reader()
            .execute(
                "SELECT checkpoint FROM checkpoints WHERE source_id = ? AND gen_id = ?",
                (gen.source, gen.number),
            )
            .fetchone()
        )
        return json.loads(row[0]) if row is not None else None

    def _last_harvest(self, gen: Generation) -> str | None:
        value = (self._stored_checkpoint(gen) or {}).get("harvested_until")
        return str(value) if value else None

    def _resume_point(self, ctx: JobContext, gen: Generation) -> dict[str, Any]:
        """Where this job starts again: the store's checkpoint for its own generation.

        The store commits a checkpoint with the page it follows; the job's
        record is written after, and may lag behind after a crash. A
        generation in place is shared with earlier jobs: its checkpoint is
        theirs, so only the job's own record counts there.
        """
        if self.mode in NEW_GENERATION_MODES:
            stored = self._stored_checkpoint(gen)
            if stored is not None:
                return stored
        return json.loads(ctx.job.checkpoint) if ctx.job.checkpoint else {}

    # -- pages -------------------------------------------------------------

    def _oai_pages(self, gen: Generation, resume: dict[str, Any]) -> Iterator[_Page]:
        params = self.params
        config = self.config()
        from_ = resume.get("from")
        if self.mode == "incremental" and not resume:
            previous = self._last_harvest(gen)
            if previous:
                from app.importers.oaipmh import identify

                with self.client_factory() as client:
                    granularity = identify(str(params["url"]), client=client).get("granularity", "")
                from_ = incremental_from(previous, granularity, config.mirror.overlap_seconds)
        started = resume.get("started")
        with self.client_factory() as client:
            kwargs: dict[str, Any] = {}
            if self.sleep is not None:
                kwargs["sleep"] = self.sleep
            for page in harvest_pages(
                client,
                str(params["url"]),
                metadata_prefix=str(params.get("metadata_prefix") or "oai_dc"),
                set_spec=params.get("set_spec") or None,
                from_=from_,
                token=resume.get("token"),
                parser=_oai_parser(
                    str(params.get("parser") or "dc"),
                    str(params.get("marc_flavor") or "marc21"),
                ),
                **kwargs,
            ):
                started = started or page.response_date
                yield _Page(
                    page.upserts,
                    page.deletions,
                    {"token": page.token, "from": from_, "started": started},
                )

    def _koha_pages(self, gen: Generation, resume: dict[str, Any]) -> Iterator[_Page]:
        """Koha's records through its OAI-PMH server, in MARCXML (lot L5-d).

        A run that starts (not one that resumes) proves Koha's version
        first: D (a version that serves hidden records, or none readable,
        I-42) stops it before anything is read. It then chooses the
        MARCXML format by namespace and checks the operator's MARC flavour
        against the records (:mod:`app.sync.koha`). Every set is read, or
        the one the operator chose (the format samples included). Every
        page is checked against the flavour as well; a resumed run keeps
        the format it started with (the resumption token names it, and
        the set). A full run then asks again, by ``GetRecord``, for each
        record the active generation serves and the run did not read
        (:func:`app.sync.koha.still_served`, bounded in count and time):
        one still served, live and in the set, joins the new generation;
        the others are confirmed withdrawals. An incremental run reads
        Koha's deleted headers and asks nothing again.
        """
        from app.sync import koha

        params = self.params
        config = self.config()
        url = str(params["url"])
        flavour = str(params.get("marc_flavor") or "")
        if flavour not in koha.FLAVOURS:
            raise AppError(
                "invalid_configuration",
                "Confirm the MARC flavour of this Koha source (marc21 or unimarc)",
                {"scope": "koha"},
                status_code=409,
            )
        include_items = bool(params.get("include_items"))
        set_spec = params.get("set_spec") or None
        kwargs: dict[str, Any] = {}
        if self.sleep is not None:
            kwargs["sleep"] = self.sleep
        with self.client_factory() as client:
            prefix = resume.get("prefix")
            if not prefix:
                koha.refuse_unreadable(
                    koha.assess(
                        koha.KOHA, url, client=client, variant=flavour, budget=koha.CHECK_BUDGET
                    )
                )
                chosen = koha.choose_prefix(
                    client, url, include_items=include_items, set_spec=set_spec, **kwargs
                )
                koha.check_flavour(flavour, list(chosen.documents))
                prefix = chosen.prefix
            started = resume.get("started")
            if not resume.get("check"):
                from_ = resume.get("from")
                if self.mode == "incremental" and not resume:
                    previous = self._last_harvest(gen)
                    if previous:
                        from app.importers.oaipmh import identify

                        granularity = identify(url, client=client).get("granularity", "")
                        from_ = incremental_from(
                            previous, granularity, config.mirror.overlap_seconds
                        )
                for page in harvest_pages(
                    client,
                    url,
                    metadata_prefix=prefix,
                    set_spec=set_spec,
                    from_=from_,
                    token=resume.get("token"),
                    parser=koha.record_parser(include_items),
                    **kwargs,
                ):
                    koha.check_flavour(flavour, [doc for _rid, doc in page.upserts])
                    started = started or page.response_date
                    yield _Page(
                        page.upserts,
                        page.deletions,
                        {"token": page.token, "from": from_, "started": started, "prefix": prefix},
                    )
            if self.mode != "full":
                return
            # Every page is written: what the run did not read is known.
            absent = self._absent_from(gen)
            for found in koha.still_served(
                client,
                url,
                prefix,
                absent,
                include_items=include_items,
                set_spec=set_spec,
                **kwargs,
            ):
                koha.check_flavour(flavour, [doc for _rid, doc in found])
                yield _Page(found, [], {"check": True, "started": started, "prefix": prefix})

    def _atom_pages(self, gen: Generation, resume: dict[str, Any]) -> Iterator[_Page]:
        """AtoM's published descriptions through its OAI-PMH provider (lot L5-g).

        A run that starts (not one that resumes) assesses AtoM's level
        first: D stops it before anything is read (I-42). The records are
        read in ``oai_dc``, every set. AtoM lists no deletion
        (``deletedRecord=no``): a full run then asks again, by
        ``GetRecord``, for each description the active generation serves
        and the run did not read (:func:`app.sync.atom.still_served`,
        bounded in count and time); one still served, under the chosen
        set's root when the source reads one, joins the new generation,
        the others are confirmed withdrawals. An incremental run
        withdraws nothing.
        """
        from app.sync import atom

        params = self.params
        config = self.config()
        url = str(params["url"])
        kwargs: dict[str, Any] = {}
        if self.sleep is not None:
            kwargs["sleep"] = self.sleep
        with self.client_factory() as client:
            if not resume:
                atom.refuse_unreadable(atom.assess(url, client=client, budget=atom.CHECK_BUDGET))
            started = resume.get("started")
            if not resume.get("check"):
                from_ = resume.get("from")
                if self.mode == "incremental" and not resume:
                    previous = self._last_harvest(gen)
                    if previous:
                        from app.importers.oaipmh import identify

                        granularity = identify(url, client=client).get("granularity", "")
                        from_ = incremental_from(
                            previous, granularity, config.mirror.overlap_seconds
                        )
                for page in harvest_pages(
                    client,
                    url,
                    metadata_prefix=atom.PREFIX,
                    set_spec=params.get("set_spec") or None,
                    from_=from_,
                    token=resume.get("token"),
                    **kwargs,
                ):
                    started = started or page.response_date
                    yield _Page(
                        page.upserts,
                        page.deletions,
                        {"token": page.token, "from": from_, "started": started},
                    )
            if self.mode != "full":
                return
            # Every page is written: what the run did not read is known.
            absent = self._absent_from(gen)
            set_spec = params.get("set_spec") or None
            for found in atom.still_served(client, url, absent, set_spec=set_spec, **kwargs):
                yield _Page(found, [], {"check": True, "started": started})

    def _check_oai_source(self, resume: dict[str, Any]) -> None:
        """A generic OAI-PMH source recognised as a refused Koha is not read (I-42).

        Only an address on Koha's interface path is checked (Koha is not
        recognised elsewhere); any other one costs no request.
        """
        from app.sync import koha

        url = str(self.params["url"])
        if resume or not koha.on_interface_path(url):
            return
        with self.client_factory() as client:
            koha.check_generic_source(url, client=client)

    def _omeka_pages(self, gen: Generation, resume: dict[str, Any]) -> Iterator[_Page]:
        """The public items of an Omeka S installation (lot L4), read anonymously.

        Then, before anything is withdrawn, each record the active
        generation serves and this run did not read is asked for again
        by id: one the API still shows was skipped by a shifted page and
        joins the new generation; the others are confirmed withdrawals
        (:func:`app.sync.omeka.still_public`).
        """
        from app.sync import omeka

        kwargs: dict[str, Any] = {}
        if self.sleep is not None:
            kwargs["sleep"] = self.sleep
        url = str(self.params["url"])
        with self.client_factory() as client:
            vocabulary = omeka.Vocabulary(
                item_sets=omeka.public_item_sets(client, url, **kwargs),
                classes=omeka.resource_classes(client, url, **kwargs),
            )
            if not resume.get("check"):
                start = omeka.Position.from_dict(resume) if "page" in resume else None
                for position, items in omeka.item_pages(
                    client, url, vocabulary, start=start, **kwargs
                ):
                    yield _Page(items, [], position.as_dict())
            # Every page is written: what the run did not read is known.
            absent = self._absent_from(gen)
            for found in omeka.still_public(client, url, vocabulary, absent, **kwargs):
                yield _Page(found, [], {"check": True})

    def _collectiveaccess_pages(self, gen: Generation, resume: dict[str, Any]) -> Iterator[_Page]:
        """The public objects of a CollectiveAccess installation (lot L5-i, I-45).

        Read with the dedicated account kept in Silene's secrets for this
        source (never in the job's parameters), ``checkAccess`` always
        sent and every row's ``access`` read again
        (:mod:`app.sync.collectiveaccess`): an object outside the public
        codes fails the run before anything is activated. A run that
        starts assesses the level first (D stops it, I-42). Then, before
        anything is withdrawn, each record the active generation serves
        and this run did not read is asked for again by id
        (:func:`app.sync.collectiveaccess.still_public`).
        """
        from app.importers.source_credentials import load_credential
        from app.sync import collectiveaccess as ca
        from app.sync.koha import refuse_unreadable

        params = self.params
        url = str(params["url"])
        credential = load_credential(int(params["source"]), str(params["source_created_at"]), url)
        public = ca.public_codes(params.get("public_codes"))
        with self.client_factory() as client:
            session = ca.Session(client, url, credential)
            if not resume:
                refuse_unreadable(ca.assess(session))
            if not resume.get("check"):
                start = ca.Position.from_dict(resume) if "start" in resume else None
                seen = self._held_by(gen)
                for position, objects in ca.object_pages(session, public, start=start, seen=seen):
                    yield _Page(objects, [], position.as_dict())
            # Every page is written: what the run did not read is known.
            absent = self._absent_from(gen)
            for found in ca.still_public(session, public, absent):
                yield _Page(found, [], {"check": True})

    def _sru_pages(self, gen: Generation, resume: dict[str, Any]) -> Iterator[_Page]:
        """Every record of one SRU database (lot L5-a, decision I-40).

        The explain gives the version and the schema; ``cql.allRecords``
        lists the database page by page, and the count read must equal
        ``numberOfRecords`` (:func:`app.sync.sru.record_pages`). A record
        read twice means the database moved, two different records under
        one identifier that it is not unique (:class:`app.sync.sru.Listed`):
        either way nothing is withdrawn. Then,
        with an identifier index chosen, each published record the run did
        not read is asked for again (:func:`app.sync.sru.still_present`);
        without one, the count concordance is the proof and the records
        not read are withdrawn by difference.
        """
        from app.connectors.errors import ConnectorError
        from app.sync import sru
        from app.sync.harvest import NO_SET, SETS_FIELD

        kwargs: dict[str, Any] = {}
        if self.sleep is not None:
            kwargs["sleep"] = self.sleep
        url = str(self.params["url"])
        fmt = sru.check_record_format(self.params.get("record_format"))
        index = sru.check_index(self.params.get("id_index"))
        database = sru.database_name(url)
        sets = [database] if database else [NO_SET]
        with self.client_factory() as client:
            info = sru.explain(client, url, **kwargs)
            schema = info.schema_for(fmt)
            if index is not None and not info.announces(index):
                raise ConnectorError(
                    "invalid_configuration",
                    f"The SRU server's explain does not announce the identifier index {index}",
                    {"scope": "sru", "index": index},
                )
            spoken = {"version": info.version, "schema": schema.name}
            if resume and any(resume.get(k, v) != v for k, v in spoken.items()):
                raise AppError(
                    "source_changed",
                    "The SRU server changed its version or schema since this run started: "
                    "nothing was withdrawn; run the synchronisation again",
                    {"scope": "sru", **spoken},
                    status_code=409,
                )
            if not resume.get("check"):
                start = sru.Position.from_dict(resume) if "start" in resume else None
                listed = sru.Listed(fmt, self._held_by(gen))
                for page in sru.record_pages(client, url, info, fmt, start=start, **kwargs):
                    listed.add(page.documents)
                    for _rid, doc in page.documents:
                        doc[SETS_FIELD] = list(sets)
                    yield _Page(
                        page.documents,
                        [],
                        {**page.position.as_dict(), **spoken},
                        skipped=page.without_id,
                    )
            if index is None:
                return  # the count matched: what was not read is withdrawn
            absent = self._absent_from(gen)
            probe = self._one_held(gen)
            for found in sru.still_present(
                client, url, info, fmt, index, absent, probe=probe, **kwargs
            ):
                for _rid, doc in found:
                    doc[SETS_FIELD] = list(sets)
                yield _Page(found, [], {"check": True, **spoken})

    def _held_by(self, gen: Generation) -> set[str]:
        """Records ``gen`` already holds (a resumed run must not read them again)."""
        rows = self.store.reader().execute(
            "SELECT source_record_id FROM documents WHERE gen_id = ? AND source_id = ?",
            (gen.number, gen.source),
        )
        return {str(r[0]) for r in rows}

    def _one_held(self, gen: Generation) -> str | None:
        row = (
            self.store.reader()
            .execute(
                "SELECT source_record_id FROM documents WHERE gen_id = ? AND source_id = ? "
                "ORDER BY rowid LIMIT 1",
                (gen.number, gen.source),
            )
            .fetchone()
        )
        return str(row[0]) if row is not None else None

    def _absent_from(self, gen: Generation) -> list[str]:
        """Records the active generation serves that ``gen`` does not hold."""
        active = self.store.active_generation(gen.source)
        if active is None or active.gen_id == gen.number:
            return []
        rows = self.store.reader().execute(
            "SELECT source_record_id FROM documents WHERE gen_id = ? AND source_id = ? "
            "EXCEPT SELECT source_record_id FROM documents WHERE gen_id = ? AND source_id = ?",
            (active.gen_id, gen.source, gen.number, gen.source),
        )
        return [str(r[0]) for r in rows]

    def _file_pages(self, resume: dict[str, Any]) -> Iterator[_Page]:
        # Read back from the state database: only a file staged here (OPS-01).
        path = staged_file(self.params["file_path"])
        if not path.is_file():
            raise AppError(
                "invalid_file", "The uploaded file is no longer available", status_code=409
            )
        # Read as a stream, never whole in memory (up to 200 MiB).
        records: Iterator[tuple[str, dict[str, Any]]] = iter_path(
            str(self.params["file_format"]),
            path,
            marc_flavor=str(self.params.get("marc_flavor") or "marc21"),
            csv_encoding=self.params.get("csv_encoding"),
        )
        offset = int(resume.get("offset", 0))
        records = islice(records, offset, None)
        size = self.config().mirror.page_size
        while True:
            batch = list(islice(records, size))
            if not batch:
                return
            offset += len(batch)
            yield _Page(batch, [], {"offset": offset})

    # -- the task ----------------------------------------------------------

    def _check_projection(self, built_with: str) -> None:
        """Stop at a page boundary once a revision made the job incompatible (OPS-02)."""
        config = self.config()
        if not config.mirror_mode:
            raise AppError(
                "config_changed",
                "The configuration no longer reads the mirror: the synchronisation stopped",
                status_code=409,
            )
        if fingerprint(config) != built_with:
            raise AppError(
                "projection_changed",
                "The publication changed during the synchronisation: it will run again",
                status_code=409,
            )

    def run(self, ctx: JobContext) -> None:
        if self.params.get("connector") == "omeka_s" and self.mode not in {"full", "rebuild"}:
            raise AppError(
                "full_only",
                "An Omeka S source is synchronised in full: its API lists no deletions",
                status_code=400,
            )
        if self.params.get("connector") == "sru" and self.mode not in {"full", "rebuild"}:
            raise AppError(
                "full_only",
                "An SRU source is synchronised in full: SRU lists no changes or deletions",
                status_code=400,
            )
        if self.params.get("connector") == "collectiveaccess" and self.mode not in {
            "full",
            "rebuild",
        }:
            raise AppError(
                "full_only",
                "A CollectiveAccess source is synchronised in full: its GraphQL search lists "
                "no deletions",
                status_code=400,
            )
        config = self.config()
        built_with = fingerprint(config)
        self.store.sync_serving(
            config.publication.status in SERVING_STATUSES,
            [c.id for c in config.publication.published_collections()],
        )
        writer = MirrorWriter(self.store, index_spec(config))
        gen = self._generation(ctx, config)
        others = self._held_elsewhere(gen)
        if self.mode == "rebuild":
            self._rebuild(ctx, config, writer, gen, built_with, others)
            return
        projector = Projector(config)
        resume = self._resume_point(ctx, gen)
        if resume.get("complete"):
            return  # every page was written before the interruption
        if "file_path" in self.params:
            pages = self._file_pages(resume)
        elif self.params.get("connector") == "omeka_s":
            pages = self._omeka_pages(gen, resume)
        elif self.params.get("connector") == "sru":
            pages = self._sru_pages(gen, resume)
        elif self.params.get("connector") == "koha":
            pages = self._koha_pages(gen, resume)
        elif self.params.get("connector") == "atom":
            pages = self._atom_pages(gen, resume)
        elif self.params.get("connector") == "collectiveaccess":
            pages = self._collectiveaccess_pages(gen, resume)
        else:
            self._check_oai_source(resume)
            pages = self._oai_pages(gen, resume)
        started = resume.get("started")
        for page in pages:
            ctx.check()
            self._check_projection(built_with)
            upserts: list[dict[str, Any]] = []
            deletions = list(page.deletions)
            excluded = 0
            invalid = page.skipped
            for rid, raw in page.upserts:
                outcome, value = projector.project(raw)
                if outcome == "ok":
                    upserts.append({"source_record_id": rid, **value})
                    continue
                if outcome == "excluded":
                    excluded += 1
                    # Out of the published scope now: a deletion, in every
                    # mode (I-7); an upsert keeps only what the file omits.
                    deletions.append(rid)
                else:
                    invalid += 1
            self._check_capacity(config, gen, len(upserts), others)
            checkpoint = json.dumps(page.checkpoint, sort_keys=True)
            result = writer.apply(
                gen,
                ChangeBatch(
                    upserts=tuple(upserts),
                    deletions=tuple(_expand_deletions(self.store, gen, deletions)),
                ),
                checkpoint=checkpoint,
            )
            ctx.progress(
                checkpoint=checkpoint,
                counters={
                    "read": len(page.upserts) + page.skipped,
                    "accepted": result.accepted,
                    "excluded": excluded,
                    "invalid": invalid + result.rejected,
                    "deleted": result.deleted,
                },
            )
            started = page.checkpoint.get("started", started)
        # The window is complete: the next incremental starts from here.
        done: dict[str, Any] = {"complete": True}
        if started:
            done["harvested_until"] = started
        writer.apply(gen, ChangeBatch(), checkpoint=json.dumps(done, sort_keys=True))

    def _rebuild(
        self,
        ctx: JobContext,
        config: AppConfig,
        writer: MirrorWriter,
        gen: Generation,
        built_with: str,
        others: int,
    ) -> None:
        """A new generation from the active one's records, with nothing fetched.

        Each stored record is read back through the live display approval
        and keeps only the live collections it belonged to; one in none of
        them is left out (a deletion once activated).
        """
        from app.adapters.mirror.records import MirrorRecordView
        from app.store.writer import COLLECTION_FIELD

        active = self.store.active_generation(self.job.source_id)
        if active is None:
            raise AppError("no_active_generation", "Nothing to rebuild", status_code=409)
        view = MirrorRecordView(config.publication)
        wanted = [c.id for c in config.publication.scope.collections]
        db = self.store.reader()
        resume = self._resume_point(ctx, gen)
        if resume.get("complete"):
            return
        after = int(resume.get("after", 0))
        size = config.mirror.page_size
        while True:
            ctx.check()
            self._check_projection(built_with)
            # Keyset paging: each page is an index range, never a skip.
            rows = db.execute(
                "SELECT rowid, source_record_id, record_json FROM documents WHERE gen_id = ? "
                "AND rowid > ? ORDER BY rowid LIMIT ?",
                (active.gen_id, after, size),
            ).fetchall()
            if not rows:
                break
            upserts: list[dict[str, Any]] = []
            excluded = 0
            for rowid, source_record_id, record_json in rows:
                held = {
                    str(r[0])
                    for r in db.execute(
                        "SELECT value FROM doc_values WHERE rowid = ? AND field = ?",
                        (rowid, COLLECTION_FIELD),
                    )
                }
                collections = [c for c in wanted if c in held]
                if not collections:
                    excluded += 1
                    continue
                record = view.map_record(json.loads(record_json)).model_dump(
                    mode="json", exclude_none=True
                )
                upserts.append(
                    {
                        "source_record_id": source_record_id,
                        "record": record,
                        "collections": collections,
                    }
                )
            after = int(rows[-1][0])
            self._check_capacity(config, gen, len(upserts), others)
            checkpoint = json.dumps({"after": after}, sort_keys=True)
            result = writer.apply(gen, ChangeBatch(upserts=tuple(upserts)), checkpoint=checkpoint)
            ctx.progress(
                checkpoint=checkpoint,
                counters={
                    "read": len(rows),
                    "accepted": result.accepted,
                    "excluded": excluded,
                    "invalid": result.rejected,
                    "deleted": 0,
                },
            )
        # What the source harvest last reached carries over (incrementals).
        previous = self._last_harvest(Generation(active.source_id, active.gen_id))
        done: dict[str, Any] = {"complete": True}
        if previous:
            done["harvested_until"] = previous
        writer.apply(gen, ChangeBatch(), checkpoint=json.dumps(done, sort_keys=True))

    def _held_elsewhere(self, gen: Generation) -> int:
        """Records the other sources publish: the store's capacity is shared.

        Counted once per job: one write job runs at a time (I-4).
        """
        row = (
            self.store.reader()
            .execute(
                "SELECT COUNT(*) FROM active_generation a JOIN documents d "
                "ON d.gen_id = a.gen_id WHERE a.source_id != ?",
                (gen.source,),
            )
            .fetchone()
        )
        return int(row[0])

    def _check_capacity(self, config: AppConfig, gen: Generation, adding: int, others: int) -> None:
        held = (
            self.store.reader()
            .execute("SELECT COUNT(*) FROM documents WHERE gen_id = ?", (gen.number,))
            .fetchone()[0]
        )
        if others + int(held) + adding > config.mirror.max_records:
            raise AppError(
                "mirror_full",
                f"The mirror holds at most {config.mirror.max_records} records (mirror.max_records)",
                status_code=409,
            )

    def validate(self, ctx: JobContext) -> None:
        if self.mode not in NEW_GENERATION_MODES or ctx.generation is None:
            return
        built = (
            self.store.reader()
            .execute("SELECT COUNT(*) FROM documents WHERE gen_id = ?", (ctx.generation,))
            .fetchone()[0]
        )
        previous = self.store.active_generation(self.job.source_id)
        if int(built) == 0 and previous is not None and previous.record_count > 0:
            # An empty result would unpublish everything: refuse it.
            raise AppError(
                "empty_generation",
                "The source returned no publishable record; the published set is kept",
                status_code=422,
            )

    def activate(self, ctx: JobContext) -> None:
        if self.mode in NEW_GENERATION_MODES and ctx.generation is not None:
            MirrorWriter(self.store, index_spec(self.config())).activate(
                Generation(self.job.source_id, ctx.generation)
            )
        self._discard_upload()

    def abandon(self, ctx: JobContext) -> None:
        number = ctx.generation
        if self.mode in NEW_GENERATION_MODES and number is not None:
            with contextlib.suppress(AppError):
                if self.store.generation(number).state in {"building", "ready"}:
                    self.store.fail(number)
        self._discard_upload()

    def _discard_upload(self) -> None:
        """No raw copy is kept once the job ends (I-8, SEC-04)."""
        path = self.params.get("file_path")
        if path and self.params.get("uploaded"):
            discard_staged(path)
