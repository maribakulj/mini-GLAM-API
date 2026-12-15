"""Write a configuration the way Silene reads it: its active revision (I-31)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config.manager import ConfigManager
from app.config.models import AppConfig
from app.config.revisions import RevisionInfo, RevisionNote


def write_active_config(home: Path, config: AppConfig | dict[str, Any]) -> RevisionInfo:
    """A new revision of ``home``'s configuration, made active (no checks)."""
    if isinstance(config, dict):
        config = AppConfig.model_validate(config)
    return ConfigManager(home).save(config, note=RevisionNote(reason="test", origin="init"))
