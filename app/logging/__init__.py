"""Structured logging bootstrap.

Importing :func:`configure` idempotently wires ``structlog`` to emit JSON
events with an ISO timestamp and the module logger name. Stdlib ``logging``
handlers route into the same structlog renderer so third-party libraries
(``httpx``, ``uvicorn``) get the same format.
"""

from __future__ import annotations

import logging
import re
import sys
from typing import Any

import structlog

from app.env import env_str

_CONFIGURED = False

# ``scheme://user:password@host`` → ``scheme://***@host`` (audit 2026-12,
# P3.6). Backend and Redis URLs may carry credentials in their userinfo;
# no log line may echo them, whichever library formatted the message.
_URL_USERINFO_RE = re.compile(r"(?P<scheme>\b[A-Za-z][A-Za-z0-9+.-]*://)[^\s/@]+@")


# One-time admin sign-in links (``/admin/setup-otp/<token>``): the token
# is a live admin credential until used, so no log line carries it
# (L0-bis, audit V1). uvicorn's access log is the usual culprit.
_SETUP_OTP_RE = re.compile(r"(/admin/setup-otp/)[^\s?#\"']+")


def redact_url(value: str) -> str:
    """Strip URL userinfo and one-time sign-in tokens from ``value``."""
    value = _URL_USERINFO_RE.sub(r"\g<scheme>***@", value)
    return _SETUP_OTP_RE.sub(r"\g<1>***", value)


class RedactingFilter(logging.Filter):
    """stdlib filter applying :func:`redact_url` to a record's message args.

    Installed on loggers that do not go through structlog (uvicorn's
    access log formats ``args`` itself, after propagation is off).
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_url(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _redact(v) for k, v in record.args.items()}
        return True


def install_access_log_redaction() -> None:
    """Attach :class:`RedactingFilter` to the access / server loggers. Idempotent."""
    for name in ("uvicorn.access", "uvicorn.error", "uvicorn"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, RedactingFilter) for f in logger.filters):
            logger.addFilter(RedactingFilter())


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_url(value)
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_redact(v) for v in value)
    return value


def redact_secrets_processor(_: Any, __: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor: scrub URL credentials from every value."""
    return {k: _redact(v) for k, v in event_dict.items()}


# Libraries whose INFO lines echo full request URLs.
_NOISY_URL_LOGGERS = ("httpx", "httpcore")


def configure(level: str | int | None = None) -> None:
    """Configure structlog + stdlib logging. Idempotent."""
    global _CONFIGURED
    if _CONFIGURED:
        return

    log_level_name = level if isinstance(level, str) and level else env_str("LOG_LEVEL", "INFO")
    log_level = (
        log_level_name
        if isinstance(log_level_name, int)
        else getattr(logging, str(log_level_name).upper(), logging.INFO)
    )

    # Local import: app.tracing depends on app.logging at import time
    # (it calls get_logger). Deferring the import avoids the circular chain.
    from app.tracing import structlog_tracing_processor

    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        # OTel-aware: injects trace_id/span_id when configure_tracing() ran.
        # No-op otherwise; safe to include unconditionally.
        structlog_tracing_processor,
        # Last: also sees the rendered exception text.
        redact_secrets_processor,
    ]

    structlog.configure(
        processors=[*shared_processors, structlog.processors.JSONRenderer()],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=shared_processors,
        )
    )
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(log_level)
    for name in _NOISY_URL_LOGGERS:
        logging.getLogger(name).setLevel(max(log_level, logging.WARNING))
    install_access_log_redaction()

    _CONFIGURED = True


def get_logger(name: str | None = None) -> Any:
    """Return a bound structlog logger. Auto-configures on first call."""
    configure()
    return structlog.get_logger(name)
