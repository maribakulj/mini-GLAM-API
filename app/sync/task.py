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

* ``full`` (OAI) and ``replace`` (file) build a new generation, activated
  when complete: what it no longer holds is deleted (tombstoned if served);
* ``incremental`` (OAI) and ``upsert`` (file) write in place on the active
  generation; only ``status="deleted"`` deletes, a file upsert never does.

Counters: read, accepted, excluded, invalid, deleted.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any

import httpx

from app.config.models import AppConfig
from app.connectors.contracts import ChangeBatch, Generation
from app.errors import AppError
from app.jobs.executor import Job, JobContext
from app.mappers.schema_mapper import SchemaMapper
from app.store.mirror import MirrorStore
from app.store.writer import IndexSpec, MirrorWriter
from app.sync.files import iter_file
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
        pattern = rid.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "#%"
        rows = db.execute(
            "SELECT source_record_id FROM documents WHERE gen_id = ? AND source_id = ? "
            "AND source_record_id LIKE ? ESCAPE '\\'",
            (gen.number, gen.source, pattern),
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


class MirrorSyncTask:
    """The :class:`~app.jobs.executor.Task` for ``mirror_sync`` jobs."""

    def __init__(
        self,
        job: Job,
        *,
        store: MirrorStore,
        config: Callable[[], AppConfig],
        client_factory: Callable[[], httpx.Client] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.job = job
        self.store = store
        self.config = config
        self.client_factory = client_factory or (
            lambda: httpx.Client(timeout=30.0, follow_redirects=False)
        )
        self.sleep = sleep
        self.params = job.params
        self.mode = str(self.params.get("mode", "full"))
        if self.mode not in SYNC_MODES:
            raise AppError("invalid_parameter", f"Unknown sync mode: {self.mode}", status_code=400)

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

    def _last_harvest(self, gen: Generation) -> str | None:
        row = (
            self.store.reader()
            .execute(
                "SELECT checkpoint FROM checkpoints WHERE source_id = ? AND gen_id = ?",
                (gen.source, gen.number),
            )
            .fetchone()
        )
        if row is None:
            return None
        value = json.loads(row[0]).get("harvested_until")
        return str(value) if value else None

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

    def _file_pages(self, resume: dict[str, Any]) -> Iterator[_Page]:
        path = Path(str(self.params["file_path"]))
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise AppError(
                "invalid_file", "The uploaded file is no longer available", status_code=409
            ) from exc
        records = iter_file(
            str(self.params["file_format"]),
            data,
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
        if fingerprint(self.config()) != built_with:
            raise AppError(
                "projection_changed",
                "The publication changed during the synchronisation: it will run again",
                status_code=409,
            )

    def run(self, ctx: JobContext) -> None:
        config = self.config()
        built_with = fingerprint(config)
        writer = MirrorWriter(self.store, index_spec(config))
        gen = self._generation(ctx, config)
        if self.mode == "rebuild":
            self._rebuild(ctx, config, writer, gen, built_with)
            return
        projector = Projector(config)
        resume = json.loads(ctx.job.checkpoint) if ctx.job.checkpoint else {}
        is_file = "file_path" in self.params
        pages = self._file_pages(resume) if is_file else self._oai_pages(gen, resume)
        started = resume.get("started")
        for page in pages:
            ctx.check()
            self._check_projection(built_with)
            upserts: list[dict[str, Any]] = []
            deletions = list(page.deletions)
            excluded = invalid = 0
            for rid, raw in page.upserts:
                outcome, value = projector.project(raw)
                if outcome == "ok":
                    upserts.append({"source_record_id": rid, **value})
                    continue
                if outcome == "excluded":
                    excluded += 1
                    # Out of the published scope now: a deletion (I-7), except
                    # in an upsert, which never deletes (I-8).
                    if self.mode != "upsert":
                        deletions.append(rid)
                else:
                    invalid += 1
            self._check_capacity(config, gen, len(upserts))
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
                    "read": len(page.upserts),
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
        offset = int(json.loads(ctx.job.checkpoint).get("offset", 0)) if ctx.job.checkpoint else 0
        size = config.mirror.page_size
        while True:
            ctx.check()
            self._check_projection(built_with)
            rows = db.execute(
                "SELECT rowid, source_record_id, record_json FROM documents WHERE gen_id = ? "
                "ORDER BY rowid LIMIT ? OFFSET ?",
                (active.gen_id, size, offset),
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
            offset += len(rows)
            checkpoint = json.dumps({"offset": offset}, sort_keys=True)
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

    def _check_capacity(self, config: AppConfig, gen: Generation, adding: int) -> None:
        held = (
            self.store.reader()
            .execute("SELECT COUNT(*) FROM documents WHERE gen_id = ?", (gen.number,))
            .fetchone()[0]
        )
        if int(held) + adding > config.mirror.max_records:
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
            with contextlib.suppress(OSError):
                os.remove(str(path))
