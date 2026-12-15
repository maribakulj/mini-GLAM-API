"""Shared API-key lifecycle logic used by both the admin UI and REST API.

Before Sprint 13 the admin HTML routes poked directly at
``container.api_keys`` and ``container.store`` and duplicated the label
regex.  Now both the Jinja form and the ``/admin/v1/keys`` JSON API go
through :class:`ApiKeyService`, so rules like "rotation invalidates
every active UI session for the key_id" live in exactly one place.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.auth.api_keys import ApiKey, ApiKeyManager
from app.errors import AppError
from app.storage.sqlite_store import KEY_CAPABILITIES, ApiKeyRecord, SQLiteStore

# Public label: URL-safe subset so nothing has to be escaped in the UI or
# in a path segment.  Range chosen to cover human-readable labels
# ("partner-aggregator", "public_readonly_v2") without accepting free-form
# text that could collide with structured identifiers.
KEY_ID_PATTERN: re.Pattern[str] = re.compile(r"^[a-zA-Z0-9_.-]{1,64}$")

_ALLOWED_STATUS_ACTIONS = frozenset({"activate", "suspend", "revoke"})


@dataclass(frozen=True)
class KeyRotationResult:
    key_id: str
    key: str  # New raw secret — disclosed exactly once.


class ApiKeyService:
    """Orchestrates key CRUD + session invalidation.

    Uses :class:`AppError` with HTTP-friendly status codes so REST
    handlers can surface them directly; UI callers translate them into
    flash messages.
    """

    def __init__(
        self,
        manager: ApiKeyManager,
        store: SQLiteStore,
        *,
        on_access_change: Callable[[], None] | None = None,
    ) -> None:
        self._manager = manager
        self._store = store
        # Called after any change that may restrict what a key reaches
        # (status, capabilities, rotation): requests already running are
        # then not answered (decision DP-12).
        self._on_access_change = on_access_change or (lambda: None)

    # -- Validation ----------------------------------------------------------
    @staticmethod
    def validate_label(key_id: str) -> None:
        if not KEY_ID_PATTERN.match(key_id or ""):
            raise AppError(
                "invalid_parameter",
                "Key label must be 1-64 characters and match [a-zA-Z0-9_.-]",
                {"key_id": key_id},
                status_code=400,
            )

    # -- Reads ---------------------------------------------------------------
    def list_keys(self) -> list[ApiKeyRecord]:
        return self._manager.list_keys()

    def get_key(self, key_id: str) -> ApiKeyRecord:
        self.validate_label(key_id)
        for record in self._manager.list_keys():
            if record.key_id == key_id:
                return record
        raise AppError(
            "not_found",
            f"Unknown key label: {key_id}",
            {"key_id": key_id},
            status_code=404,
        )

    # -- Writes --------------------------------------------------------------
    def create(
        self,
        key_id: str,
        role: str = "public",
        *,
        capabilities: tuple[str, ...] = ("search",),
        quota: int | None = None,
    ) -> ApiKey:
        self.validate_label(key_id)
        _check_access(capabilities, quota)
        # Duplicate labels would raise sqlite3.IntegrityError; surface a
        # clean 409 instead of leaking the SQL exception.
        for existing in self._manager.list_keys():
            if existing.key_id == key_id:
                raise AppError(
                    "conflict",
                    f"Key label already exists: {key_id}",
                    {"key_id": key_id},
                    status_code=409,
                )
        return self._manager.create(key_id, role=role, capabilities=capabilities, quota=quota)

    def set_access(
        self, key_id: str, *, capabilities: tuple[str, ...], quota: int | None
    ) -> ApiKeyRecord:
        """Replace a key's capabilities and quota (spec V1 §1.3)."""
        self.validate_label(key_id)
        _check_access(capabilities, quota)
        if not self._store.set_api_key_access(key_id, capabilities=capabilities, quota=quota):
            raise AppError(
                "not_found", f"Unknown key label: {key_id}", {"key_id": key_id}, status_code=404
            )
        self._on_access_change()
        return self.get_key(key_id)

    def rotate(self, key_id: str) -> KeyRotationResult:
        self.validate_label(key_id)
        new_secret = self._manager.rotate(key_id)
        if new_secret is None:
            raise AppError(
                "not_found",
                f"Unknown key label: {key_id}",
                {"key_id": key_id},
                status_code=404,
            )
        # Rotation makes the stored hash change: any session signed under
        # the previous secret is now on borrowed time, so we kick them
        # explicitly to avoid a window where the old cookie still works.
        self._store.invalidate_sessions_for_key_id(key_id)
        self._on_access_change()
        return KeyRotationResult(key_id=key_id, key=new_secret)

    def set_status(self, key_id: str, action: str) -> ApiKeyRecord:
        """Transition a key to ``activate`` / ``suspend`` / ``revoke``.

        ``revoke`` and ``suspend`` also drop any active UI session tied to
        the ``key_id`` so the operator-initiated lockout is immediate.
        """
        self.validate_label(key_id)
        if action not in _ALLOWED_STATUS_ACTIONS:
            raise AppError(
                "invalid_parameter",
                f"action must be one of {sorted(_ALLOWED_STATUS_ACTIONS)}",
                {"action": action},
                status_code=400,
            )
        if action == "activate":
            ok = self._manager.activate_by_key_id(key_id)
        elif action == "suspend":
            ok = self._manager.suspend_by_key_id(key_id)
        else:  # revoke
            ok = self._manager.revoke_by_key_id(key_id)

        if not ok:
            raise AppError(
                "not_found",
                f"Unknown key label: {key_id}",
                {"key_id": key_id},
                status_code=404,
            )
        if action in {"suspend", "revoke"}:
            self._store.invalidate_sessions_for_key_id(key_id)
            self._on_access_change()
        # Return the up-to-date record so the caller can display the new
        # status without re-querying the full list.
        return self.get_key(key_id)


def _check_access(capabilities: tuple[str, ...], quota: int | None) -> None:
    unknown = sorted(set(capabilities) - KEY_CAPABILITIES)
    if unknown:
        raise AppError(
            "invalid_parameter",
            "Unknown key capability",
            {"unknown": unknown, "allowed": sorted(KEY_CAPABILITIES)},
            status_code=400,
        )
    if quota is not None and quota < 1:
        raise AppError(
            "invalid_parameter",
            "quota must be a positive number of requests",
            {"quota": quota},
            status_code=400,
        )
