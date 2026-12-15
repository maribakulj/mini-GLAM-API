"""Screen 5: the verification of the candidate configuration (spec V1 §5.2; INS-11, INS-12).

Every check runs on the *candidate* configuration, whole (the live one
with the access chosen at screen 4), against the copy Silene would serve:
not a raw read of the source (INS-12). The report is bound to the
candidate's fingerprint (:func:`draft_fingerprint`): the configuration,
the source and the generation of the copy. Any change of source, mapping
or policy changes it, and the go-live (screen 6) refuses a verification
made for another fingerprint (INS-11). Warnings do not block, but the
operator accepts them apart, for that fingerprint.

Blocking: a valid candidate; a declared visibility; at least one
published collection; a copy that matches the configuration and whose
visibility is fresh (I-6); a stable identifier; records to publish (or
collections accepted empty); a real search, a facet count where facets
are approved, and the lookup of one record, through the publication
policy of the candidate. Warnings: records set aside by the copy,
records outside every collection, a key still to create.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.admin_ui.assistant import copy as copying
from app.admin_ui.assistant.publication import candidate
from app.admin_ui.assistant.state import AssistantState
from app.config.models import AppConfig
from app.dependencies import container
from app.errors import AppError

SAMPLE = 3


@dataclass(frozen=True)
class Line:
    """One check: ``key`` names its text (``assistant.verify.<key>``)."""

    key: str
    ok: bool
    blocking: bool
    value: str | None = None


@dataclass
class Report:
    fingerprint: str
    at: str
    lines: list[Line] = field(default_factory=list)
    sample: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(line.ok for line in self.lines if line.blocking)

    @property
    def warnings(self) -> list[str]:
        return [line.key for line in self.lines if not line.blocking and not line.ok]

    def as_dict(self) -> dict[str, Any]:
        return {
            "fingerprint": self.fingerprint,
            "at": self.at,
            "passed": self.passed,
            "warnings": self.warnings,
            "lines": [asdict(line) for line in self.lines],
            "sample": list(self.sample),
        }


def draft_fingerprint(src: Any, live: AppConfig, access: str | None) -> str | None:
    """The fingerprint a verification is bound to; ``None`` while no access is chosen."""
    if access is None:
        return None
    try:
        cand = candidate(live, access)
    except AppError:
        return None
    config = cand.model_dump(mode="json")
    # Moves with every change of the publication block: not part of it.
    config["publication"].pop("revision", None)
    generation = container.mirror_store.active_generation(f"source-{src.id}")
    payload = {
        "config": config,
        "source": {"id": src.id, "kind": src.kind, "url": src.url},
        "generation": generation.gen_id if generation is not None else None,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _word(record: dict[str, Any], fields: list[str]) -> str | None:
    """A word of a searchable field of ``record``, to search it back."""
    for name in fields:
        value = record.get(name)
        texts = value if isinstance(value, list) else [value]
        for text in texts:
            if not isinstance(text, str):
                continue
            for word in text.split():
                clean = "".join(ch for ch in word if ch.isalnum())
                if len(clean) >= 3:
                    return clean
    return None


@dataclass
class Probe:
    """What a real read through the publication policy found."""

    lookup: bool = False
    search: bool = False
    facets: bool | None = None  # ``None``: no facet approved
    titles: list[str] = field(default_factory=list)
    record_id: str | None = None


def probe(config: AppConfig, adapter: Any, record_id: str | None) -> Probe:
    """Look a record up, search a word of it, count facets: as the public API would."""
    from app.publication.policy import PublicationPolicy
    from app.schemas.query import NormalizedQuery

    found = Probe(record_id=record_id)
    if record_id is None:
        return found
    policy = PublicationPolicy(config)
    scope = policy.scope()
    record = adapter.get_record(record_id, scope)
    found.lookup = record is not None
    if record is None:
        return found
    searchable = config.effective_search_fields()
    word = _word(record, [str(f) for f in config.publication.uses("search")])
    query = NormalizedQuery(q=word if searchable and word else None, page=1, page_size=SAMPLE)
    page = adapter.search(policy.authorize(query))
    found.search = page.total >= 1
    found.titles = [str(d.get("title") or d.get("id") or "")[:200] for d in page.documents]
    facets = config.publication.allowed_facets()
    if facets:
        counts = adapter.get_facets(
            policy.authorize(NormalizedQuery(page=1, page_size=1, facets=facets[:3]))
        )
        found.facets = any(bool(v) for v in counts.values())
    return found


def _keys_ready(access: str) -> bool:
    """A key the access needs exists (private: preview; partners: any partner key)."""
    for key in container.store.list_api_keys():
        if key.status != "active" or key.role == "admin":
            continue
        if access == "partners" or "preview" in key.capabilities:
            return True
    return False


def verify(src: Any, state: AssistantState) -> Report:
    """Run every check of screen 5 on the candidate; the report (not saved)."""
    from app.adapters.mirror.adapter import MirrorAdapter

    live = container.config_manager.config
    access = state.access
    fingerprint = draft_fingerprint(src, live, access) or ""
    report = Report(fingerprint=fingerprint, at=datetime.now(timezone.utc).isoformat())
    lines = report.lines
    if access is None:
        lines.append(Line("access", False, True))
        return report
    try:
        cand = candidate(live, access)
    except AppError as exc:
        lines.append(Line("candidate", False, True, exc.code))
        return report
    lines.append(Line("candidate", True, True))
    lines.append(
        Line("visibility", cand.publication.scope.visibility.strategy != "undeclared", True)
    )
    published = cand.publication.published_collections()
    lines.append(Line("collections", bool(published), True, str(len(published))))
    ready = copying.store_matches(src)
    lines.append(Line("copy", ready, True))
    lines.append(Line("identifier", "id" in cand.mapping, True))
    count = copying.published_count(src) if ready else None
    empty_accepted = bool(published) and all(c.id in state.accepted_empty for c in published)
    if count == 0 and empty_accepted:
        lines.append(Line("records_empty", False, False, "0"))
    else:
        lines.append(Line("records", bool(count), True, str(count or 0)))
    if ready and count:
        found = probe(cand, MirrorAdapter(container.mirror_store), copying.first_public_id(src))
        lines.append(Line("lookup", found.lookup, True))
        lines.append(Line("search", found.search, True))
        if found.facets is not None:
            lines.append(Line("facets", found.facets, True))
        report.sample = found.titles
    job = copying.latest_job(src)
    counters = dict(job.counters) if job is not None else {}
    invalid = int(counters.get("invalid", 0))
    excluded = int(counters.get("excluded", 0))
    lines.append(Line("invalid", invalid == 0, False, str(invalid)))
    lines.append(Line("excluded", excluded == 0, False, str(excluded)))
    if access in {"private", "partners"}:
        lines.append(Line(f"keys_{access}", _keys_ready(access), False))
    return report


def save(state: AssistantState, report: Report) -> None:
    state.verification = report.as_dict()
    if state.warnings_accepted != report.fingerprint:
        state.warnings_accepted = None


@dataclass(frozen=True)
class Readiness:
    """Whether screen 6 may publish, and if not, why (INS-11)."""

    ok: bool
    reason: str | None
    fingerprint: str | None


def readiness(src: Any, state: AssistantState, live: AppConfig | None = None) -> Readiness:
    """Whether the verification holds for ``live`` (default: the live configuration)."""
    live = live if live is not None else container.config_manager.config
    current = draft_fingerprint(src, live, state.access)
    done = state.verification
    if state.access is None or current is None:
        return Readiness(False, "access", current)
    if not done:
        return Readiness(False, "not_verified", current)
    if done.get("fingerprint") != current:
        return Readiness(False, "stale", current)
    if not done.get("passed"):
        return Readiness(False, "failed", current)
    if done.get("warnings") and state.warnings_accepted != current:
        return Readiness(False, "warnings", current)
    return Readiness(True, None, current)
