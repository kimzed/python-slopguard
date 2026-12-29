"""Where the settings are: slopguard.toml, or `[tool.slopguard]` in pyproject.toml."""

import json

import pytest
from conftest import copy_fixture, stop_input

from slopguard.cli import main
from slopguard.config import DEFAULTS, ConfigError, load_config, load_settings
from slopguard.hooks import run_stop

OWN = 'max_findings = 3\n[edit]\nmax_complexity = 8\n[types.forbidden]\n"numpy.ndarray" = false\n'
NOTE = "slopguard.toml is used, [tool.slopguard] in pyproject.toml is ignored"


def test_same_keys_without_the_prefix(tmp_path):
    (tmp_path / "slopguard.toml").write_text(OWN)
    config = load_config(tmp_path)
    assert (config["max_findings"], config["edit"]["max_complexity"]) == (3, 8)
    assert "numpy.ndarray" not in config["types"]["forbidden"]
    assert config["dead_code"] == DEFAULTS["dead_code"]


def test_own_file_is_used_and_the_user_is_told(repo, monkeypatch, capsys):
    (repo / "slopguard.toml").write_text("[edit]\nmax_args = 9\n")
    (repo / "pyproject.toml").write_text("[tool.slopguard.edit]\nmax_statements = 9\n")
    config, file, note = load_settings(repo)
    assert (config["edit"]["max_args"], config["edit"]["max_statements"]) == (9, 25)
    assert (file, note) == ("slopguard.toml", NOTE)
    assert run_stop(stop_input(repo)).stderr == f"slopguard: {NOTE}"
    copy_fixture("clean.py", repo, "app/clean.py")
    assert f"slopguard: {NOTE}" in run_stop(stop_input(repo)).stderr
    monkeypatch.chdir(repo)
    assert main(["config", "show"]) == 0
    output = capsys.readouterr()
    assert json.loads(output.out)["edit"]["max_args"] == 9
    assert NOTE in output.err


@pytest.mark.parametrize("pyproject", ["[project]\nname = 'x'\n", "[tool.ruff]\n", "[broken"])
def test_nothing_to_tell_without_a_second_table(tmp_path, pyproject):
    (tmp_path / "slopguard.toml").write_text(OWN)
    (tmp_path / "pyproject.toml").write_text(pyproject)
    assert load_settings(tmp_path).note == ""


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("slopguard.toml", b"[edit]\nmax_arg = 1\n", "slopguard.toml: unknown key 'edit.max_arg'"),
        ("slopguard.toml", b"[tool.slopguard]\n", "slopguard.toml: unknown key 'tool'"),
        ("slopguard.toml", b"[edit\n", "slopguard.toml: invalid TOML"),
        ("slopguard.toml", b"# \xff\n", "slopguard.toml: cannot be read"),
        ("slopguard.toml", b"a = " + b"[" * 5000, "slopguard.toml: invalid TOML"),
        ("pyproject.toml", b"[tool]\nslopguard = 3\n", "'tool.slopguard' must be a table"),
    ],
)
def test_files_that_cannot_be_used(tmp_path, name, content, message):
    (tmp_path / name).write_bytes(content)
    with pytest.raises(ConfigError, match=message):
        load_settings(tmp_path)


def test_tool_that_is_not_a_table_is_not_ours(tmp_path):
    (tmp_path / "pyproject.toml").write_text("tool = 3\n")
    assert load_settings(tmp_path) == (DEFAULTS, None, "")
