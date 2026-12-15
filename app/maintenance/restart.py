"""Restart now, only when something restarts the process (decision I-33).

A restore prepared from the console is applied at the next start. The
console offers to restart Silene only when a supervisor will start it
again:

* ``SILENE_SUPERVISOR=systemd``: the unit of the server archive, which
  has ``RestartForceExitStatus=75``: ``silene run`` drains, then exits 75
  (``EX_TEMPFAIL``) and systemd starts it again;
* ``SILENE_SUPERVISOR=container``: the Kubernetes manifest
  (``restartPolicy: Always``) and compose (``restart: unless-stopped``);
  ``silene run`` exits 75 the same way;
* the desktop launcher, by an in-memory flag (as decision I-28): it owns
  the process and starts its server again.

Otherwise there is no button: the page says to stop and start Silene.
The variable only shows a button; it grants nothing, and a process that
cannot stop itself cleanly (``uvicorn`` started by hand, ``--reload``)
registers no stopper, so offers nothing.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from app.env import env_str, var_name
from app.errors import AppError

logger = logging.getLogger("silene.restart")

EXIT_RESTART = 75  # EX_TEMPFAIL: systemd's RestartForceExitStatus
SUPERVISORS: frozenset[str] = frozenset({"systemd", "container"})
VARIABLE = "SUPERVISOR"


class RestartControl:
    """Whether this process can be restarted, and the request to do it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stopper: Callable[[], None] | None = None
        self._desktop = False
        self._requested = False

    def register(self, stopper: Callable[[], None], *, desktop: bool = False) -> None:
        """The server that can stop this process cleanly (``silene run``, the launcher)."""
        with self._lock:
            self._stopper = stopper
            self._desktop = desktop
            self._requested = False

    def unregister(self) -> None:
        with self._lock:
            self._stopper = None
            self._desktop = False

    def supervisor(self) -> str | None:
        """Who starts Silene again: ``systemd``, ``container``, ``desktop``, or ``None``."""
        if self._desktop:
            return "desktop"
        declared = env_str(VARIABLE).strip().lower()
        if not declared:
            return None
        if declared not in SUPERVISORS:
            logger.warning(
                "restart_supervisor_unknown %s=%r: no restart offered (systemd, container)",
                var_name(VARIABLE),
                declared,
            )
            return None
        return declared

    def desktop_stopper(self) -> Callable[[], None] | None:
        """What stops the desktop launcher's server, else ``None`` (decision I-38)."""
        with self._lock:
            return self._stopper if self._desktop else None

    @property
    def available(self) -> bool:
        return self._stopper is not None and self.supervisor() is not None

    @property
    def requested(self) -> bool:
        return self._requested

    def state(self) -> dict[str, object]:
        return {
            "available": self.available,
            "supervisor": self.supervisor(),
            "requested": self._requested,
        }

    def request(self) -> Callable[[], None]:
        """Mark the restart asked for; return what stops the server (call it after answering)."""
        with self._lock:
            stopper = self._stopper
            if stopper is None or self.supervisor() is None:
                raise AppError(
                    "restart_unavailable",
                    "Nothing would start Silene again here: stop it, then start it again "
                    f"yourself (no supervisor declared in {var_name(VARIABLE)}, or this "
                    "process was not started by `silene run` or the desktop launcher)",
                    status_code=409,
                )
            self._requested = True
        logger.warning("restart_requested supervisor=%s", self.supervisor())
        return stopper

    def consume(self) -> bool:
        """``True`` once if a restart was asked for (the server has stopped)."""
        with self._lock:
            asked, self._requested = self._requested, False
            return asked


control = RestartControl()
