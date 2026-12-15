from __future__ import annotations

import contextlib
import os
import secrets
import stat
import sys
from pathlib import Path

from app.env import env, env_str, var_name

# Windows opens a descriptor in text mode unless asked: bytes would be
# rewritten (LF to CRLF), breaking digests and archives.
_O_BINARY = getattr(os, "O_BINARY", 0)

DEFAULT_HOME_DIR = Path(".")
DEFAULT_STATE_DB_RELATIVE = Path("data/silene_state.sqlite3")
DEFAULT_MIRROR_DB_RELATIVE = Path("data/mirror.sqlite3")
DEFAULT_BOOTSTRAP_KEY_FILE = Path("data/bootstrap_admin.key")
DEFAULT_CSRF_KEY_FILE = Path("data/csrf_signing.key")
DEFAULT_OAI_TOKEN_KEY_FILE = Path("data/oai_token.key")

LEGACY_INSECURE_BOOTSTRAP_KEY = "admin-change-me"


def desktop_home_dir() -> Path:
    """Return the OS-native user-data directory for the desktop bundle.

    Matches what operators expect from a packaged app:

    - Windows: ``%APPDATA%\\Silene`` (with a safe fallback),
    - macOS:   ``~/Library/Application Support/Silene``,
    - Linux:   ``$XDG_DATA_HOME/silene`` or ``~/.local/share/silene``.

    The CLI flow keeps honouring the plain working directory so a
    ``silene init`` in a checkout still writes to ``./config`` /
    ``./data``. The Briefcase launcher sets ``SILENE_HOME`` to this
    value before importing the app, which means every other module
    goes through :func:`get_home_dir` and picks the override up.
    """
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Silene"
    if os.name == "nt":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / "Silene"
        return Path.home() / "AppData" / "Roaming" / "Silene"
    # Linux + other POSIX (BSD, etc.): lowercase, XDG convention.
    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return base / "silene"


def get_home_dir() -> Path:
    return Path(env_str("HOME", str(DEFAULT_HOME_DIR))).expanduser()


def staging_dir() -> Path:
    """``SILENE_HOME/tmp``: where an uploaded file waits for its job (I-8, SEC-04)."""
    return get_home_dir() / "tmp"


def staged_file(value: object) -> Path:
    """``value`` as a file Silene staged in :func:`staging_dir`; ``409 invalid_file`` otherwise.

    The paths of staged files are read back from the state database (the
    assistant's file, a queued job's ``file_path``), which a restore may
    have brought from elsewhere: never trusted. Absolute, not a link,
    and, resolved, directly in the staging directory; nothing else is
    read or deleted.
    """
    from app.errors import AppError

    refused = AppError(
        "invalid_file",
        "The file named is not one Silene keeps for an import: give the file again",
        status_code=409,
    )
    if not isinstance(value, str) or not value or "\x00" in value:
        raise refused
    path = Path(value)
    if not path.is_absolute() or path.is_symlink():
        raise refused
    root = staging_dir().resolve()
    if path.resolve().parent != root:
        raise refused
    return path


def get_env() -> str:
    return env_str("ENV", "development").strip().lower()


def is_production() -> bool:
    return get_env() == "production"


def get_state_db_path(config_db_path: str | None = None) -> Path:
    override = env("STATE_DB_PATH")
    if override:
        return Path(override).expanduser()
    if config_db_path:
        # A relative ``storage.sqlite_path`` is anchored at SILENE_HOME, not at
        # the process CWD (audit 2026-12, P3.12): the same config used to
        # open a different database depending on where the service started.
        path = Path(config_db_path).expanduser()
        if path.is_absolute():
            return path
        if path != DEFAULT_STATE_DB_RELATIVE:
            return get_home_dir() / path
    return get_home_dir() / DEFAULT_STATE_DB_RELATIVE


def get_mirror_db_path() -> Path:
    """The mirror store (decision D-1): ``SILENE_MIRROR_DB_PATH`` or
    ``SILENE_HOME/data/mirror.sqlite3``, distinct from the state database."""
    override = env("MIRROR_DB_PATH")
    if override:
        return Path(override).expanduser()
    return get_home_dir() / DEFAULT_MIRROR_DB_RELATIVE


def get_secrets_dir() -> Path:
    """Directory holding secret sidecars written by the config manager."""
    return get_home_dir() / "secrets"


def write_private_file(path: Path, text: str) -> None:
    """Create/replace ``path`` with mode 0600 from the first byte.

    ``write_text`` + ``chmod`` left a window where a secret was readable
    with the umask's permissions (audit 2026-12, P3.12).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags | _O_BINARY, 0o600)
    try:
        with contextlib.suppress(OSError, AttributeError):
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)


def get_bootstrap_key_path() -> Path:
    override = env("BOOTSTRAP_KEY_PATH")
    if override:
        return Path(override).expanduser()
    return get_home_dir() / DEFAULT_BOOTSTRAP_KEY_FILE


def get_csrf_key_path() -> Path:
    override = env("CSRF_KEY_PATH")
    if override:
        return Path(override).expanduser()
    return get_home_dir() / DEFAULT_CSRF_KEY_FILE


def resolve_csrf_signing_key() -> bytes:
    """Return the persistent CSRF signing key, creating it if absent.

    The key lives in a 0600 sidecar under SILENE_HOME so admin tokens
    survive process restarts — otherwise every deploy invalidates the
    CSRF tokens baked into every open admin tab, forcing a reload.

    Operators can pin the value via ``SILENE_CSRF_SIGNING_KEY`` (hex) or
    relocate the sidecar via ``SILENE_CSRF_KEY_PATH``. On a multi-node
    deploy both nodes must share the same value; the env var is the
    right affordance there.
    """
    env_value = env_str("CSRF_SIGNING_KEY", "").strip()
    if env_value:
        try:
            return bytes.fromhex(env_value)
        except ValueError as exc:
            raise RuntimeError(
                "SILENE_CSRF_SIGNING_KEY is not valid hex (needs 64 hex chars for 32 bytes)."
            ) from exc

    sidecar = get_csrf_key_path()
    try:
        raw = sidecar.read_text().strip()
    except OSError:
        raw = ""
    if raw:
        try:
            return bytes.fromhex(raw)
        except ValueError:
            # Corrupt sidecar — regenerate rather than crash at import.
            raw = ""

    generated = secrets.token_bytes(32)
    write_private_file(sidecar, generated.hex())
    return generated


_OAI_KEY_CACHE: dict[str, bytes] = {}


def resolve_oai_token_key() -> bytes:
    """HMAC key for OAI-PMH resumption tokens (phase 2, R2.2, DP-7).

    ``SILENE_OAI_TOKEN_KEY`` (hex) pins it, which a multi-node deployment
    needs; otherwise a 0600 sidecar under SILENE_HOME is created once, so a
    restart does not invalidate tokens in flight. Deleting the sidecar
    rotates the key and invalidates every outstanding token.
    """
    env_value = env_str("OAI_TOKEN_KEY", "").strip()
    if env_value:
        try:
            return bytes.fromhex(env_value)
        except ValueError as exc:
            raise RuntimeError("SILENE_OAI_TOKEN_KEY is not valid hex.") from exc
    sidecar = get_home_dir() / DEFAULT_OAI_TOKEN_KEY_FILE
    cached = _OAI_KEY_CACHE.get(str(sidecar))
    if cached is not None and sidecar.exists():
        return cached
    raw = _read_sidecar_key(sidecar) or ""
    try:
        key = bytes.fromhex(raw) if len(raw) >= 64 else b""
    except ValueError:
        key = b""
    if not key:
        key = secrets.token_bytes(32)
        write_private_file(sidecar, key.hex())
    _OAI_KEY_CACHE[str(sidecar)] = key
    return key


def _read_sidecar_key(path: Path) -> str | None:
    try:
        value = path.read_text().strip()
        return value or None
    except OSError:
        return None


def _write_sidecar_key(path: Path, key: str) -> None:
    write_private_file(path, key)


def resolve_bootstrap_admin_key(config_value: str) -> tuple[str, bool]:
    """Return (bootstrap_admin_key, was_generated).

    Precedence: env var > config value > sidecar file > auto-generate (dev only).
    In production, refuses to start if neither env nor config nor sidecar provides a key.
    Never accepts the legacy insecure default ``admin-change-me``.
    """
    env_value = env_str("BOOTSTRAP_ADMIN_KEY", "").strip()
    if env_value:
        if env_value == LEGACY_INSECURE_BOOTSTRAP_KEY:
            raise RuntimeError(
                "SILENE_BOOTSTRAP_ADMIN_KEY is set to the insecure default 'admin-change-me'. "
                "Set it to a strong random value."
            )
        return env_value, False

    trimmed = (config_value or "").strip()
    if trimmed and trimmed != LEGACY_INSECURE_BOOTSTRAP_KEY:
        return trimmed, False

    sidecar_path = get_bootstrap_key_path()
    sidecar = _read_sidecar_key(sidecar_path)
    if sidecar and sidecar != LEGACY_INSECURE_BOOTSTRAP_KEY:
        return sidecar, False

    if is_production():
        raise RuntimeError(
            "Refusing to start in production: no bootstrap admin key provided. "
            f"Set SILENE_BOOTSTRAP_ADMIN_KEY or write the key to {sidecar_path} (mode 0600). "
            "auth.bootstrap_admin_key in the YAML is not a durable source: it is "
            "removed whenever the configuration is saved from the admin API or UI."
        )

    generated = secrets.token_urlsafe(32)
    _write_sidecar_key(sidecar_path, generated)
    return generated, True


def describe_bootstrap_key_source(config_value: str) -> str:
    """Where the bootstrap admin key lives, for messages that must not print it.

    Mirrors the precedence of :func:`resolve_bootstrap_admin_key`.
    """
    if env_str("BOOTSTRAP_ADMIN_KEY", "").strip():
        return f"the {var_name('BOOTSTRAP_ADMIN_KEY')} environment variable"
    trimmed = (config_value or "").strip()
    if trimmed and trimmed != LEGACY_INSECURE_BOOTSTRAP_KEY:
        return "auth.bootstrap_admin_key in the configuration file"
    return str(get_bootstrap_key_path())


def get_bootstrap_admin_key(config_value: str) -> str:
    """Backwards-compatible wrapper returning only the key (legacy callers)."""
    key, _ = resolve_bootstrap_admin_key(config_value)
    return key


# Env vars operators commonly use to declare a worker count.  We read all
# three because different process managers pick different conventions:
# gunicorn's ``$WEB_CONCURRENCY``, uvicorn/systemd's ``$UVICORN_WORKERS``,
# and ``$SILENE_WORKERS`` as an explicit override.
_WORKER_ENV_VARS: tuple[str, ...] = (
    "SILENE_WORKERS",
    "WEB_CONCURRENCY",
    "UVICORN_WORKERS",
)


def declared_worker_count() -> int:
    """Return the operator-declared worker count (best-effort; defaults to 1).

    Only honored for env vars that parse cleanly as a positive integer.
    A malformed value is treated as "unknown" rather than crashing boot.
    """
    for name in _WORKER_ENV_VARS:
        raw = os.getenv(name, "").strip()
        if not raw:
            continue
        try:
            value = int(raw)
        except ValueError:
            continue
        if value > 0:
            return value
    return 1


def check_rate_limit_worker_safety() -> None:
    """Refuse to boot with a multi-worker config but no shared rate limiter.

    The in-memory limiter is per-process: with N workers an attacker
    effectively gets N times the published quota, making the rate limit
    advertised in the docs a lie.  Require an explicit
    ``SILENE_RATE_LIMIT_REDIS_URL`` in production, warn in development.
    """
    workers = declared_worker_count()
    if workers <= 1:
        return
    if env_str("RATE_LIMIT_REDIS_URL", "").strip():
        return
    message = (
        f"Silene was started with {workers} workers but no "
        "SILENE_RATE_LIMIT_REDIS_URL is configured. The in-memory rate limiter "
        "is per-process, so every worker has its own counter — the effective "
        "public limit is silently multiplied by the worker count. "
        "Either set SILENE_RATE_LIMIT_REDIS_URL to a reachable Redis, or run "
        "with a single worker."
    )
    if is_production():
        raise RuntimeError(message)
    # Dev: loud warning on stderr, but don't block the CLI loop.
    import sys

    sys.stderr.write(f"[Silene] WARNING: {message}\n")
