"""Would a configuration expose more than the active one? (decision I-32)

A rollback (and an import of the seed, I-31) never widens the exposure in
silence: :func:`classify` compares the effective configurations, whole,
and any widening needs an explicit confirmation (``409 rollback_widens``,
``409 import_widens``).

* Each classified axis says ``wider``, ``narrower`` or ``equal``:
  ``access_mode``, ``scope``, ``fields`` (the field x use matrix),
  ``anonymous_capabilities``, ``oai``, and ``source`` (connector, URL,
  index, credentials: another source is always wider).
* :data:`NEUTRAL_FIELDS` change nothing of what is exposed (time-outs,
  retries, retention...): ignored.
* :data:`INSTALLATION_FIELDS` name where Silene keeps its own data (the
  state database: keys, revocations, sessions, jobs, the stop of the
  synchronisations): a rollback or an import keeps the active value
  (:func:`carry_installation_state`, decision I-39), so the comparison
  never sees them change. Never neutral: a path that forgot the carry
  would fall in axis ``other``, wider.
* Every other difference counts as wider (axis ``other``, with its
  paths): an unclassified change is never assumed harmless. A static
  test walks every field of :class:`AppConfig` and keeps the neutral
  list from growing without review.

The service state (published, suspended, unpublished) is not compared:
a rollback or an import keeps the active one (:func:`carry_service_state`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from app.config.models import AppConfig
from app.publication.models import SERVING_STATUSES, PublicationConfig, PublicationStatus

Verdict = Literal["wider", "narrower", "equal"]

# Fields whose value changes nothing of what is exposed, nor to whom (I-32).
# Grow this list only with a reviewed change of its test
# (tests/security/test_v1_l6b_revisions.py, NEUTRAL_REVIEWED).
NEUTRAL_FIELDS: frozenset[str] = frozenset(
    {
        "backend.timeout_seconds",
        "backend.max_retries",
        "backend.retry_backoff_seconds",
        "backend.retry_backoff_cap_seconds",
        "backend.retry_deadline_seconds",
        # The load sent to the source (decision I-53): publish nothing.
        "backend.max_concurrent_requests",
        "backend.circuit_breaker.failure_threshold",
        "backend.circuit_breaker.open_seconds",
        # The declared perimeter of the source (decision I-60): which
        # addresses Silene may connect to, nothing it publishes.
        "backend.address_scope",
        "storage.usage_events_retention_days",
        "storage.purge_interval_seconds",
        "mirror.overlap_seconds",
        "mirror.page_size",
        "maintenance.release_check",
        "default_language",
        # Server-managed: moves with the publication block (TST-08).
        "publication.revision",
        # The service state: kept from the active configuration.
        "publication.suspension_reason",
        # Never written to a revision (secrets).
        "auth.bootstrap_admin_key",
        "backend.auth.password",
        "backend.auth.token",
    }
)

# Where Silene keeps its own data (decision I-39): a rollback or an import
# keeps the active value (:func:`carry_installation_state`). A field of
# AppConfig naming a database, directory or store Silene owns joins this
# list, never NEUTRAL_FIELDS (tests/security/test_v1_l6b_revisions.py,
# INSTALLATION_REVIEWED).
INSTALLATION_FIELDS: frozenset[str] = frozenset({"storage.sqlite_path"})

# The fields each classified axis covers (a prefix covers its sub-fields).
AXIS_FIELDS: dict[str, tuple[str, ...]] = {
    "access_mode": ("publication.status", "publication.resume_status"),
    "scope": ("publication.scope",),
    "fields": ("publication.fields",),
    "anonymous_capabilities": ("publication.anonymous_capabilities",),
    "oai": ("oai",),
    "source": ("backend.type", "backend.url", "backend.index", "backend.auth"),
}

_ACCESS_RANK: dict[str, int] = {"private": 1, "partners": 2, "public": 3}


@dataclass(frozen=True)
class AxisChange:
    axis: str
    verdict: Verdict
    paths: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        out: dict[str, object] = {"axis": self.axis, "verdict": self.verdict}
        if self.paths:
            out["paths"] = list(self.paths)
        return out


@dataclass(frozen=True)
class Comparison:
    """How a target configuration compares with the active one."""

    changes: tuple[AxisChange, ...] = field(default_factory=tuple)

    @property
    def wider(self) -> list[AxisChange]:
        return [c for c in self.changes if c.verdict == "wider"]

    @property
    def widens(self) -> bool:
        return bool(self.wider)

    def as_dict(self) -> dict[str, object]:
        return {
            "widens": self.widens,
            "changes": [c.as_dict() for c in self.changes],
            "wider_axes": [c.axis for c in self.wider],
        }


def classify_path(path: str) -> str:
    """``neutral``, the axis covering ``path``, or ``other``."""
    if path in NEUTRAL_FIELDS:
        return "neutral"
    for axis, prefixes in AXIS_FIELDS.items():
        for prefix in prefixes:
            if path == prefix or path.startswith(prefix + "."):
                return axis
    return "other"


def leaf_paths(model: type[BaseModel], prefix: str = "") -> list[str]:
    """Every field of ``model``, nested models walked; a mapping is one leaf."""
    out: list[str] = []
    for name, info in model.model_fields.items():
        path = f"{prefix}{name}"
        annotation = info.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            out += leaf_paths(annotation, path + ".")
        else:
            out.append(path)
    return out


def _plain(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value


def _flatten(model: BaseModel, prefix: str = "") -> dict[str, Any]:
    """``{path: value}`` over the same leaves as :func:`leaf_paths`."""
    out: dict[str, Any] = {}
    for name, info in type(model).model_fields.items():
        value = getattr(model, name)
        path = f"{prefix}{name}"
        annotation = info.annotation
        if isinstance(annotation, type) and issubclass(annotation, BaseModel):
            out.update(_flatten(value, path + "."))
        else:
            out[path] = _plain(value)
    return out


def access_mode(publication: PublicationConfig) -> str | None:
    """The access mode a publication serves, or would after a resume."""
    if publication.status in SERVING_STATUSES:
        return publication.status
    if publication.status == "suspended" and publication.resume_status in SERVING_STATUSES:
        return publication.resume_status
    return None


def _rank(mode: str | None) -> int:
    return _ACCESS_RANK.get(mode or "", 0)


def _compare_sets(active: set[Any], target: set[Any]) -> Verdict:
    if not target <= active:
        return "wider"
    return "narrower" if target != active else "equal"


def _access(active: AppConfig, target: AppConfig) -> Verdict:
    a, t = _rank(access_mode(active.publication)), _rank(access_mode(target.publication))
    if t > a:
        return "wider"
    if t < a:
        return "narrower"
    # Same mode: a different status (unpublished vs suspended) is the service
    # state, which a rollback keeps; anything else is not classified here.
    same = (active.publication.status, active.publication.resume_status) == (
        target.publication.status,
        target.publication.resume_status,
    )
    return "equal" if same else "wider"


def _scope(active: AppConfig, target: AppConfig) -> Verdict:
    a, t = active.publication.scope, target.publication.scope
    if a == t:
        return "equal"
    if a.visibility != t.visibility:
        # Undeclared publishes nothing (SEC-01): narrower whatever it was.
        return "narrower" if t.visibility.strategy == "undeclared" else "wider"
    # Only what is published is exposed (I-37): a collection kept in the
    # store but not published widens nothing.
    collections_a = {c.model_dump_json() for c in a.collections if c.published}
    collections_t = {c.model_dump_json() for c in t.collections if c.published}
    if collections_t == collections_a:
        return "equal"
    if collections_t <= collections_a:
        return "narrower"
    return "wider"  # a label change included: not classified finer


def _fields(active: AppConfig, target: AppConfig) -> Verdict:
    def granted(config: AppConfig) -> set[tuple[str, str]]:
        return {
            (name, use)
            for name, usage in config.publication.fields.items()
            for use, on in usage.model_dump().items()
            if on
        }

    return _compare_sets(granted(active), granted(target))


def _anonymous(active: AppConfig, target: AppConfig) -> Verdict:
    return _compare_sets(
        set(active.publication.anonymous_capabilities),
        set(target.publication.anonymous_capabilities),
    )


def _oai(active: AppConfig, target: AppConfig) -> Verdict:
    a, t = active.oai, target.oai
    if a == t:
        return "equal"
    if not a.enabled and not t.enabled:
        return "equal"  # nothing is served either way
    if a.enabled and not t.enabled:
        return "narrower"
    return "wider"  # switched on, or another repository identity or datestamp


def _source(_active: AppConfig, _target: AppConfig) -> Verdict:
    return "wider"  # another source, index or credential: never assumed safe


_AXES = {
    "access_mode": _access,
    "scope": _scope,
    "fields": _fields,
    "anonymous_capabilities": _anonymous,
    "oai": _oai,
    "source": _source,
}


def classify(active: AppConfig, target: AppConfig) -> Comparison:
    """Compare ``target`` with ``active``, axis by axis (I-32)."""
    flat_a, flat_t = _flatten(active), _flatten(target)
    touched: dict[str, list[str]] = {}
    for path in sorted(set(flat_a) | set(flat_t)):
        if flat_a.get(path) == flat_t.get(path):
            continue
        kind = classify_path(path)
        if kind != "neutral":
            touched.setdefault(kind, []).append(path)
    changes: list[AxisChange] = []
    for axis, function in _AXES.items():
        if axis in touched:
            verdict = function(active, target)
            changes.append(AxisChange(axis, verdict, tuple(touched[axis])))
    if "other" in touched:
        changes.append(AxisChange("other", "wider", tuple(touched["other"])))
    return Comparison(tuple(changes))


def carry_service_state(active: AppConfig, target: AppConfig) -> AppConfig:
    """``target`` under the service state of ``active`` (I-32).

    Unpublished stays unpublished, suspended stays suspended (its reason
    kept), serving stays serving. The access mode of ``target`` applies to
    ``status`` when ``active`` serves, to ``resume_status`` when it is
    suspended (``resume()`` applies it later, under the guard of I-15);
    a ``target`` that never had one keeps the active one.
    """
    a = active.publication
    mode = access_mode(target.publication) or access_mode(a)
    status: PublicationStatus
    resume: PublicationStatus | None
    reason = None
    if a.status == "unpublished":
        status, resume = "unpublished", None
    elif a.status == "suspended":
        status, reason = "suspended", a.suspension_reason
        resume = mode if mode is not None else a.resume_status  # type: ignore[assignment]
    else:
        status, resume = (mode or a.status), None  # type: ignore[assignment]
    publication = target.publication.model_copy(
        update={"status": status, "resume_status": resume, "suspension_reason": reason}
    )
    return AppConfig.model_validate(
        {**target.model_dump(mode="python"), "publication": publication.model_dump(mode="python")}
    )


def _value_at(config: AppConfig, path: str) -> Any:
    value: Any = config
    for part in path.split("."):
        value = getattr(value, part)
    return value


def installation_changes(active: AppConfig, target: AppConfig) -> list[tuple[str, Any, Any]]:
    """``(path, active value, target value)`` of each installation field that differs, raw."""
    changes = []
    for path in sorted(INSTALLATION_FIELDS):
        kept, named = _value_at(active, path), _value_at(target, path)
        if kept != named:
            changes.append((path, kept, named))
    return changes


def carry_installation_state(active: AppConfig, target: AppConfig) -> AppConfig:
    """``target`` with the installation fields of ``active`` (decision I-39).

    A rollback or an import replays a policy, never the installation's
    state: the state database stays where it is (moving it is a change of
    its own, the expert form or ``SILENE_STATE_DB_PATH``; going back to
    earlier keys is a restore, I-33).
    """
    changes = installation_changes(active, target)
    if not changes:
        return target
    payload = target.model_dump(mode="python")
    for path, kept, _named in changes:
        *parents, leaf = path.split(".")
        node = payload
        for part in parents:
            node = node[part]
        node[leaf] = kept
    return AppConfig.model_validate(payload)
