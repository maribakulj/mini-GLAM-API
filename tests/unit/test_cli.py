from __future__ import annotations

import json
from pathlib import Path

from app import cli


def test_init_writes_revision_1_and_the_state(tmp_path: Path, monkeypatch, capsys) -> None:
    home = tmp_path / "home"
    state = tmp_path / "state" / "silene.sqlite3"
    monkeypatch.setenv("SILENE_STATE_DB_PATH", str(state))
    monkeypatch.setenv("SILENE_BOOTSTRAP_ADMIN_KEY", "bootstrap-test")

    parser = cli.build_parser()
    args = parser.parse_args(["init"])
    rc = args.func(args)
    assert rc == 0
    pointer = json.loads((home / "config" / "active.json").read_text())
    assert pointer["revision"] == 1
    assert (home / "config" / "revisions" / "1" / "silene.yaml").exists()
    assert state.exists()
    out = capsys.readouterr().out
    assert "Initialized state DB" in out
    assert "revision 1" in out

    # Again: nothing is overwritten (``--force`` writes a new revision).
    assert args.func(args) == 0
    assert "already initialised (revision 1)" in capsys.readouterr().out
    forced = parser.parse_args(["init", "--force"])
    assert forced.func(forced) == 0
    assert json.loads((home / "config" / "active.json").read_text())["revision"] == 2


def test_check_config_fails_cleanly_when_missing(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("SILENE_HOME", str(tmp_path / "empty"))
    parser = cli.build_parser()
    args = parser.parse_args(["check-config"])
    rc = args.func(args)
    assert rc == 2
    err = capsys.readouterr().err
    assert "Configuration check failed" in err


def test_print_paths_json_output(tmp_path: Path, monkeypatch, capsys) -> None:
    state = tmp_path / "data" / "state.sqlite3"
    monkeypatch.setenv("SILENE_HOME", str(tmp_path / "empty"))
    monkeypatch.setenv("SILENE_STATE_DB_PATH", str(state))

    parser = cli.build_parser()
    args = parser.parse_args(["print-paths"])
    rc = args.func(args)
    assert rc == 0

    output = json.loads(capsys.readouterr().out)
    assert output["config_path"] == str(tmp_path / "empty" / "config")
    assert output["config_exists"] is False
    assert output["config_revision"] is None
    assert output["state_db_path"] == str(state)


def test_the_cli_refuses_the_renamed_config_variable(monkeypatch, capsys) -> None:
    monkeypatch.setenv("SILENE_CONFIG_PATH", "/etc/silene/silene.yaml")
    monkeypatch.setattr("sys.argv", ["silene", "print-paths"])
    assert cli.main() == 2
    err = capsys.readouterr().err
    assert "SILENE_CONFIG_SEED" in err and "config_path_renamed" in err
