"""Pre-rename installations keep working (EGG-API → Silene).

``EGG_*`` variables are read as deprecated aliases of ``SILENE_*``, and
the old file names (``config/egg.yaml``, ``data/egg_state.sqlite3``, the
``EGG-API`` desktop directory) are used in place when the new ones do
not exist. Nothing is moved.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

from app import env as env_mod
from app.config.models import BackendAuthConfig
from app.runtime_paths import (
    desktop_home_dir,
    get_config_path,
    get_home_dir,
    get_state_db_path,
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HOME", "ENV", "CONFIG_PATH", "STATE_DB_PATH"):
        monkeypatch.delenv(f"SILENE_{name}", raising=False)
        monkeypatch.delenv(f"EGG_{name}", raising=False)
    monkeypatch.setattr(env_mod, "_warned", set())


def test_legacy_variable_is_read_with_one_warning(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("EGG_HOME", str(tmp_path))
    with caplog.at_level(logging.WARNING, logger="silene.env"):
        assert get_home_dir() == tmp_path
        assert get_home_dir() == tmp_path
    warnings = [r for r in caplog.records if "EGG_HOME is deprecated" in r.getMessage()]
    assert len(warnings) == 1 and "SILENE_HOME" in warnings[0].getMessage()


def test_new_variable_wins_over_the_legacy_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("EGG_HOME", str(tmp_path / "old"))
    monkeypatch.setenv("SILENE_HOME", str(tmp_path / "new"))
    assert get_home_dir() == tmp_path / "new"


def test_legacy_backend_secret_prefix_is_still_accepted() -> None:
    for name in ("SILENE_BACKEND_PASSWORD", "EGG_BACKEND_PASSWORD"):
        auth = BackendAuthConfig(mode="basic", username="u", password_env=name)
        assert auth.password_env == name


def test_pre_rename_files_are_used_in_place(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("SILENE_HOME", str(tmp_path))
    assert get_config_path() == tmp_path / "config" / "silene.yaml"
    assert get_state_db_path("data/silene_state.sqlite3") == tmp_path / "data/silene_state.sqlite3"
    (tmp_path / "config").mkdir()
    (tmp_path / "data").mkdir()
    (tmp_path / "config" / "egg.yaml").write_text("{}")
    (tmp_path / "data" / "egg_state.sqlite3").write_bytes(b"")
    assert get_config_path() == tmp_path / "config" / "egg.yaml"
    assert get_state_db_path("data/silene_state.sqlite3") == tmp_path / "data/egg_state.sqlite3"
    assert get_state_db_path(None) == tmp_path / "data/egg_state.sqlite3"
    # An explicit path in the config is never redirected.
    assert get_state_db_path("data/other.sqlite3") == tmp_path / "data/other.sqlite3"
    # Once the new files exist they win.
    (tmp_path / "config" / "silene.yaml").write_text("{}")
    assert get_config_path() == tmp_path / "config" / "silene.yaml"


@pytest.mark.skipif(sys.platform in {"darwin", "win32"}, reason="XDG layout")
def test_pre_rename_desktop_directory_is_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert desktop_home_dir() == tmp_path / "silene"
    (tmp_path / "egg-api").mkdir()
    assert desktop_home_dir() == tmp_path / "egg-api"
    (tmp_path / "silene").mkdir()
    assert desktop_home_dir() == tmp_path / "silene"


def test_legacy_cli_name_warns_and_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        import tomllib as toml  # Python 3.11+
    except ModuleNotFoundError:  # pragma: no cover - Python 3.10
        import tomli as toml  # type: ignore[import-not-found,no-redef]

    from app import cli

    scripts = toml.loads(Path("pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["silene"] == "app.cli:main"
    assert scripts["egg-api"] == "app.cli:legacy_main"

    monkeypatch.setattr(cli, "main", lambda: 0)
    assert cli.legacy_main() == 0
    assert "use `silene`" in capsys.readouterr().err
