"""The simple Omeka S assistant of the admin UI (lot L4-d, spec V1 §5).

An operator who has an Omeka S site puts Silene in front of it in four
steps, without technical vocabulary:

1. **Address.** The site address (the installation, a public site under
   ``/s/<site>``, or its ``/api``) goes through the registry's detection,
   anonymous and bounded. Only a confirmed or probable Omeka S goes on;
   anything else is refused (``422 not_omeka_s``), with no fallback to
   another kind of source.
2. **Information to show.** On the first use of an address, the live
   configuration moves to mirror mode, unpublished (decision I-15), with
   Omeka's anonymous API declared as the public scope (decision I-6:
   ``verified_public_surface``), the registry's mapping profile and
   nothing approved for display (MAP-02); one ``omeka_s`` source is
   declared. The L4-c proposal (:mod:`app.mapping.service`) is shown on a
   sample with real records before and after; the operator ticks what to
   show. Rules and approvals apply together, through
   :func:`app.publication.service.apply_config`.
3. **Copy.** A full synchronisation of the source runs as a job; the page
   follows it. A record is copied with the approved fields only, so the
   copy comes after the choice (one read of the site, not two). A copy
   built for a choice changed since (it stops with
   ``projection_changed``, or was put in service with the old choice) is
   followed by a fresh one: the operator never sees their own change as
   a failure.
4. **Publication.** Once the copy matches the configuration, the status
   (private by default, INS-05) is applied through ``apply_config``.

What the assistant never does: replace a live publication read from a
search engine (``409 publication_in_service``), lift a suspension (SEC-05:
the same refusal, the dashboard's resume action lifts it), take over a
configuration that declares other sources (``409 other_sources_declared``),
approve a field on the operator's behalf, or log what a record holds.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.config.models import AppConfig, BackendConfig, QueryFieldsConfig
from app.connectors import detection
from app.dependencies import container
from app.errors import AppError
from app.jobs.executor import TERMINAL
from app.publication.models import SERVING_STATUSES, FieldUsage

OMEKA_KIND = "omeka_s"
PRODUCT = "omeka-s"
# How Silene knows what it reads from Omeka S is public (decision I-6).
EVIDENCE = (
    "Omeka S REST API read anonymously by Silene: public items, values and item sets only; "
    "private values, linked resources, o:title and media are never read (lot L4-b)"
)
# Structural fields: always part of a record, never a choice.
STRUCTURAL = ("id", "type")
# A shown text field is searchable as well: searching it reveals nothing
# that is not already displayed.
SEARCHABLE = frozenset({"title", "description", "creators", "contributors", "subjects"})
ACCESS_CHOICES: tuple[str, ...] = ("private", "partners", "public")
PREVIEW_RECORDS = 3
_RUNNING = frozenset({"queued", "running", "validating"})
# Error code of a copy stopped because the choice changed while it ran.
PROJECTION_CHANGED = "projection_changed"

Phase = Literal["none", "running", "paused", "unactivated", "failed", "done", "outdated"]


def probe_client() -> httpx.Client:
    """The anonymous client detection uses: bounded, no redirects (CON-03)."""
    budget = detection.ProbeBudget.from_env()
    return httpx.Client(
        timeout=budget.per_request_seconds,
        follow_redirects=False,
        headers={"User-Agent": "Silene"},
    )


# ---------------------------------------------------------------------------
# Step 1: address and detection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Detected:
    """An Omeka S installation: its address, the detection class, its version."""

    url: str
    detection_class: str
    version: str | None


def candidate_addresses(raw: str) -> list[str]:
    """Installation addresses to try for what the operator typed.

    ``…/api`` (or ``…/api/items``) is the installation's API; a public site
    lives under ``<installation>/s/<site>``. The address is normalised and
    checked first: no credentials, no query string (``400``).
    """
    from app.connectors.errors import ConnectorError

    try:
        target = detection.normalize_target(raw)
    except ConnectorError as exc:
        raise AppError(
            "invalid_parameter", exc.message, {"field": "address"}, status_code=400
        ) from None
    parts = urlsplit(target.url)
    segments = [s for s in parts.path.split("/") if s]
    if "api" in segments:
        segments = segments[: segments.index("api")]
    paths = ["/".join(segments)]
    if "s" in segments:
        paths.append("/".join(segments[: segments.index("s")]))
    urls: list[str] = []
    for path in paths:
        url = urlunsplit((parts.scheme, parts.netloc, f"/{path}" if path else "", "", ""))
        if url not in urls:
            urls.append(url)
    return urls


def detect_omeka(
    raw: str,
    client_factory: Callable[[], httpx.Client] | None = None,
    *,
    clock: Callable[[], float] = time.monotonic,
) -> Detected:
    """The Omeka S installation at ``raw``, or a refusal saying what answered.

    Every address tried shares one probe budget (CON-03): requests and
    seconds spent on ``…/s/<site>`` are not available to the installation.
    ``422 not_omeka_s`` carries ``found`` (the detection class),
    ``product`` (what answered, if anything) and, for an Omeka S outside
    the registry's supported range, its ``version``.
    """
    found: dict[str, Any] = {"found": "unknown", "product": None, "version": None}
    budget = detection.ProbeBudget.from_env()
    started = clock()
    sent = 0
    with (client_factory or probe_client)() as client:
        for url in candidate_addresses(raw):
            seconds = budget.total_seconds - (clock() - started)
            if sent >= budget.max_requests or seconds <= 0:
                break
            share = replace(budget, max_requests=budget.max_requests - sent, total_seconds=seconds)
            result = detection.detect(url, budget=share, client=client, clock=clock)
            sent += result.requests_made
            best = result.best
            if best is not None and best.product == PRODUCT:
                if best.detection_class in {"confirmed", "probable"}:
                    return Detected(url, best.detection_class, best.version)
                # ``unsupported``: an Omeka S outside the supported range.
                found = {"found": best.detection_class, "product": PRODUCT, "version": best.version}
            elif best is not None and found["product"] is None:
                found = {"found": best.detection_class, "product": best.product, "version": None}
            elif result.detection_class == "auth_required" and found["found"] == "unknown":
                found["found"] = "auth_required"
    raise AppError(
        "not_omeka_s",
        "This address does not answer as an Omeka S site of a supported version",
        found,
        status_code=422,
    )


# ---------------------------------------------------------------------------
# What the assistant may take over
# ---------------------------------------------------------------------------


def engine_publication(live: AppConfig) -> bool:
    """A publication read from a search engine is live (or suspended)."""
    return not live.mirror_mode and live.publication.status != "unpublished"


def refuse_suspended(live: AppConfig) -> None:
    """``409 publication_in_service`` while publication is suspended (SEC-05).

    Only the dashboard's resume action (or ``POST
    /admin/v1/publication/resume``) lifts a suspension: publishing from
    the assistant would bypass it.
    """
    if live.publication.status == "suspended":
        raise AppError(
            "publication_in_service",
            "Publication is suspended: this assistant does not lift a suspension; "
            "resume the publication from the dashboard",
            {"status": "suspended"},
            status_code=409,
        )


def refuse_engine_publication(live: AppConfig) -> None:
    if engine_publication(live):
        raise AppError(
            "publication_in_service",
            "Silene already publishes a collection read from a search engine: this "
            "assistant does not replace it",
            {"status": live.publication.status},
            status_code=409,
        )


def _other_sources(keep: int | None = None, url: str | None = None) -> list[Any]:
    return [
        s
        for s in container.store.list_import_sources()
        if s.id != keep and not (url is not None and s.kind == OMEKA_KIND and s.url == url)
    ]


def _refuse_other_sources(others: list[Any]) -> None:
    if others:
        raise AppError(
            "other_sources_declared",
            "Silene already has other sources: this assistant sets up a single Omeka S site",
            {"sources": [s.id for s in others]},
            status_code=409,
        )


def _existing_source(url: str) -> Any | None:
    return next(
        (s for s in container.store.list_import_sources() if s.kind == OMEKA_KIND and s.url == url),
        None,
    )


def resumable(live: AppConfig) -> Any | None:
    """The assistant's source when the configuration holds it alone."""
    if not live.mirror_mode:
        return None
    sources = container.store.list_import_sources()
    if len(sources) == 1 and sources[0].kind == OMEKA_KIND and sources[0].url:
        return sources[0]
    return None


def _prepared(live: AppConfig) -> AppConfig:
    """``live`` in mirror mode, unpublished, Omeka's API as the public scope.

    The registry's mapping profile is the starting mapping; nothing is
    approved for display (MAP-02); the engine's query translations go.
    """
    from app.mapping.service import mapping_profile

    _profile, rules = mapping_profile(OMEKA_KIND)
    payload = live.model_dump(mode="python")
    payload["backend"] = BackendConfig(type="mirror").model_dump(mode="python")
    payload["query_fields"] = QueryFieldsConfig().model_dump(mode="python")
    payload["mapping"] = {name: rule.model_dump() for name, rule in rules.items()}
    publication = payload["publication"]
    publication.update(
        {
            "status": "unpublished",
            "resume_status": None,
            "suspension_reason": None,
            "level_override": None,
            "fields": {},
            "scope": {
                "collections": [{"id": "main", "label": "Omeka S", "predicate": None}],
                "visibility": {"strategy": "verified_public_surface", "evidence": EVIDENCE},
            },
        }
    )
    return AppConfig.model_validate(payload)


def connect(detected: Detected) -> Any:
    """Declare the Omeka S source of ``detected``; the source.

    The first time, the configuration is prepared (:func:`_prepared`);
    coming back with the same address resumes the source as it stands,
    whatever the publication status: fields and copies may change while
    publication is suspended, but only the dashboard lifts the suspension
    (:func:`publish` refuses).
    """
    from app.publication.service import apply_config

    live = container.config_manager.config
    refuse_engine_publication(live)
    with container.jobs.sources_lock:
        _refuse_other_sources(_other_sources(url=detected.url))
        existing = _existing_source(detected.url)
        if live.mirror_mode and existing is not None:
            return existing
        if live.publication.status != "unpublished":
            raise AppError(
                "publication_in_service",
                "Silene already publishes a collection: this assistant does not replace it",
                {"status": live.publication.status},
                status_code=409,
            )
        apply_config(_prepared(live), base=live)
        if existing is not None:
            return existing
        label = f"Omeka S {detected.version}" if detected.version else "Omeka S"
        return container.store.add_import_source(
            label=label,
            kind=OMEKA_KIND,
            url=detected.url,
            metadata_prefix=None,
            set_spec=None,
        )


def wizard_source(source_id: int) -> Any:
    """The assistant's source: ``404`` unknown, ``409`` otherwise unusable."""
    live = container.config_manager.config
    if not live.mirror_mode:
        container.refuse_imports()
    src = container.store.get_import_source(source_id)
    if src is None or src.kind != OMEKA_KIND or not src.url:
        raise AppError(
            "not_found",
            "This Omeka S site is not set up in Silene",
            {"source_id": source_id},
            status_code=404,
        )
    _refuse_other_sources(_other_sources(keep=src.id))
    return src


# ---------------------------------------------------------------------------
# Step 2: information to show
# ---------------------------------------------------------------------------


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(_text(v) for v in value if v not in (None, "", [], {}))
    if isinstance(value, dict):
        return "; ".join(f"{k}: {_text(v)}" for k, v in value.items())
    return "" if value is None else str(value)


def _rows(doc: dict[str, Any] | None) -> list[tuple[str, str]]:
    """A source document as ``(name, text)`` rows; nested terms flattened once."""
    rows: list[tuple[str, str]] = []
    for key, value in (doc or {}).items():
        if isinstance(value, dict):
            rows.extend((str(k), _text(v)) for k, v in value.items())
        else:
            rows.append((str(key), _text(value)))
    return [(k, v) for k, v in rows if v]


def _value(record: dict[str, Any] | None, dotted: str) -> str:
    node: Any = record or {}
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return ""
        node = node.get(part)
    return _text(node)


@dataclass(frozen=True)
class Choice:
    """A piece of information the operator may show."""

    field: str
    category: str
    shown: bool


@dataclass(frozen=True)
class Preview:
    choices: list[Choice]
    undecided: list[str]
    missing: list[str]
    records: list[dict[str, Any]]
    sampled: int
    invalid: int


def _proposal(src: Any, live: AppConfig) -> dict[str, Any]:
    from app.admin_api.imports import pull_params
    from app.mapping.sample import DEFAULT_LIMIT
    from app.mapping.service import propose_for_source

    return propose_for_source(src.id, src.kind, pull_params(src), live, DEFAULT_LIMIT)


def preview(src: Any) -> Preview:
    """The proposal on a fresh sample: choices, and records before/after."""
    live = container.config_manager.config
    return _preview_of(_proposal(src, live), live)


def _preview_of(proposal: dict[str, Any], live: AppConfig) -> Preview:
    choices: list[Choice] = []
    undecided: list[str] = []
    missing: list[str] = []
    for item in proposal["proposal"]:
        name = item["public_field"]
        if name in STRUCTURAL:
            continue
        if item["rule"] is not None:
            shown = name in live.publication.fields and live.publication.displays(name)
            choices.append(Choice(name, item["category"], shown))
        elif item["category"] == "ambiguous":
            undecided.append(name)
        else:
            missing.append(name)
    records = [
        {
            "before": _rows(pair["before"]),
            "after": [(c.field, _value(pair["after"], c.field)) for c in choices],
        }
        for pair in proposal["preview"]
        if pair["status"] == "ok"
    ][:PREVIEW_RECORDS]
    return Preview(
        choices=choices,
        undecided=undecided,
        missing=missing,
        records=records,
        sampled=int(proposal["sampled"]),
        invalid=int(proposal["validation"]["invalid"]),
    )


class ChoiceRefused(Exception):
    """A refused choice, with the proposal already read from the site.

    The page shows it again as it is: a refusal never reads the site a
    third time (the proposal and :func:`~app.mapping.service.apply_mapping`
    each read a sample).
    """

    def __init__(self, error: AppError, preview: Preview) -> None:
        super().__init__(error.message)
        self.error = error
        self.preview = preview


def choose(src: Any, shown: list[str]) -> list[str]:
    """Apply the proposed rules of ``shown`` (and the structural ones), approved
    for display; queue the copy when the store does not match. Warnings.

    A refusal once the site was sampled is a :class:`ChoiceRefused`.
    """
    from app.admin_api.imports import pull_params
    from app.mapping.service import apply_mapping

    wanted = list(dict.fromkeys(shown))
    if not wanted:
        raise AppError(
            "invalid_parameter",
            "Choose at least one piece of information to show",
            {"field": "show"},
            status_code=400,
        )
    live = container.config_manager.config
    proposal = _proposal(src, live)
    try:
        rules = {
            item["public_field"]: item["rule"]
            for item in proposal["proposal"]
            if item["rule"] is not None
        }
        offered = [name for name in rules if name not in STRUCTURAL]
        unknown = [name for name in wanted if name not in offered]
        if unknown:
            raise AppError(
                "invalid_parameter",
                "This information cannot be shown from this site",
                {"field": "show", "values": unknown},
                status_code=400,
            )
        mapped = {name: rules[name] for name in (*STRUCTURAL, *wanted) if name in rules}
        approvals = {name: FieldUsage(display=True, search=name in SEARCHABLE) for name in wanted}
        result = apply_mapping(src.kind, pull_params(src), mapped, live, approvals=approvals)
    except AppError as exc:
        raise ChoiceRefused(exc, _preview_of(proposal, live)) from None
    # A copy running with the previous choice stops at its next page
    # (``projection_changed``); :func:`follow_copy` queues the fresh one.
    ensure_copy(src)
    return list(result["warnings"])


# ---------------------------------------------------------------------------
# Step 3: the copy
# ---------------------------------------------------------------------------


def store_matches(src: Any) -> bool:
    """The source's active generation is servable with the live configuration."""
    from app.sync.projection import expired_generations, fingerprint

    live = container.config_manager.config
    generation = container.mirror_store.active_generation(f"source-{src.id}")
    if generation is None or generation.fingerprint != fingerprint(live):
        return False
    return not expired_generations(live, [generation])


def _unactivated(job: Any) -> bool:
    """A ``ready`` job nothing is putting in service.

    The executor activates a job in the same pass that built it; when the
    activation fails it records why and leaves the job ``ready`` (a job
    queued without ``auto_activate`` waits there for an operator). A
    ``ready`` job with neither is being activated right now.
    """
    return job.state == "ready" and (bool(job.errors) or not job.auto_activate)


def _superseded(job: Any) -> bool:
    """A finished copy built for a choice that changed since it started."""
    return job.state == "activated" or (
        job.state == "failed" and job.error_code == PROJECTION_CHANGED
    )


def ensure_copy(src: Any, *, follow_up: bool = False) -> None:
    """Queue a full copy unless one is under way or the store already matches.

    With ``follow_up``, only after a copy that the choice superseded
    (:func:`_superseded`): a copy that failed for another reason, or that
    an operator cancelled, is run again by the operator.
    """
    from app.admin_api.imports import submit_source

    latest = _latest_job(src)
    if latest is not None and (latest.state not in TERMINAL or latest.resumable):
        return
    if store_matches(src):
        return
    if follow_up and (latest is None or not _superseded(latest)):
        return
    submit_source(src, "full")


def follow_copy(src: Any) -> CopyState:
    """Where the copy stands, once a superseded copy has its successor."""
    # Queued meanwhile (scheduler), or the store is off: the state says so.
    with contextlib.suppress(AppError):
        ensure_copy(src, follow_up=True)
    return copy_state(src)


def copy_again(src: Any) -> None:
    """Queue a full copy; a copy left ``ready`` and never activated goes first."""
    from app.admin_api.imports import submit_source

    with container.jobs.sources_lock:
        latest = _latest_job(src)
        if latest is not None and _unactivated(latest):
            container.jobs.cancel(latest.id)
        submit_source(src, "full")


def _latest_job(src: Any) -> Any | None:
    jobs = container.jobs.repository.for_source(f"source-{src.id}", 1)
    return jobs[0] if jobs else None


@dataclass(frozen=True)
class CopyState:
    phase: Phase
    read: int
    accepted: int
    excluded: int
    invalid: int
    error_code: str | None


def copy_state(src: Any) -> CopyState:
    """Where the copy stands, from its latest job and the store."""
    job = _latest_job(src)
    counters: dict[str, int] = dict(job.counters) if job is not None else {}
    phase: Phase
    if job is None:
        phase = "done" if store_matches(src) else "none"
    elif job.state in _RUNNING:
        phase = "running"
    elif job.state == "ready":
        phase = "unactivated" if _unactivated(job) else "running"
    elif job.resumable:
        phase = "paused"
    elif job.state in {"failed", "cancelled"}:
        phase = "failed"
    else:
        phase = "done" if store_matches(src) else "outdated"
    return CopyState(
        phase=phase,
        read=int(counters.get("read", 0)),
        accepted=int(counters.get("accepted", 0)),
        excluded=int(counters.get("excluded", 0)),
        invalid=int(counters.get("invalid", 0)),
        error_code=_error_code(job, phase),
    )


def _error_code(job: Any, phase: Phase) -> str | None:
    if job is None:
        return None
    if phase == "failed":
        return str(job.error_code) if job.error_code else None
    if phase == "unactivated" and job.errors:
        return str(job.errors[-1].get("code") or "") or None
    return None


# ---------------------------------------------------------------------------
# Step 4: publication
# ---------------------------------------------------------------------------


def published_count(src: Any) -> int:
    generation = container.mirror_store.active_generation(f"source-{src.id}")
    return generation.record_count if generation is not None else 0


def require_ready(src: Any) -> None:
    """``409 sync_pending`` until the copy matches; ``409 mirror_empty`` if empty."""
    if not store_matches(src):
        raise AppError(
            "sync_pending",
            "The copy of the site with the information you chose is not finished",
            {"source_id": src.id},
            status_code=409,
        )
    if published_count(src) == 0:
        raise AppError(
            "mirror_empty",
            "The copy holds no public item: there is nothing to publish",
            {"source_id": src.id},
            status_code=409,
        )


def publish(src: Any, access: str) -> AppConfig:
    """Apply ``access`` as the publication status, once the copy is ready."""
    from app.publication.service import apply_config

    if access not in ACCESS_CHOICES:
        raise AppError(
            "invalid_parameter",
            "Choose who may use the API",
            {"field": "access"},
            status_code=400,
        )
    live = container.config_manager.config
    refuse_suspended(live)
    require_ready(src)
    payload = live.model_dump(mode="python")
    payload["publication"].update(
        {"status": access, "resume_status": None, "suspension_reason": None}
    )
    apply_config(AppConfig.model_validate(payload), base=live)
    return container.config_manager.config


def first_public_id(src: Any) -> str | None:
    """One identifier the public API now serves, to try it."""
    row = (
        container.mirror_store.reader()
        .execute(
            "SELECT d.public_id FROM documents d JOIN active_generation a "
            "ON a.gen_id = d.gen_id AND a.source_id = d.source_id "
            "WHERE d.source_id = ? ORDER BY d.rowid LIMIT 1",
            (f"source-{src.id}",),
        )
        .fetchone()
    )
    return str(row[0]) if row is not None else None


def serving(live: AppConfig) -> bool:
    return live.publication.status in SERVING_STATUSES
