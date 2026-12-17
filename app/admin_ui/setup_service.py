"""Setup wizard helpers (Sprint 14).

The wizard lives outside the declarative config: operators step through
four screens (landing → backend → source → mapping) and the draft is
persisted per-admin in ``setup_drafts``. Only the final step
(:func:`promote_draft_to_config`, Sprint 15) writes the configuration (a new revision).

Keeping the service thin on purpose:

- no FastAPI imports (so the logic is testable without a request);
- no ``container`` reference (so probes can hit a backend the active
  config does not know about);
- no template rendering (done by ``admin_ui/routes.py``).
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.adapters.base import BackendAdapter
from app.adapters.elasticsearch.adapter import ElasticsearchAdapter
from app.adapters.factory import build_adapter
from app.adapters.opensearch.adapter import OpenSearchAdapter
from app.adapters.solr.adapter import SUPPORTED_MAJOR_VERSIONS as SOLR_MAJORS, SolrAdapter
from app.adapters.source_load import with_live_ceiling
from app.config.credential_binding import bind_backend_credentials
from app.config.models import AppConfig, BackendAuthConfig, check_index_name, check_solr_name
from app.connectors import detection
from app.env import env_str
from app.errors import AppError
from app.logging import get_logger
from app.mappers.schema_mapper import SchemaMapper
from app.network.egress import AddressScope, Perimeter, source_client
from app.publication.models import (
    FIELD_USES,
    FieldUsage,
    PublicationConfig,
    default_field_usage,
)
from app.publication.policy import PublicationPolicy
from app.runtime_paths import get_secrets_dir, write_private_file
from app.schemas.query import NormalizedQuery
from app.storage.sqlite_store import SQLiteStore

logger = get_logger("silene.admin_ui.setup")


# Valid wizard steps in order.  Kept as a tuple so index math ("what is
# the next step after ``source``?") stays obvious and typo-proof.
WIZARD_STEPS: tuple[str, ...] = (
    "backend",
    "source",
    "mapping",
    "security",
    "exposure",
    "keys",
    "test",
    "done",
)


# Publication modes the wizard offers. ``private`` is the default
# (INS-05): only keys with the ``preview`` capability see the API.
PUBLICATION_MODES: tuple[str, ...] = ("private", "partners", "public")
VISIBILITY_STRATEGIES: tuple[str, ...] = ("field_predicate", "verified_public_surface")


def default_field_matrix(mapped: list[str]) -> dict[str, dict[str, bool]]:
    """Pre-checked uses for the mapped fields: the shipped defaults, nothing else.

    A field the defaults do not know (any new source field) starts with
    no approved use at all (TST-21).
    """
    defaults = default_field_usage()
    out: dict[str, dict[str, bool]] = {}
    for name in mapped:
        usage = defaults.get(name)
        out[name] = {use: bool(usage and getattr(usage, use)) for use in FIELD_USES}
    return out


# Heuristic: Silene public field → ordered list of backend field-name hints.
# First match wins. Used by :func:`propose_mapping` to pre-populate the
# mapping screen so operators rarely have to edit manually.
#
# Sprint 23: separate dictionaries per ``schema_profile`` so a museum
# deployment gets ``inventory_number`` / ``medium`` / ``dimensions``
# pre-filled from common backend column names, while a library keeps
# the lean default. ``custom`` returns nothing — the operator wants
# manual control.
_LIBRARY_MAPPING_HINTS: dict[str, tuple[str, ...]] = {
    "id": ("id", "identifier", "_id"),
    "type": ("type", "record_type", "doc_type"),
    "title": ("title", "name", "label", "dc_title"),
    "description": ("description", "abstract", "summary", "dc_description"),
    "creators": ("creator_csv", "creators", "creator", "author", "dc_creator"),
}
_MUSEUM_MAPPING_HINTS: dict[str, tuple[str, ...]] = {
    "id": ("inventory_no", "inventory_number", "object_id", "id", "identifier", "_id"),
    "type": ("object_type", "objectworktype", "type", "doc_type"),
    "title": ("title", "object_name", "appellation", "label"),
    "description": ("description", "object_description", "summary"),
    "creators": ("artist", "maker", "creator", "creators", "author"),
    "museum.inventory_number": ("inventory_no", "inventory_number", "accession_no"),
    "museum.artist": ("artist", "maker"),
    "museum.medium": ("medium", "materials_techniques", "support"),
    "museum.dimensions": ("dimensions", "measurements", "size"),
    "museum.acquisition_date": ("acquisition_date", "acquired", "date_acquired"),
    "museum.current_location": ("current_location", "location", "venue"),
    "links.iiif_manifest": ("iiif_manifest", "iiif", "manifest_url", "manifest"),
    "links.thumbnail": ("thumbnail", "image", "preview"),
}
_ARCHIVE_MAPPING_HINTS: dict[str, tuple[str, ...]] = {
    "id": ("unitid", "unit_id", "ref_code", "id", "identifier", "_id"),
    "type": ("level", "unit_level", "type", "doc_type"),
    "title": ("unittitle", "title", "label"),
    "description": ("scopecontent", "scope_content", "description", "abstract"),
    "creators": ("origination", "creator", "creators", "author"),
    # Sprint 26: archive-specific sub-block (EAD finding aids).
    "archive.unit_id": ("unitid", "unit_id", "ref_code"),
    "archive.unit_level": ("unit_level", "level"),
    "archive.extent": ("extent", "physdesc", "physical_description"),
    "archive.repository": ("repository", "holding_institution", "archive"),
    "archive.scope_content": ("scopecontent", "scope_content", "abstract"),
    "archive.access_conditions": ("accessrestrict", "access_conditions", "access"),
    "archive.parent_id": ("parent_id", "parent"),
}
# Backwards-compat alias for callers (and the S14 test) that import
# the original symbol name. Library is the lossless default.
_MAPPING_HINTS = _LIBRARY_MAPPING_HINTS

_HINTS_BY_PROFILE: dict[str, dict[str, tuple[str, ...]]] = {
    "library": _LIBRARY_MAPPING_HINTS,
    "museum": _MUSEUM_MAPPING_HINTS,
    "archive": _ARCHIVE_MAPPING_HINTS,
    "custom": {},
}


@dataclass
class SetupDraft:
    """In-memory representation of the wizard draft.

    Empty-field invariants: every key is always present with a sane
    default so templates can bind to ``draft.backend.url`` without
    ``{% if %}`` gymnastics. ``None`` values are explicit "operator
    hasn't answered yet" markers.
    """

    backend: dict[str, Any] = field(
        default_factory=lambda: {
            "type": "elasticsearch",
            "url": "",
            "auth": {"mode": "none"},
        }
    )
    source: dict[str, Any] = field(default_factory=lambda: {"index": ""})
    detected_version: str | None = None
    # What detection rested on (decision I-3): path, status, signature id
    # and version string; never a response body.
    detection_evidence: list[dict[str, Any]] = field(default_factory=list)
    available_indices: list[str] = field(default_factory=list)
    # Frozen snapshot of the backend mapping for the mapping screen. We
    # store only ``{field_name: es_type}`` — not the full ES payload —
    # so the draft row stays small even on wide indices.
    available_fields: dict[str, str] = field(default_factory=dict)
    mapping: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Sprint 23: schema-shape pivot. Drives the wizard's mapping
    # heuristic + which optional Record sub-blocks the publish step
    # exposes (museum / archive). Defaults to "library" so existing
    # drafts keep working.
    schema_profile: str = "library"
    # Sprint 15 additions.
    security_profile: str = "prudent"
    # Lot L1: the publication the wizard proposes. ``private`` until the
    # operator picks otherwise; visibility must be declared before publish.
    publication_status: str = "private"
    visibility: dict[str, Any] = field(default_factory=lambda: {"strategy": "undeclared"})
    # ``{public field: {use: bool}}``; empty until the exposure step.
    field_matrix: dict[str, dict[str, bool]] = field(default_factory=dict)
    # Tracks the first public key minted from the wizard. The raw
    # ``key`` is cleared after the operator navigates past the "keys"
    # screen — the draft never persists a reusable secret.
    first_key: dict[str, Any] | None = None
    # Most recent test-search result (query + hits summary) so the
    # "test" screen can display it after a page refresh.
    test_result: dict[str, Any] | None = None

    # -- Persistence glue ---------------------------------------------------
    def to_json(self) -> dict[str, Any]:
        return {
            "backend": dict(self.backend),
            "source": dict(self.source),
            "detected_version": self.detected_version,
            "detection_evidence": [dict(e) for e in self.detection_evidence],
            "available_indices": list(self.available_indices),
            "available_fields": dict(self.available_fields),
            "mapping": {k: dict(v) for k, v in self.mapping.items()},
            "schema_profile": self.schema_profile,
            "security_profile": self.security_profile,
            "publication_status": self.publication_status,
            "visibility": dict(self.visibility),
            "field_matrix": {k: dict(v) for k, v in self.field_matrix.items()},
            "first_key": dict(self.first_key) if self.first_key else None,
            "test_result": dict(self.test_result) if self.test_result else None,
        }

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> SetupDraft:
        default = cls()
        backend = payload.get("backend") or default.backend
        source = payload.get("source") or default.source
        return cls(
            backend=dict(backend),
            source=dict(source),
            detected_version=payload.get("detected_version"),
            detection_evidence=[dict(e) for e in payload.get("detection_evidence") or []],
            available_indices=list(payload.get("available_indices") or []),
            available_fields=dict(payload.get("available_fields") or {}),
            mapping={k: dict(v) for k, v in (payload.get("mapping") or {}).items()},
            schema_profile=str(payload.get("schema_profile") or "library"),
            security_profile=str(payload.get("security_profile") or "prudent"),
            publication_status=str(payload.get("publication_status") or "private"),
            visibility=dict(payload.get("visibility") or {"strategy": "undeclared"}),
            field_matrix={
                str(k): {use: bool(v.get(use)) for use in FIELD_USES}
                for k, v in (payload.get("field_matrix") or {}).items()
                if isinstance(v, dict)
            },
            first_key=dict(payload["first_key"]) if payload.get("first_key") else None,
            test_result=dict(payload["test_result"]) if payload.get("test_result") else None,
        )


# Inline backend credentials typed in the wizard. They never reach the
# ``setup_drafts`` table (L0-bis, audit V1): the stored payload keeps only
# the fact that one was typed, the value lives in a 0600 sidecar.
_DRAFT_SECRET_FIELDS = ("password", "token")
_SECRET_STAGED = "__staged__"  # noqa: S105 - marker, not a secret


class SetupDraftService:
    """Thin façade over the ``setup_drafts`` table.

    Inline backend secrets are split out on save into
    ``SILENE_HOME/secrets/setup_draft_<hash>.json`` (mode 0600) and put
    back on load; the database row only carries a ``__staged__`` marker.
    The sidecar goes away with the draft (reset, expiry, publication).
    """

    def __init__(self, store: SQLiteStore) -> None:
        self._store = store

    @staticmethod
    def secrets_path(key_id: str) -> Path:
        digest = hashlib.sha256(key_id.encode("utf-8")).hexdigest()[:32]
        return get_secrets_dir() / f"setup_draft_{digest}.json"

    def load(self, key_id: str) -> tuple[SetupDraft, str]:
        row = self._store.load_setup_draft(key_id)
        if row is None:
            # Expired or never saved: a sidecar left behind is an orphan.
            self._drop_secrets(key_id)
            return SetupDraft(), WIZARD_STEPS[0]
        payload, step = row
        if step not in WIZARD_STEPS:
            step = WIZARD_STEPS[0]
        draft = SetupDraft.from_json(payload)
        self._restore_secrets(key_id, draft)
        return draft, step

    def save(self, key_id: str, draft: SetupDraft, step: str) -> None:
        if step not in WIZARD_STEPS:
            raise ValueError(f"Unknown wizard step: {step!r}")
        payload = draft.to_json()
        backend = dict(payload.get("backend") or {})
        auth = dict(backend.get("auth") or {})
        secrets: dict[str, str] = {}
        for name in _DRAFT_SECRET_FIELDS:
            value = auth.get(name)
            if isinstance(value, str) and value and value != _SECRET_STAGED:
                secrets[name] = value
                auth[name] = _SECRET_STAGED
        backend["auth"] = auth
        payload["backend"] = backend
        if secrets:
            write_private_file(self.secrets_path(key_id), json.dumps(secrets))
        else:
            self._drop_secrets(key_id)
        self._store.save_setup_draft(key_id, payload, step)

    def reset(self, key_id: str) -> None:
        self._store.delete_setup_draft(key_id)
        self._drop_secrets(key_id)

    def _restore_secrets(self, key_id: str, draft: SetupDraft) -> None:
        auth = draft.backend.get("auth")
        if not isinstance(auth, dict):
            return
        staged = [n for n in _DRAFT_SECRET_FIELDS if auth.get(n) == _SECRET_STAGED]
        if not staged:
            return
        try:
            stored = json.loads(self.secrets_path(key_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        for name in staged:
            value = stored.get(name) if isinstance(stored, dict) else None
            # A lost sidecar means the operator types the secret again:
            # the marker itself must never be sent as a credential.
            auth[name] = value if isinstance(value, str) and value else None

    @staticmethod
    def sweep_expired_secrets(max_age_hours: float) -> int:
        """Delete draft sidecars not rewritten for ``max_age_hours``.

        A sidecar is rewritten on every save of its draft, so one older
        than the draft lifetime belongs to an expired draft: the purge
        loop calls this next to the table purge (L0-bis review).
        """
        cutoff = time.time() - max_age_hours * 3600
        removed = 0
        directory = get_secrets_dir()
        if not directory.is_dir():
            return 0
        for path in directory.glob("setup_draft_*.json"):
            with contextlib.suppress(OSError):
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
        return removed

    def _drop_secrets(self, key_id: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.secrets_path(key_id).unlink()


# ---------------------------------------------------------------------------
# Probe helpers — build a one-shot adapter from the draft.
# ---------------------------------------------------------------------------

# The engines the wizard's first step offers (read directly, never mirrored).
ENGINE_TYPES: tuple[str, ...] = ("elasticsearch", "opensearch", "solr")
# Solr's conventional port: discovery reads /solr/admin/info/system there.
SOLR_PORT = 8983


def engine_form_problem(backend_type: str, url: str, auth_mode: str) -> str | None:
    """What is wrong with the engine step's answers, in plain words, or ``None``.

    Solr's address is the server without its ``/solr`` context path (the
    adapter adds it): the corrected address is suggested. Solr has no API
    key scheme.
    """
    if backend_type not in ENGINE_TYPES:
        return "Choose Elasticsearch, OpenSearch or Solr."
    if backend_type != "solr":
        return None
    parts = urlparse(url)
    path = parts.path.rstrip("/")
    if path == "/solr" or path.endswith("/solr"):
        server = f"{parts.scheme}://{parts.netloc}{path[: -len('/solr')]}"
        return (
            "For Solr, enter the server address without /solr: "
            f"{server} (Silene adds /solr itself)."
        )
    if auth_mode == "api_key":
        return "Solr has no API keys: choose basic or bearer, or no authentication."
    return None


def check_source_name(backend_type: str, name: str) -> str:
    """The index (Elasticsearch, OpenSearch) or core/collection (Solr) name rule."""
    return check_solr_name(name) if backend_type == "solr" else check_index_name(name)


def draft_address_scope(draft: SetupDraft) -> AddressScope:
    """What the operator declared for the draft's host (decision I-60)."""
    return "internal" if (draft.backend or {}).get("address_scope") == "internal" else "auto"


def build_probe_adapter(draft: SetupDraft, live: AppConfig) -> BackendAdapter:
    """Instantiate an adapter from the in-progress draft.

    Used by the wizard's "Test connection" and "Scan fields" actions so
    the operator can validate their inputs without first saving a full
    config and reloading the container. Never goes through
    ``container.adapter``: the running service keeps its production
    settings.

    The draft's credentials are bound to the live backend origin exactly
    like a published config (phase 2 review, finding 1): a secret held on
    the server (``*_env``, ``*_file``, stored value) is never sent to a URL
    typed in the wizard; only credentials typed in the same draft follow a
    new origin.
    """
    backend = draft.backend or {}
    btype = backend.get("type") or "elasticsearch"
    url = (backend.get("url") or "").strip()
    index = (draft.source or {}).get("index") or "records"
    if not url:
        raise AppError(
            "invalid_parameter",
            "Backend URL is required before testing the connection.",
            {"field": "backend.url"},
            status_code=400,
        )
    auth_payload = backend.get("auth") or {"mode": "none"}
    try:
        auth_cfg = BackendAuthConfig.model_validate(auth_payload)
    except Exception as exc:
        raise AppError(
            "invalid_parameter",
            f"Backend auth is misconfigured: {exc}",
            {"field": "backend.auth"},
            status_code=400,
        ) from exc
    candidate = live.model_copy(deep=True)
    candidate.backend.url = url
    candidate.backend.auth = auth_cfg
    auth_cfg = bind_backend_credentials(live, candidate).backend.auth
    # CON-05: refuse before the first probe, not at publication, once the
    # secret has already crossed the network in clear.
    problem = detection.credential_transport_problem(url) if auth_cfg.mode != "none" else None
    if problem is not None:
        raise AppError("invalid_parameter", problem, {"field": "backend.url"}, status_code=400)
    kwargs: dict[str, Any] = {
        "auth_config": auth_cfg,
        "address_scope": draft_address_scope(draft),
    }
    # A probe of the live server waits among its places (second review of
    # L8, F3); a candidate elsewhere keeps its own ceiling.
    if btype == "solr":
        return with_live_ceiling(SolrAdapter(url, str(index), **kwargs))
    if btype == "opensearch":
        return with_live_ceiling(OpenSearchAdapter(url, str(index), **kwargs))
    return with_live_ceiling(ElasticsearchAdapter(url, str(index), **kwargs))


def build_candidate_adapter(candidate: AppConfig, live: AppConfig) -> BackendAdapter:
    """The adapter the published ``candidate`` would run (INS-12).

    Unlike :func:`build_probe_adapter`, which only reaches the backend
    for connection and field scans, this one carries the candidate's
    search fields, ``query_fields`` and tie-breaker, so the wizard's live
    test sends what the published API would. Credentials are bound to the
    live origin first, as for a publication.
    """
    return with_live_ceiling(build_adapter(bind_backend_credentials(live, candidate)))


def _flatten_es_properties(properties: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Turn a nested ES ``properties`` block into ``{dotted_name: type}``.

    Nested objects are walked with dot-separated names; multi-fields
    (the ``fields`` sub-tree) are ignored because Silene only targets the
    primary analyzer chain.
    """
    out: dict[str, str] = {}
    for name, spec in (properties or {}).items():
        if not isinstance(spec, dict):
            continue
        full = f"{prefix}{name}"
        es_type = spec.get("type")
        if isinstance(es_type, str):
            out[full] = es_type
        nested = spec.get("properties")
        if isinstance(nested, dict):
            out.update(_flatten_es_properties(nested, prefix=f"{full}."))
    return out


def extract_index_choices(scan_payload: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Parse a ``scan_fields`` response into (index list, flat field map).

    When the operator has pinned an index via the draft, only that
    index's properties contribute to the field map. Otherwise we keep
    the union across every returned index so the source screen can
    show what exists before the operator commits.
    """
    indices: list[str] = sorted(scan_payload.keys())
    fields: dict[str, str] = {}
    for _, body in scan_payload.items():
        if not isinstance(body, dict):
            continue
        mappings = body.get("mappings")
        if not isinstance(mappings, dict):
            continue
        props = mappings.get("properties")
        if isinstance(props, dict):
            fields.update(_flatten_es_properties(props))
    return indices, fields


def draft_to_config(draft: SetupDraft, *, preserve: AppConfig | None = None) -> AppConfig:
    """Assemble a valid :class:`AppConfig` from a draft.

    ``preserve`` is the currently-active config, if any. The draft is
    merged onto it: only the settings the wizard collects change, so
    promoting a draft never regresses operator-only settings.
    """
    if preserve is None:
        preserve = AppConfig()
    mapping_in = draft.mapping or {}
    # Always keep at least ``id`` / ``type`` available to the mapper.
    # The mapping step enforces this, but guard here too so bad input
    # from a hand-crafted draft can't build a half-mapped service.
    sorted_mapping = dict(mapping_in)
    if "id" not in sorted_mapping:
        sorted_mapping["id"] = {"source": "id", "mode": "direct", "criticality": "required"}
    if "type" not in sorted_mapping:
        sorted_mapping["type"] = {"source": "type", "mode": "direct", "criticality": "required"}

    # Merge onto the live config instead of rebuilding from an allow-list:
    # every setting the wizard does not own (default_language, bootstrap
    # key, lockout thresholds, backend timeouts, retention, oai, …) is
    # kept as-is (audit 2026-12, P2.5).
    payload: dict[str, Any] = preserve.model_dump(mode="python")
    draft_backend = draft.backend or {}
    backend = payload["backend"]
    backend["type"] = draft_backend.get("type") or preserve.backend.type
    backend["url"] = draft_backend.get("url") or preserve.backend.url
    backend["index"] = (draft.source or {}).get("index") or preserve.backend.index
    # The draft's auth only applies when the operator answered the backend
    # step (a URL was entered); otherwise the live credentials stay.
    if draft_backend.get("url") and draft_backend.get("auth"):
        backend["auth"] = draft_backend["auth"]
    # The declared perimeter goes with the address the operator answered (I-60).
    if draft_backend.get("url"):
        backend["address_scope"] = draft_address_scope(draft)
    payload["schema_profile"] = draft.schema_profile or preserve.schema_profile
    payload["security_profile"] = draft.security_profile or preserve.security_profile
    payload["mapping"] = sorted_mapping
    payload["publication"] = _draft_publication(draft, preserve, sorted_mapping)
    # A translation the new matrix no longer needs would be refused as
    # stray: keep only those for names the matrix still approves.
    approved = _approved_param_names(payload["publication"]["fields"])
    payload["query_fields"]["fields"] = {
        k: v for k, v in preserve.query_fields.fields.items() if k in approved
    }
    return AppConfig.model_validate(payload)


def _draft_publication(
    draft: SetupDraft, preserve: AppConfig, mapping: dict[str, Any]
) -> dict[str, Any]:
    """The ``publication`` block the wizard publishes (lot L1).

    Publishing is the explicit approval of the scope (spec V1 §5.2 step
    4): the status the operator chose, the declared visibility and the
    field matrix, restricted to mapped fields. The revision is bumped by
    the apply path, not here.
    """
    pub: dict[str, Any] = preserve.publication.model_dump(mode="python")
    pub["status"] = draft.publication_status
    pub["resume_status"] = None
    visibility = dict(draft.visibility or {})
    if visibility.get("strategy") in VISIBILITY_STRATEGIES:
        pub["scope"]["visibility"] = {
            "strategy": visibility["strategy"],
            "field": visibility.get("field") or None,
            "values": list(visibility.get("values") or []),
            "evidence": visibility.get("evidence") or None,
            "unknown": "deny",
        }
    mapped = {"id", "type", *mapping}
    heads = {name.split(".", 1)[0] for name in mapping if "." in name}
    matrix = draft.field_matrix or default_field_matrix(sorted(mapped))
    fields: dict[str, dict[str, bool]] = {}
    for name, uses in matrix.items():
        if name not in mapped and name not in heads:
            continue
        approved = {use: bool(uses.get(use)) for use in FIELD_USES}
        if any(approved.values()):
            fields[name] = approved
    for structural in ("id", "type"):
        fields.setdefault(structural, dict.fromkeys(FIELD_USES, False))
        fields[structural]["display"] = True
    pub["fields"] = fields
    return pub


def _approved_param_names(fields: dict[str, dict[str, bool]]) -> set[str]:
    """Query parameters a matrix approves (to keep their translations)."""
    usage = {name: FieldUsage(**uses) for name, uses in fields.items()}
    return set(PublicationConfig.model_construct(fields=usage).approved_params())


def run_probe_search(adapter: BackendAdapter, config: AppConfig, query: str) -> dict[str, Any]:
    """Run a search through the candidate configuration (INS-12).

    Only used by step 7 ("Test"): the query goes through the candidate's
    publication policy, so the backend sees the same scope the published
    API would send, and the samples are mapped records showing only
    approved fields. Returns a shape the template renders directly.
    """
    nq = NormalizedQuery(
        q=query or None,
        page=1,
        page_size=3,
        sort=None,
        facets=[],
        include_fields=[],
        filters={},
        date_from=None,
        date_to=None,
        has_digital=None,
        has_iiif=None,
    )
    page = adapter.search(PublicationPolicy(config).authorize(nq))
    total = page.total
    mapper = SchemaMapper(config)
    samples = []
    for document in page.documents[:3]:
        record = mapper.map_record(document)
        samples.append({"id": record.id, "title": record.title})
    return {"query": query, "total": total, "samples": samples}


def propose_mapping(
    available_fields: dict[str, str],
    *,
    profile: str = "library",
) -> dict[str, dict[str, Any]]:
    """Heuristic default mapping from a flat field map.

    Returns the same shape the admin config expects (``{public_name:
    FieldMapping-dict}``). The hint table is selected by ``profile``
    (Sprint 23), so a museum deployment automatically gets
    ``museum.inventory_number`` / ``museum.medium`` / ``links.iiif_manifest``
    pre-filled when the source carries the conventional column names.
    """
    hints = _HINTS_BY_PROFILE.get(profile, _LIBRARY_MAPPING_HINTS)
    proposal: dict[str, dict[str, Any]] = {}
    lower_map = {name.lower(): name for name in available_fields}
    for public_name, candidates in hints.items():
        chosen: str | None = None
        for hint in candidates:
            hit = lower_map.get(hint.lower())
            if hit is not None:
                chosen = hit
                break
        if chosen is None:
            # Fall back to identity if a field with the same name exists.
            chosen = lower_map.get(public_name.lower())
        if chosen is None:
            continue
        mode = "split_list" if public_name == "creators" and "csv" in chosen.lower() else "direct"
        criticality = "required" if public_name in {"id", "type"} else "optional"
        rule: dict[str, Any] = {
            "source": chosen,
            "mode": mode,
            "criticality": criticality,
        }
        if mode == "split_list":
            rule["separator"] = ";"
        proposal[public_name] = rule
    return proposal


# ---------------------------------------------------------------------------
# Backend auto-discovery.
#
# The wizard's first screen asks the operator to paste a backend URL.
# That's fine for IT-literate ops, but a librarian installing the
# desktop bundle typically has *one* Elasticsearch (or OpenSearch)
# running somewhere obvious — localhost, a docker-compose hostname —
# and has never had to type its URL. ``discover_backend_candidates``
# probes a short allowlist of well-known hosts in parallel and
# surfaces the ones that answer.
#
# Security posture:
#   - The allowlist is restricted to loopback + conventional
#     docker-compose hostnames; no arbitrary host/port scan. Operators
#     can extend it via SILENE_DISCOVERY_HOSTS (comma-separated
#     "host[:port]" entries).
#   - Probes never send credentials. A protected backend therefore
#     answers with 401, which we report as "found but needs auth" so
#     the operator knows it's there without leaking anything.
#   - Overall deadline bounded by ``timeout_seconds`` * number of
#     candidates, capped to ~5 s total wall-clock via the thread
#     pool.
# ---------------------------------------------------------------------------


# Conventional hosts we probe by default. Adjust sparingly: adding a
# new entry here means *every* wizard user scans that host on every
# discovery click.
# Loopback only (decision I-3, CON-03): docker-compose names are probed
# only when listed in SILENE_DISCOVERY_HOSTS. Port 8983 is Solr's: there
# the probe reads /solr/admin/info/system instead of the root (lot L2-S-b).
_DEFAULT_DISCOVERY_HOSTS: tuple[tuple[str, int], ...] = (
    ("localhost", 9200),
    ("127.0.0.1", 9200),
    ("localhost", 9201),
    ("localhost", SOLR_PORT),
)


@dataclass(frozen=True)
class DiscoveryCandidate:
    """One probe result reported to the wizard UI."""

    url: str
    backend_type: str | None  # "elasticsearch", "opensearch", "solr", or None if unknown
    version: str | None
    status: str  # "ok", "needs_auth", "unsupported_version", "unreachable"
    message: str | None = None
    # The engine to pre-fill when the product is unproven (a protected
    # Solr port answers 401 like any engine).
    guess: str | None = None


def _env_discovery_hosts() -> list[tuple[str, int]]:
    raw = env_str("DISCOVERY_HOSTS", "").strip()
    if not raw:
        return []
    out: list[tuple[str, int]] = []
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        host, _, port = entry.partition(":")
        host = host.strip()
        if not host:
            continue
        try:
            parsed_port = int(port) if port else 9200
        except ValueError:
            continue
        out.append((host, parsed_port))
    return out


def _candidate_urls() -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for host, port in (*_DEFAULT_DISCOVERY_HOSTS, *_env_discovery_hosts()):
        url = f"http://{host}:{port}"
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def _is_solr_port(url: str) -> bool:
    try:
        return urlparse(url).port == SOLR_PORT
    except ValueError:
        return False


def _unsupported(btype: str, number: str) -> str | None:
    """Why ``btype`` ``number`` cannot be used, mirroring the adapters' own checks."""
    try:
        major = int(number.split(".", 1)[0])
    except ValueError:
        major = 0
    if btype == "elasticsearch" and major < 7:
        return f"Elasticsearch {number} is too old (need 7+)."
    if btype == "opensearch" and major < 1:
        return f"OpenSearch {number} is too old (need 1+)."
    if btype == "solr" and major not in SOLR_MAJORS:
        return f"Solr {number} is not supported (need 9.x or 10.x)."
    return None


def _interpret_probe(url: str, resp: httpx.Response, *, solr: bool = False) -> DiscoveryCandidate:
    """Map the answer of ``GET <backend>/`` (or Solr's system information) to a row.

    ``solr``: the answer is ``/solr/admin/info/system``, judged by the Solr
    signature only; an engine root is judged by the Elasticsearch and
    OpenSearch signatures only. A body that only looks right at the wrong
    path proves nothing.
    """
    status = resp.status_code
    guess = "solr" if solr else None
    if status in {401, 403}:
        return DiscoveryCandidate(
            url=url,
            backend_type=None,
            version=None,
            status="needs_auth",
            message=(
                "Backend responded but requires authentication. Use this URL and "
                "fill in the credentials on the next step."
            ),
            guess=guess,
        )
    if status != 200:
        return DiscoveryCandidate(
            url=url,
            backend_type=None,
            version=None,
            status="unreachable",
            message=f"Unexpected status {status}.",
        )
    # The registry's structural signatures (lots L2-c, L2-S-b): a tagline
    # or a version string alone is not a cluster.
    probe = detection.Response(status, {}, resp.content[:262144])
    signatures = ("solr_system_info",) if solr else ("os_root_distribution", "es_root_version")
    finding = None
    for signature in signatures:
        finding = detection.classify(signature, probe)
        if finding is not None:
            break
    btype: str | None = finding.product if finding is not None else None
    version_number = finding.version if finding is not None else None

    problem = _unsupported(btype, version_number) if btype and version_number else None
    if problem is not None:
        return DiscoveryCandidate(
            url=url,
            backend_type=btype,
            version=version_number,
            status="unsupported_version",
            message=problem,
        )
    if btype is None:
        return DiscoveryCandidate(
            url=url,
            backend_type=None,
            version=version_number,
            status="unreachable",
            message="Something answered but did not identify as Elasticsearch, OpenSearch or Solr.",
        )
    return DiscoveryCandidate(url=url, backend_type=btype, version=version_number, status="ok")


def _probe_one(
    url: str, *, timeout_seconds: float, client: httpx.Client | None
) -> DiscoveryCandidate:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return DiscoveryCandidate(
            url=url,
            backend_type=None,
            version=None,
            status="unreachable",
            message="Unsupported URL scheme",
        )
    solr = _is_solr_port(url)
    target = url.rstrip("/") + detection.SOLR_SYSTEM_INFO_PATH if solr else url
    close_after = False
    if client is None:
        # Well-known local addresses: their perimeter comes from the name (I-60).
        client = source_client(perimeter=Perimeter.of(url), timeout=timeout_seconds)
        close_after = True
    try:
        resp = client.get(target, timeout=timeout_seconds)
    except Exception as exc:
        logger.info("discovery_probe_failed_soft", url=url, error=str(exc))
        return DiscoveryCandidate(
            url=url,
            backend_type=None,
            version=None,
            status="unreachable",
            message=str(exc),
        )
    finally:
        if close_after:
            client.close()
    return _interpret_probe(url, resp, solr=solr)


def discover_backend_candidates(
    *,
    urls: list[str] | None = None,
    timeout_seconds: float | None = None,
    max_workers: int | None = None,
    client: httpx.Client | None = None,
    budget: detection.ProbeBudget | None = None,
) -> list[DiscoveryCandidate]:
    """Probe the allowlist in parallel and return every candidate.

    The return order is the probe order so templates can render
    "localhost first, docker-compose last". Reachable backends come
    with a ``status`` of ``ok`` / ``needs_auth`` / ``unsupported_version``;
    the wizard surfaces those with an "Use this" button. Unreachable
    entries are kept so the UI can explain why a well-known host did
    not answer.

    The CON-03 budget bounds the probing (``SILENE_DISCOVERY_*``, as for
    detection): at most ``max_requests`` hosts, ``concurrency`` at a time,
    ``per_request_seconds`` each and ``total_seconds`` in all; a host
    still unanswered at the deadline is reported unreachable.
    """
    budget = budget or detection.ProbeBudget.from_env()
    probe_urls = list(urls if urls is not None else _candidate_urls())[: budget.max_requests]
    if not probe_urls:
        return []
    timeout = min(timeout_seconds or budget.per_request_seconds, budget.per_request_seconds)
    workers = min(max_workers or budget.concurrency, budget.concurrency)
    results: list[DiscoveryCandidate | None] = [None] * len(probe_urls)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {
            pool.submit(_probe_one, url, timeout_seconds=timeout, client=client): idx
            for idx, url in enumerate(probe_urls)
        }
        try:
            for fut in concurrent.futures.as_completed(futures, timeout=budget.total_seconds):
                results[futures[fut]] = fut.result()
        except concurrent.futures.TimeoutError:
            logger.info("discovery_deadline_reached", probed=len(probe_urls))
    finally:
        # Never wait past the deadline: queued probes are cancelled, and
        # running ones finish in the background, ignored.
        pool.shutdown(wait=False, cancel_futures=True)
    return [
        result
        if result is not None
        else DiscoveryCandidate(
            url=url,
            backend_type=None,
            version=None,
            status="unreachable",
            message="No answer before the probe deadline.",
        )
        for url, result in zip(probe_urls, results, strict=True)
    ]
