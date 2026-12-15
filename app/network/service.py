"""Network assistant service: declaration, checks and state (spec V1 §4.2).

The routes stay thin: they parse the form, call these functions and
render. Applying a declaration goes through the publication service like
any other configuration change.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.config.models import AppConfig
from app.errors import AppError
from app.network import probe
from app.runtime_paths import get_home_dir

# Shown on the dashboard and the assistant (spec V1 §13.1, I-13).
STATE_NOT_DECLARED = "not_declared"
STATE_LOCAL_ONLY = "local_only"  # « prêt localement, publication externe non validée »
STATE_VERIFIED = "external_verified"


def report_path() -> Path:
    return get_home_dir() / "data" / probe.REPORT_FILE


def _split(value: str) -> list[str]:
    return [item for item in re.split(r"[\s,]+", value.strip()) if item]


@dataclass(frozen=True)
class Declaration:
    public_base_url: str
    behind_proxy: bool
    trusted_proxies: list[str]
    allowed_hosts: list[str]

    @classmethod
    def from_form(cls, form: dict[str, str]) -> Declaration:
        behind = form.get("behind_proxy", "") == "yes"
        return cls(
            public_base_url=form.get("public_base_url", "").strip(),
            behind_proxy=behind,
            trusted_proxies=_split(form.get("trusted_proxies", "")) if behind else [],
            allowed_hosts=_split(form.get("allowed_hosts", "")),
        )


def candidate_config(live: AppConfig, declaration: Declaration) -> AppConfig:
    """The live configuration with this declaration, validated.

    Raises :class:`AppError` ``invalid_parameter`` with the model's message
    (never the submitted values) when the declaration is refused.
    """
    if not declaration.public_base_url:
        raise AppError(
            "invalid_parameter",
            "Enter the public address, e.g. https://collections.example.org",
            {"field": "public_base_url"},
        )
    if declaration.behind_proxy and not declaration.trusted_proxies:
        raise AppError(
            "invalid_parameter",
            "Enter the address of the reverse proxy (127.0.0.1 when it runs on this server)",
            {"field": "trusted_proxies"},
        )
    data = live.model_dump(mode="python")
    data["network"] = {
        "public_base_url": declaration.public_base_url,
        "trusted_proxies": declaration.trusted_proxies,
        "allowed_hosts": declaration.allowed_hosts,
    }
    try:
        return AppConfig.model_validate(data)
    except ValidationError as exc:
        messages = [str(e.get("msg", "")).removeprefix("Value error, ") for e in exc.errors()]
        raise AppError(
            "invalid_parameter", " ".join(m for m in messages if m), {"field": "network"}
        ) from None


def refuse_lockout(
    candidate: AppConfig,
    current_host: str | None,
    peer: str | None,
    header_names: Iterable[str],
) -> None:
    """Refuse a declaration that would cut off the console in use.

    The operator reaches this page through some address; if the new rules
    refuse it, the next page would answer ``invalid_host``. The same rule
    as the edge middleware (I-17): ``peer`` is the raw TCP peer, so a
    console reached through a published Docker port as ``localhost`` (the
    bridge gateway is not the loopback) is refused here too.
    """
    names = list(header_names)
    if not candidate.network.admits_host(current_host, peer, names):
        raise AppError(
            "invalid_parameter",
            "The address you are using to reach this console would be refused. Open "
            "the console through the public address or an SSH tunnel "
            "(http://127.0.0.1:<port>), or add this host name to the extra host "
            "names (a published Docker port does not count as this server).",
            {"field": "allowed_hosts"},
        )


def state(cfg: AppConfig) -> dict[str, Any]:
    """Network state for the dashboard and the assistant."""
    base = cfg.network.public_base_url
    if not base:
        return {"state": STATE_NOT_DECLARED, "public_base_url": None, "report": None}
    report = probe.load_report(report_path(), base)
    verified = bool(report and report.get("ok"))
    return {
        "state": STATE_VERIFIED if verified else STATE_LOCAL_ONLY,
        "public_base_url": base,
        "report": report,
    }


def run_and_record(cfg: AppConfig, **kwargs: Any) -> probe.NetworkReport:
    report = probe.run_checks(cfg.network, **kwargs)
    if report.public_base_url:
        probe.save_report(report_path(), report)
    return report
