from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.env import env_str
from app.storage.migrations import current_version as _schema_version, migrate

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

# Hash variant tags stored in api_keys.hash_variant. Legacy rows remain on
# plain SHA-256; new rows use HMAC-SHA256 keyed by the configured pepper.
_VARIANT_SHA256 = "sha256"
_VARIANT_HMAC_V1 = "hmac_sha256_v1"


@dataclass
class ApiKeyRecord:
    key_id: str
    status: str
    created_at: str
    prefix: str
    last_used_at: str | None = None
    # ``admin`` keys reach /admin/*, the admin UI and /metrics; ``public``
    # keys only identify a consumer of /v1/* (audit 2026-12, C1).
    role: str = "public"
    # What a public key may do (spec V1 §1.3): search, csv, oai, preview.
    capabilities: tuple[str, ...] = ("search",)
    # Requests per rate-limit window; ``None`` = the public default.
    quota: int | None = None

    def __post_init__(self) -> None:
        if isinstance(self.capabilities, str):
            self.capabilities = tuple(c for c in self.capabilities.split(",") if c)


KEY_CAPABILITIES: frozenset[str] = frozenset({"search", "csv", "oai", "preview"})


KEY_ROLES: frozenset[str] = frozenset({"admin", "public"})


@dataclass
class UsageEvent:
    timestamp: str
    endpoint: str
    method: str
    status_code: int
    api_key_id: str | None
    subject: str
    latency_ms: int
    error_code: str | None


@dataclass
class ImportSource:
    id: int
    label: str
    kind: str  # "oaipmh" / "oaipmh_lido" / "oaipmh_marcxml" / "oaipmh_ead" /
    # "lido_file" / "marc_file" / "marcxml_file" / "csv_file" / "ead_file"
    url: str | None
    metadata_prefix: str | None
    set_spec: str | None
    schema_profile: str  # "library" / "museum" / "archive" / "custom"
    created_at: str
    last_run_at: str | None = None
    # Sprint 27: cron-like schedule. ``None`` / empty → manual runs only.
    # Values: "hourly" / "6h" / "daily" / "weekly" (keep the list small
    # so the UI stays a dropdown non-technical operators can use).
    schedule: str | None = None
    next_run_at: str | None = None
    # Decision I-60: ``internal`` once the administrator confirmed that the
    # source's qualified name leads to the institution's network.
    address_scope: str = "auto"


# Public usage for the dashboard (lot L6-d): ``/v1/*`` without the probes.
_PUBLIC_USAGE_COUNTS = (
    "SELECT COUNT(*) AS total, COALESCE(SUM(status_code = 429), 0) AS limited, "
    "COALESCE(SUM(status_code >= 500), 0) AS failed FROM usage_events "
    "WHERE timestamp >= ? AND endpoint LIKE '/v1/%' "
    "AND endpoint NOT IN ('/v1/livez', '/v1/readyz')"
)
_PUBLIC_USAGE_LATENCY = (
    "SELECT latency_ms FROM usage_events "
    "WHERE timestamp >= ? AND endpoint LIKE '/v1/%' "
    "AND endpoint NOT IN ('/v1/livez', '/v1/readyz') "
    "ORDER BY latency_ms LIMIT 1 OFFSET ?"
)


def _ensure_private_db(db_path: Path) -> None:
    """Create the state DB (and tighten its journals) as 0600.

    The DB holds key hashes, admin sessions and setup drafts. SQLite
    creates ``-wal`` / ``-shm`` with the main file's mode, so creating the
    main file 0600 before the first connect covers them too; existing
    files are tightened best-effort (audit 2026-12, P3.12).
    """
    if str(db_path) == ":memory:":
        return
    try:
        fd = os.open(db_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _O_BINARY, 0o600)
    except FileExistsError:
        pass
    except OSError:
        return
    else:
        os.close(fd)
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            with contextlib.suppress(OSError):
                os.chmod(candidate, 0o600)


class SQLiteStore:
    """Thread-local SQLite store.

    Each OS thread keeps its own persistent ``sqlite3.Connection`` keyed by
    ``db_path``; FastAPI's sync routes (which run in a threadpool) reuse the
    same connection across calls. WAL journaling lets multiple threads
    read/write concurrently. Connections are opened with
    ``check_same_thread=False`` on the instance but the thread-local pool
    guarantees no connection is used from two threads at once.

    ``pepper`` (optional): when non-empty, new API keys are stored as
    HMAC-SHA256(pepper, secret). If unset, keys fall back to plain SHA-256
    so existing deployments keep working. Validation always tries both
    variants — legacy rows validate via SHA-256 even after a pepper is
    introduced, until the operator rotates them.
    """

    def __init__(self, db_path: Path, *, pepper: bytes | None = None) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        _ensure_private_db(self.db_path)
        self._local = threading.local()
        # Every connection this store opened, whatever the thread: closed
        # together when the desktop launcher restarts its server (I-33).
        self._opened: list[sqlite3.Connection] = []
        self._opened_lock = threading.Lock()
        if pepper is None:
            env = env_str("API_KEY_PEPPER", "").strip()
            pepper = env.encode() if env else None
        self._pepper: bytes | None = pepper or None

    def _connect(self) -> sqlite3.Connection:
        # Reuse the thread's connection when it points at the same DB file;
        # re-open it if the store was pointed at a different path (typical in
        # tests that swap the underlying file between fixtures).
        cached = getattr(self._local, "conn", None)
        cached_path = getattr(self._local, "db_path", None)
        if cached is not None and cached_path == self.db_path:
            return cached
        if cached is not None:
            with contextlib.suppress(sqlite3.Error):
                cached.close()
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        self._local.conn = conn
        self._local.db_path = self.db_path
        with self._opened_lock:
            self._opened = [c for c in self._opened if c is not cached]
            self._opened.append(conn)
        return conn

    def close_all(self) -> None:
        """Close every connection of this store, in every thread.

        For a process about to have its databases replaced (the desktop
        launcher's restart, decision I-33): no handle stays open on them.
        """
        with self._opened_lock:
            opened, self._opened = self._opened, []
        for conn in opened:
            with contextlib.suppress(sqlite3.Error):
                conn.close()
        self._local = threading.local()

    def close(self) -> None:
        """Close the current thread's cached connection, if any."""
        cached = getattr(self._local, "conn", None)
        if cached is not None:
            try:
                cached.close()
            finally:
                self._local.conn = None
                self._local.db_path = None

    def initialize(self) -> None:
        """Create or upgrade the schema via the versioned migration runner."""
        with self._connect() as conn:
            migrate(conn)

    def schema_version(self) -> int:
        with self._connect() as conn:
            return _schema_version(conn)

    @staticmethod
    def _hash_key(key: str) -> str:
        """Legacy SHA-256 of the raw secret (kept for migration/backwards compat)."""
        return hashlib.sha256(key.encode()).hexdigest()

    def _hash_with_variant(self, key: str) -> tuple[str, str]:
        """Return ``(digest, variant)`` for the current store configuration.

        Falls back to plain SHA-256 when no pepper is configured so deployments
        without the env var keep working.
        """
        if self._pepper:
            digest = hmac.new(self._pepper, key.encode(), hashlib.sha256).hexdigest()
            return digest, _VARIANT_HMAC_V1
        return self._hash_key(key), _VARIANT_SHA256

    def _candidate_hashes(self, key: str) -> list[tuple[str, str]]:
        """Return every hash shape to try when looking a key up.

        Validation checks the pepper variant first (if configured) then the
        legacy SHA-256 so freshly created keys win the race and legacy keys
        still validate until they are rotated.
        """
        candidates: list[tuple[str, str]] = []
        if self._pepper:
            candidates.append(
                (
                    hmac.new(self._pepper, key.encode(), hashlib.sha256).hexdigest(),
                    _VARIANT_HMAC_V1,
                )
            )
        candidates.append((self._hash_key(key), _VARIANT_SHA256))
        return candidates

    def ensure_admin_key(self, key: str, key_id: str = "admin") -> bool:
        """Install the bootstrap admin key; return True when the stored one changed.

        The bootstrap value (env, config or sidecar file) is compared with
        the one applied last time, not with the stored key (review,
        finding 10):

        - changed since the last start: it replaces the stored admin key
          and re-activates it, so rotating ``SILENE_BOOTSTRAP_ADMIN_KEY``
          really retires the old value;
        - unchanged: nothing happens, so a rotation or revocation made
          through the admin API survives restarts.

        On the first start after the upgrade nothing is known about earlier
        values: the current one is recorded, and applied only if no admin
        key exists yet.
        """
        now = datetime.now(timezone.utc).isoformat()
        digest, variant = self._hash_with_variant(key)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT bootstrap_digest FROM api_keys WHERE key_id = ?", (key_id,)
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO api_keys(key_id, key_hash, prefix, status, created_at,
                                         hash_variant, role, bootstrap_digest)
                    VALUES (?, ?, ?, 'active', ?, ?, 'admin', ?)
                    """,
                    (key_id, digest, key[:8], now, variant, digest),
                )
                return True
            conn.execute("UPDATE api_keys SET role = 'admin' WHERE key_id = ?", (key_id,))
            previous = row["bootstrap_digest"]
            if previous == digest:
                return False
            if previous is None:
                conn.execute(
                    "UPDATE api_keys SET bootstrap_digest = ? WHERE key_id = ?", (digest, key_id)
                )
                return False
            conn.execute(
                "UPDATE api_keys SET key_hash = ?, prefix = ?, hash_variant = ?, "
                "status = 'active', bootstrap_digest = ? WHERE key_id = ?",
                (digest, key[:8], variant, digest, key_id),
            )
            return True

    @staticmethod
    def _checked_access(capabilities: tuple[str, ...], quota: int | None) -> str:
        unknown = sorted(set(capabilities) - KEY_CAPABILITIES)
        if unknown:
            raise ValueError(f"Unknown key capabilities: {unknown}")
        if quota is not None and quota < 1:
            raise ValueError("quota must be a positive number of requests")
        return ",".join(sorted(set(capabilities)))

    def set_api_key_access(
        self, key_id: str, *, capabilities: tuple[str, ...], quota: int | None
    ) -> bool:
        """Replace what a key may do (spec V1 §1.3); ``False`` if unknown."""
        caps = self._checked_access(capabilities, quota)
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE api_keys SET capabilities = ?, quota = ? WHERE key_id = ?",
                (caps, quota, key_id),
            )
            return cur.rowcount > 0

    def create_api_key(
        self,
        key_id: str,
        role: str = "public",
        *,
        capabilities: tuple[str, ...] = ("search",),
        quota: int | None = None,
    ) -> tuple[str, ApiKeyRecord]:
        if role not in KEY_ROLES:
            raise ValueError(f"Unknown key role: {role!r}")
        caps = self._checked_access(capabilities, quota)
        secret = secrets.token_urlsafe(24)
        now = datetime.now(timezone.utc).isoformat()
        digest, variant = self._hash_with_variant(secret)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO api_keys(key_id, key_hash, prefix, status, created_at, hash_variant,
                                     role, capabilities, quota)
                VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?)
                """,
                (key_id, digest, secret[:8], now, variant, role, caps, quota),
            )
        return secret, ApiKeyRecord(
            key_id=key_id,
            status="active",
            created_at=now,
            prefix=secret[:8],
            role=role,
            capabilities=tuple(caps.split(",")) if caps else (),
            quota=quota,
        )

    def list_api_keys(self) -> list[ApiKeyRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT key_id, status, created_at, prefix, last_used_at, role, capabilities, quota "
                "FROM api_keys ORDER BY key_id"
            ).fetchall()
        return [ApiKeyRecord(**dict(row)) for row in rows]

    def set_key_status_by_key_id(self, key_id: str, status: str) -> bool:
        """Flip the status row identified by its public label."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE api_keys SET status = ? WHERE key_id = ?",
                (status, key_id),
            )
        return cur.rowcount > 0

    def revoke_public_keys(self) -> list[str]:
        """Revoke every partner (``public``) key not revoked yet, in one transaction.

        Lot L6-g (spec V1 §13.4). Administration keys stay: the operator
        keeps the console. Returns the labels revoked.
        """
        with self._connect() as conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            labels = [
                str(row["key_id"])
                for row in conn.execute(
                    "SELECT key_id FROM api_keys WHERE role = 'public' AND status != 'revoked' "
                    "ORDER BY key_id"
                )
            ]
            conn.execute(
                "UPDATE api_keys SET status = 'revoked' WHERE role = 'public' "
                "AND status != 'revoked'"
            )
            conn.execute(
                "DELETE FROM ui_sessions WHERE key_id IN "
                "(SELECT key_id FROM api_keys WHERE role = 'public')"
            )
        return labels

    def set_key_status_by_secret(self, secret: str, status: str) -> bool:
        """Flip the status row identified by its raw key value (hashed for lookup).

        Tries every known hash variant so legacy SHA-256 rows remain
        reachable by secret even after the pepper is enabled.
        """
        hashes = [digest for digest, _ in self._candidate_hashes(secret)]
        placeholders = ",".join("?" for _ in hashes)
        # `placeholders` is a fixed string of question marks; never a user
        # value. Parameterization on `hashes` is preserved.
        sql = f"UPDATE api_keys SET status = ? WHERE key_hash IN ({placeholders})"  # noqa: S608
        with self._connect() as conn:
            cur = conn.execute(sql, (status, *hashes))
        return cur.rowcount > 0

    def rotate_api_key(self, key_id: str) -> str | None:
        """Generate a fresh secret for ``key_id`` and replace the stored hash.

        Returns the new raw secret (only time it is ever disclosed), or None
        when the key_id is unknown. The new hash always uses the store's
        current variant — rotation is how an operator migrates a legacy
        SHA-256 row onto the pepper.
        """
        new_secret = secrets.token_urlsafe(24)
        digest, variant = self._hash_with_variant(new_secret)
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE api_keys SET key_hash = ?, prefix = ?, status = 'active', "
                "hash_variant = ? WHERE key_id = ?",
                (digest, new_secret[:8], variant, key_id),
            )
            if cur.rowcount == 0:
                return None
        return new_secret

    def set_key_status(self, secret_or_key_id: str, status: str) -> bool:
        """Legacy shim: try key_id first, fall back to secret.

        Prefer :meth:`set_key_status_by_key_id` or :meth:`set_key_status_by_secret`
        in new code to avoid SQL clauses that match on either column at once.
        """
        if self.set_key_status_by_key_id(secret_or_key_id, status):
            return True
        return self.set_key_status_by_secret(secret_or_key_id, status)

    def validate_api_key(self, secret: str | None) -> ApiKeyRecord | None:
        """Look the secret up under every supported hash variant.

        When a pepper is configured the HMAC variant is checked first, so
        freshly minted keys win the hot path; legacy SHA-256 rows still
        validate until the operator rotates them.
        """
        if not secret:
            return None
        hashes = [digest for digest, _ in self._candidate_hashes(secret)]
        placeholders = ",".join("?" for _ in hashes)
        # placeholders is a fixed count of literal question marks.
        sql = f"SELECT key_id, status, created_at, prefix, last_used_at, role, capabilities, quota FROM api_keys WHERE key_hash IN ({placeholders})"  # noqa: S608
        with self._connect() as conn:
            row = conn.execute(sql, tuple(hashes)).fetchone()
            if not row:
                return None
            record = ApiKeyRecord(**dict(row))
            if record.status != "active":
                return None
            conn.execute(
                "UPDATE api_keys SET last_used_at = ? WHERE key_id = ?",
                (datetime.now(timezone.utc).isoformat(), record.key_id),
            )
            return record

    @staticmethod
    def _hash_session_token(token: str) -> str:
        # Same primitive as _hash_key; DB rows never store the raw cookie.
        return hashlib.sha256(token.encode()).hexdigest()

    def create_ui_session(self, key_id: str, ttl_hours: int = 12) -> str:
        token = secrets.token_urlsafe(32)
        token_hash = self._hash_session_token(token)
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(hours=max(1, int(ttl_hours)))).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO ui_sessions(token, key_id, created_at, expires_at, "
                "last_activity_at) VALUES (?, ?, ?, ?, ?)",
                (token_hash, key_id, now.isoformat(), expires_at, now.isoformat()),
            )
        return token

    def get_ui_session_key_id(
        self, token: str | None, *, idle_timeout_minutes: int = 0
    ) -> str | None:
        """Return the ``key_id`` owning ``token``, or ``None``.

        ``idle_timeout_minutes`` (0 = disabled) kicks sessions that
        have not seen any activity for N minutes. Every successful
        lookup bumps ``last_activity_at``, which also serves as a
        telemetry anchor for ``/admin/v1/status``.
        """
        if not token:
            return None
        token_hash = self._hash_session_token(token)
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT key_id, expires_at, last_activity_at FROM ui_sessions WHERE token = ?",
                (token_hash,),
            ).fetchone()
            if not row:
                return None
            expires_at = row["expires_at"]
            if expires_at is not None and expires_at <= now_iso:
                conn.execute("DELETE FROM ui_sessions WHERE token = ?", (token_hash,))
                return None
            # Idle timeout: kick if the last activity predates the cutoff.
            if idle_timeout_minutes > 0:
                last = row["last_activity_at"] or row["expires_at"] or now_iso
                cutoff = (now - timedelta(minutes=int(idle_timeout_minutes))).isoformat()
                if last <= cutoff:
                    conn.execute("DELETE FROM ui_sessions WHERE token = ?", (token_hash,))
                    return None
            # Touch the activity timestamp so subsequent reads shift
            # the idle window forward.
            conn.execute(
                "UPDATE ui_sessions SET last_activity_at = ? WHERE token = ?",
                (now_iso, token_hash),
            )
        return str(row["key_id"])

    def invalidate_sessions_for_key_id(self, key_id: str) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM ui_sessions WHERE key_id = ?", (key_id,))
        return int(cur.rowcount or 0)

    def delete_ui_session(self, token: str | None) -> None:
        if not token:
            return
        token_hash = self._hash_session_token(token)
        with self._connect() as conn:
            conn.execute("DELETE FROM ui_sessions WHERE token = ?", (token_hash,))

    def purge_expired_ui_sessions(self) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM ui_sessions WHERE expires_at IS NOT NULL AND expires_at <= ?",
                (now_iso,),
            )
        return int(cur.rowcount or 0)

    # -- Setup wizard drafts (Sprint 14) -------------------------------------
    # Drafts may hold a backend password typed into the wizard until it is
    # published; an abandoned draft must not keep it forever (P2.6).
    SETUP_DRAFT_MAX_AGE_HOURS = 24

    def load_setup_draft(self, key_id: str) -> tuple[dict[str, object], str] | None:
        """Return ``(payload, step)`` for ``key_id``; ``None`` if absent or expired."""
        self.purge_expired_setup_drafts()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload, step FROM setup_drafts WHERE key_id = ?",
                (key_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["payload"])
        except (ValueError, TypeError):
            # Corrupt row: treat as absent; the caller will rebuild.
            return None
        if not isinstance(data, dict):
            return None
        return data, str(row["step"])

    def save_setup_draft(self, key_id: str, payload: dict[str, object], step: str) -> None:
        """Upsert a wizard draft for ``key_id``."""
        now_iso = datetime.now(timezone.utc).isoformat()
        serialized = json.dumps(payload, sort_keys=True)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO setup_drafts(key_id, payload, step, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key_id) DO UPDATE SET
                    payload = excluded.payload,
                    step = excluded.step,
                    updated_at = excluded.updated_at
                """,
                (key_id, serialized, step, now_iso),
            )

    def purge_expired_setup_drafts(self, max_age_hours: int | None = None) -> int:
        """Delete drafts untouched for ``max_age_hours`` (default 24 h)."""
        hours = self.SETUP_DRAFT_MAX_AGE_HOURS if max_age_hours is None else max_age_hours
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM setup_drafts WHERE updated_at < ?", (cutoff,))
        return int(cur.rowcount or 0)

    def delete_setup_draft(self, key_id: str) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM setup_drafts WHERE key_id = ?", (key_id,))

    # -- The simple assistant (lot L6-f) --------------------------------------
    def load_assistant_state(self) -> dict[str, object] | None:
        """Where the simple assistant stands; ``None`` if it never started."""
        with self._connect() as conn:
            row = conn.execute("SELECT payload FROM assistant_state WHERE id = 1").fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row["payload"])
        except (ValueError, TypeError):
            return None
        return data if isinstance(data, dict) else None

    def save_assistant_state(self, payload: dict[str, object]) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO assistant_state (id, payload, updated_at) VALUES (1, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET payload = excluded.payload, "
                "updated_at = excluded.updated_at",
                (json.dumps(payload, sort_keys=True), now_iso),
            )

    def delete_assistant_state(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM assistant_state WHERE id = 1")

    # -- First-run OTP tokens (Sprint 16) ------------------------------------
    def create_setup_otp(self, key_id: str, *, ttl_seconds: int = 300) -> str:
        """Mint a one-time token redeemable at ``/admin/setup-otp/{token}``.

        Returns the raw token (shown once to the CLI user). Only its
        SHA-256 hash lands in the DB, so an attacker with read access
        to the state file cannot replay it.
        """
        token = secrets.token_urlsafe(24)
        digest = hashlib.sha256(token.encode()).hexdigest()
        now = datetime.now(timezone.utc)
        expires = (now + timedelta(seconds=max(30, int(ttl_seconds)))).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO setup_otps(token_hash, key_id, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (digest, key_id, now.isoformat(), expires),
            )
        return token

    def consume_setup_otp(self, token: str | None) -> str | None:
        """Spend the OTP and return the owner ``key_id``, or ``None``.

        The token is matched by hash, must not be expired, and must not
        have been consumed already. Consumption is recorded inline so a
        replay attempt gets ``None`` rather than a second admin session.
        """
        if not token:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        with self._connect() as conn:
            # Single conditional UPDATE: SQLite serializes writers, so exactly
            # one concurrent caller sees rowcount == 1. The former
            # SELECT-then-UPDATE let parallel requests all redeem the same
            # token (audit 2026-12, P2.4).
            cur = conn.execute(
                """
                UPDATE setup_otps SET consumed_at = ?
                WHERE token_hash = ? AND consumed_at IS NULL AND expires_at > ?
                """,
                (now_iso, digest, now_iso),
            )
            if cur.rowcount != 1:
                return None
            row = conn.execute(
                "SELECT key_id FROM setup_otps WHERE token_hash = ?", (digest,)
            ).fetchone()
        return str(row["key_id"]) if row is not None else None

    def purge_expired_setup_otps(self) -> int:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM setup_otps WHERE expires_at <= ? OR consumed_at IS NOT NULL",
                (now_iso,),
            )
        return int(cur.rowcount or 0)

    # -- Import sources + runs (Sprint 22 + 27) ------------------------------
    def add_import_source(
        self,
        *,
        label: str,
        kind: str,
        url: str | None = None,
        metadata_prefix: str | None = None,
        set_spec: str | None = None,
        schema_profile: str = "library",
        schedule: str | None = None,
        next_run_at: str | None = None,
        address_scope: str = "auto",
    ) -> ImportSource:
        if address_scope not in {"auto", "internal"}:
            raise ValueError("address_scope must be 'auto' or 'internal'")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO import_sources(
                    label, kind, url, metadata_prefix, set_spec,
                    schema_profile, created_at, schedule, next_run_at,
                    address_scope
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    label,
                    kind,
                    url,
                    metadata_prefix,
                    set_spec,
                    schema_profile,
                    now,
                    schedule,
                    next_run_at,
                    address_scope,
                ),
            )
            row_id = int(cur.lastrowid or 0)
        return ImportSource(
            id=row_id,
            label=label,
            kind=kind,
            url=url,
            metadata_prefix=metadata_prefix,
            set_spec=set_spec,
            schema_profile=schema_profile,
            created_at=now,
            last_run_at=None,
            schedule=schedule,
            next_run_at=next_run_at,
            address_scope=address_scope,
        )

    def list_import_sources(self) -> list[ImportSource]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, label, kind, url, metadata_prefix, set_spec,
                       schema_profile, created_at, last_run_at,
                       schedule, next_run_at, address_scope
                FROM import_sources
                ORDER BY created_at DESC
                """
            ).fetchall()
        return [ImportSource(**dict(row)) for row in rows]

    def get_import_source(self, source_id: int) -> ImportSource | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, label, kind, url, metadata_prefix, set_spec,
                       schema_profile, created_at, last_run_at,
                       schedule, next_run_at, address_scope
                FROM import_sources WHERE id = ?
                """,
                (int(source_id),),
            ).fetchone()
        return ImportSource(**dict(row)) if row else None

    def list_due_import_sources(self, *, now: str) -> list[ImportSource]:
        """Return sources whose ``next_run_at`` is non-null and ``<= now``."""

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, label, kind, url, metadata_prefix, set_spec,
                       schema_profile, created_at, last_run_at,
                       schedule, next_run_at, address_scope
                FROM import_sources
                WHERE next_run_at IS NOT NULL AND next_run_at <= ?
                ORDER BY next_run_at ASC
                """,
                (now,),
            ).fetchall()
        return [ImportSource(**dict(row)) for row in rows]

    def set_import_source_schedule(
        self,
        source_id: int,
        *,
        schedule: str | None,
        next_run_at: str | None,
    ) -> bool:
        """Write back a new schedule + next_run_at. Returns ``True`` if the
        row existed."""

        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE import_sources SET schedule = ?, next_run_at = ? WHERE id = ?",
                (schedule, next_run_at, int(source_id)),
            )
        return int(cur.rowcount or 0) > 0

    def set_import_source_address_scope(self, source_id: int, address_scope: str) -> bool:
        """The declared perimeter of a source (decision I-60); ``True`` if it exists."""
        if address_scope not in {"auto", "internal"}:
            raise ValueError("address_scope must be 'auto' or 'internal'")
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE import_sources SET address_scope = ? WHERE id = ?",
                (address_scope, int(source_id)),
            )
        return int(cur.rowcount or 0) > 0

    def delete_import_source(self, source_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM import_sources WHERE id = ?", (int(source_id),))
        return int(cur.rowcount or 0) > 0

    def touch_import_source(self, source_id: int) -> None:
        """A synchronisation of the source was queued now (``last_run_at``)."""
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE import_sources SET last_run_at = ? WHERE id = ?", (now, int(source_id))
            )

    def purge_usage_events_older_than(self, retention_days: int) -> int:
        """Delete usage_events rows whose ISO timestamp predates the cutoff.

        Returns the number of rows removed. A non-positive ``retention_days``
        disables the purge and returns 0 without touching the table.
        """
        if retention_days <= 0:
            return 0
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(retention_days))).isoformat()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM usage_events WHERE timestamp < ?", (cutoff,))
        return int(cur.rowcount or 0)

    def log_usage_event(
        self,
        request_id: str,
        endpoint: str,
        method: str,
        status_code: int,
        api_key_id: str | None,
        subject: str,
        latency_ms: int,
        error_code: str | None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events(request_id, timestamp, endpoint, method, status_code, api_key_id, subject, latency_ms, error_code)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    datetime.now(timezone.utc).isoformat(),
                    endpoint,
                    method,
                    status_code,
                    api_key_id,
                    subject,
                    latency_ms,
                    error_code,
                ),
            )

    def list_recent_usage_events(self, limit: int = 100, offset: int = 0) -> list[UsageEvent]:
        safe_limit = max(1, min(int(limit), 1000))
        safe_offset = max(0, int(offset))
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT timestamp, endpoint, method, status_code, api_key_id, subject, latency_ms, error_code
                FROM usage_events
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (safe_limit, safe_offset),
            ).fetchall()
        return [UsageEvent(**dict(row)) for row in rows]

    def query_usage_events(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
        endpoint: str | None = None,
        status_min: int | None = None,
        status_max: int | None = None,
        since: str | None = None,
        until: str | None = None,
        key_id: str | None = None,
    ) -> tuple[list[UsageEvent], int]:
        """Filterable log query backing ``GET /admin/v1/logs``.

        Returns ``(page, total_matching)``. Every filter is optional;
        an omitted filter is not applied. Time filters accept the same
        ISO-8601 string format we write to the column, making
        ``since=2026-04-20T00:00:00+00:00`` a drop-in match.
        """
        safe_limit = max(1, min(int(limit), 1000))
        safe_offset = max(0, int(offset))
        where: list[str] = []
        params: list[object] = []
        if endpoint:
            where.append("endpoint = ?")
            params.append(endpoint)
        if status_min is not None:
            where.append("status_code >= ?")
            params.append(int(status_min))
        if status_max is not None:
            where.append("status_code <= ?")
            params.append(int(status_max))
        if since:
            where.append("timestamp >= ?")
            params.append(since)
        if until:
            where.append("timestamp <= ?")
            params.append(until)
        if key_id:
            where.append("api_key_id = ?")
            params.append(key_id)
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS c FROM usage_events {where_sql}",  # noqa: S608
                params,
            ).fetchone()
            total = int(total_row["c"]) if total_row else 0
            rows = conn.execute(
                f"""
                SELECT timestamp, endpoint, method, status_code, api_key_id, subject, latency_ms, error_code
                FROM usage_events
                {where_sql}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,  # noqa: S608
                (*params, safe_limit, safe_offset),
            ).fetchall()
        return [UsageEvent(**dict(row)) for row in rows], total

    def count_usage_events(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()
        return int(row["c"]) if row else 0

    def usage_summary(self) -> dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) AS c FROM usage_events").fetchone()["c"]
            errors = conn.execute(
                "SELECT COUNT(*) AS c FROM usage_events WHERE status_code >= 400"
            ).fetchone()["c"]
            keys = conn.execute(
                "SELECT COUNT(*) AS c FROM api_keys WHERE status = 'active'"
            ).fetchone()["c"]
        return {"events": int(total), "errors": int(errors), "active_keys": int(keys)}

    def public_usage_window(self, since: str) -> dict[str, int | None]:
        """Public requests since ``since`` (ISO-8601, UTC): counts and latency (L6-d).

        Public means a ``/v1/*`` route other than the probes: the console,
        the admin API and unmatched paths are not usage. 429 and 5xx are
        counted apart; p50 and p95 are nearest-rank percentiles of
        ``latency_ms`` (``None`` without a request). Nothing about who
        called is returned.
        """
        with self._connect() as conn:
            row = conn.execute(_PUBLIC_USAGE_COUNTS, (since,)).fetchone()
            total = int(row["total"])

            def percentile(share: float) -> int | None:
                if total == 0:
                    return None
                rank = max(1, -(-int(share * 100) * total // 100))  # ceil(share * total)
                found = conn.execute(_PUBLIC_USAGE_LATENCY, (since, rank - 1)).fetchone()
                return int(found["latency_ms"]) if found else None

            return {
                "total": total,
                "status_429": int(row["limited"]),
                "status_5xx": int(row["failed"]),
                "p50_ms": percentile(0.50),
                "p95_ms": percentile(0.95),
            }

    def active_key_counts(self) -> dict[str, int]:
        """Active API keys by role (``admin``, ``public``…), no identifier."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT role, COUNT(*) AS c FROM api_keys WHERE status = 'active' GROUP BY role"
            ).fetchall()
        return {str(r["role"]): int(r["c"]) for r in rows}

    def storage_stats(self) -> dict[str, object]:
        """Aggregate row counts, schema version and on-disk size.

        Safe to expose to operators (admin-only endpoint) — no secret
        material, only structural information useful for capacity planning
        and retention sanity checks.
        """
        stats: dict[str, object] = {}
        with self._connect() as conn:
            for table in ("api_keys", "ui_sessions", "usage_events", "schema_version"):
                # `table` comes from a fixed allowlist literal; never external.
                sql = f"SELECT COUNT(*) AS c FROM {table}"  # noqa: S608
                try:
                    count = conn.execute(sql).fetchone()["c"]
                except sqlite3.OperationalError:
                    count = None
                stats[f"rows_{table}"] = int(count) if count is not None else None
            stats["schema_version"] = _schema_version(conn)
        stats["db_path"] = str(self.db_path)
        try:
            stats["db_size_bytes"] = self.db_path.stat().st_size
        except OSError:
            stats["db_size_bytes"] = None
        return stats
