"""Structured logging bootstrap.

Importing :func:`configure` idempotently wires ``structlog`` to emit JSON
events with an ISO timestamp and the module logger name. Stdlib ``logging``
handlers route into the same structlog renderer so third-party libraries
(``httpx``, ``uvicorn``) get the same format.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import Any

import structlog

_CONFIGURED = False

# ``scheme://user:password@host`` → ``scheme://***@host`` (audit 2026-12,
# P3.6). Backend and Redis URLs may carry credentials in their userinfo;
# no log line may echo them, whichever library formatted the message.
_URL_USERINFO_RE = re.compile(r"(?P<scheme>\b[A-Za-z][A-Za-z0-9+.-]*://)[^\s/@]+@")


def redact_url(value: str) -> str:
    """Strip the userinfo part of every URL found in ``value``."""
    return _URL_USERINFO_RE.sub(r"\g<scheme>***@", value)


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

    log_level_name = (
        level if isinstance(level, str) and level else os.getenv("EGG_LOG_LEVEL", "INFO")
    )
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

    _CONFIGURED = True


def get_logger(name: str | None = None):
    """Return a bound structlog logger. Auto-configures on first call."""
    configure()
    return structlog.get_logger(name)
