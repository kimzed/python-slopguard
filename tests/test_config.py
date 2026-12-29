import json
import textwrap

import pytest

from slopguard.cli import main
from slopguard.config import DEFAULTS, ConfigError, load_config


def write_pyproject(tmp_path, body):
    (tmp_path / "pyproject.toml").write_text(textwrap.dedent(body))


def test_defaults_without_pyproject(tmp_path):
    assert load_config(tmp_path) == DEFAULTS


def test_defaults_without_slopguard_table(tmp_path):
    write_pyproject(tmp_path, '[project]\nname = "x"\n')
    assert load_config(tmp_path) == DEFAULTS


def test_user_values_override_defaults_per_key(tmp_path):
    write_pyproject(
        tmp_path,
        """
        [tool.slopguard]
        max_findings = 3

        [tool.slopguard.edit]
        max_complexity = 8
        existing_violations = "block"
        """,
    )
    config = load_config(tmp_path)
    assert config["max_findings"] == 3
    assert config["edit"]["max_complexity"] == 8
    assert config["edit"]["existing_violations"] == "block"
    assert config["edit"]["max_args"] == DEFAULTS["edit"]["max_args"]
    assert config["dead_code"] == DEFAULTS["dead_code"]


@pytest.mark.parametrize(("value", "expected"), [("0.1", 0.1), ("0", 0.0), ("1", 1.0)])
def test_unstable_import_tolerance(tmp_path, value, expected):
    write_pyproject(tmp_path, f"[tool.slopguard.coupling]\nunstable_import_tolerance = {value}\n")
    assert load_config(tmp_path)["coupling"]["unstable_import_tolerance"] == expected


def test_defaults_are_not_mutated(tmp_path):
    write_pyproject(tmp_path, '[tool.slopguard.edit]\nexclude = ["tests/**"]\n')
    load_config(tmp_path)
    assert DEFAULTS["edit"]["exclude"] == []


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            "[tool.slopguard]\nmax_findngs = 3\n",
            "[tool.slopguard] in pyproject.toml: unknown key 'max_findngs'",
        ),
        (
            "[tool.slopguard.edit]\nmax_complexty = 3\n",
            "[tool.slopguard] in pyproject.toml: unknown key 'edit.max_complexty'",
        ),
        (
            "[tool.slopguard.nope]\nx = 1\n",
            "[tool.slopguard] in pyproject.toml: unknown key 'nope'",
        ),
        ("[tool.slopguard]\nedit = 3\n", "'edit' must be a table"),
        ("[tool.slopguard.edit]\nmax_args = true\n", "'edit.max_args' must be int, got bool"),
        ('[tool.slopguard.edit]\nmax_args = "4"\n', "'edit.max_args' must be int, got str"),
        ("[tool.slopguard]\nexclude = [1]\n", "'exclude' must be a list of strings"),
        (
            '[tool.slopguard]\non_missing_tool = "ignore"\n',
            "'on_missing_tool' must be one of warn, skip, error",
        ),
        (
            '[tool.slopguard.edit]\nexisting_violations = "new"\n',
            "'edit.existing_violations' must be one of allow, block",
        ),
        *(
            (
                f"[tool.slopguard.coupling]\nunstable_import_tolerance = {value}\n",
                "'coupling.unstable_import_tolerance' must be a number from 0 to 1, got",
            )
            for value in ("1.5", "-0.1", "nan", "2", "-inf")
        ),
        *(
            (
                f"[tool.slopguard.coupling]\nunstable_import_tolerance = {value}\n",
                "'coupling.unstable_import_tolerance' must be a number, got",
            )
            for value in ("true", '"0.1"')
        ),
        (
            "[tool.slopguard.edit]\nmax_args = -1\n",
            "[tool.slopguard] in pyproject.toml: 'edit.max_args' must be 0 or more, got -1",
        ),
        (
            "[tool.slopguard.dead_code]\nenabled = false\nmin_confidence = 900\n",
            "'dead_code.min_confidence' must be a number from 0 to 100, got 900",
        ),
        (
            "[tool.slopguard.duplication]\nmin_tokens = 0\n",
            "'duplication.min_tokens' must be a number from 1 to 2147483647, got 0",
        ),
        (
            "[tool.slopguard]\nmax_findings = -2\n[tool.slopguard.edit]\nmax_args = -1\n",
            "'max_findings' must be 0 or more, got -2; 'edit.max_args' must be 0 or more, got -1",
        ),
        (
            '[tool.slopguard.types]\nexisting_violations = "new"\n',
            "'types.existing_violations' must be one of allow, block",
        ),
        (
            '[tool.slopguard.coupling]\nexisting_violations = "new"\n',
            "'coupling.existing_violations' must be one of allow, block",
        ),
    ],
)
def test_invalid_config_is_an_error(tmp_path, body, message):
    write_pyproject(tmp_path, body)
    with pytest.raises(ConfigError, match=message.replace("[", r"\[").replace("]", r"\]")):
        load_config(tmp_path)


NUMBERS = [
    f"{section}.{key}" if section else key
    for section, table in [("", DEFAULTS), *DEFAULTS.items()]
    if isinstance(table, dict)
    for key, value in table.items()
    if type(value) in (int, float)
]


@pytest.mark.parametrize("name", NUMBERS)
def test_range_of_every_number(tmp_path, name):
    """The highest and lowest that the tools take, and one more or less."""
    lowest, highest = {
        "dead_code.min_confidence": (0, 100),
        "duplication.min_tokens": (1, 2**31 - 1),
        "coupling.unstable_import_tolerance": (0, 1),
    }.get(name, (0, 2**63 - 1))
    section, _, key = name.rpartition(".")
    file = tmp_path / "slopguard.toml"
    header = f"[{section}]\n" if section else ""
    for value in (lowest, highest):
        file.write_text(f"{header}{key} = {value}\n")
        config = load_config(tmp_path)
        assert (config[section] if section else config)[key] == value
    for value in (lowest - 1, highest + 1):
        file.write_text(f"{header}{key} = {value}\n")
        with pytest.raises(ConfigError, match=f"^slopguard.toml: '{name}' must be .*got {value}$"):
            load_config(tmp_path)


def test_doctor_reports_a_number_out_of_range(tmp_path, monkeypatch, capsys):
    (tmp_path / "slopguard.toml").write_text("[edit]\nmax_args = -1\n")
    monkeypatch.chdir(tmp_path)
    main(["doctor"])
    assert "config error: slopguard.toml: 'edit.max_args' must be 0 or more" in (
        capsys.readouterr().out
    )


def test_name_tables_are_added_to_changed_and_reduced(tmp_path):
    write_pyproject(
        tmp_path,
        """
        [tool.slopguard.types.forbidden]
        "myproject.RawTable" = "Use CleanTable instead"
        "pandas.DataFrame" = "Use a patito model"
        "numpy.ndarray" = false

        [tool.slopguard.types.wrappers]
        "myproject.Box" = true
        """,
    )
    types = load_config(tmp_path)["types"]
    expected = {
        **DEFAULTS["types"]["forbidden"],
        "myproject.RawTable": "Use CleanTable instead",
        "pandas.DataFrame": "Use a patito model",
    }
    del expected["numpy.ndarray"]
    assert types["forbidden"] == expected
    assert types["wrappers"] == {**DEFAULTS["types"]["wrappers"], "myproject.Box": True}


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('DataFrame = "x"', "forbidden.DataFrame' must be a full import name in quotes"),
        ('pandas.DataFrame = "x"', "forbidden.pandas' must be a full import name in quotes"),
        ('"pandas.DataFrame" = true', "forbidden.pandas.DataFrame' must be a comment for Claude"),
        ('"pandas.Dataframe" = false', "is false, but it is not one of the defaults"),
        ('"DataFrame[]" = "x"', "must be a full import name in quotes"),
    ],
)
def test_invalid_name_table_is_an_error(tmp_path, line, message):
    write_pyproject(tmp_path, f"[tool.slopguard.types.forbidden]\n{line}\n")
    with pytest.raises(ConfigError, match=message):
        load_config(tmp_path)


@pytest.mark.parametrize("key", ["pyspark.RDD", "pyspark.RDD[]"])
def test_entry_with_and_without_brackets_is_the_same_entry(tmp_path, key):
    write_pyproject(tmp_path, f'[tool.slopguard.types.forbidden]\n"{key}" = "Use X"\n')
    forbidden = load_config(tmp_path)["types"]["forbidden"]
    assert {name: forbidden[name] for name in forbidden if "RDD" in name} == {key: "Use X"}
    write_pyproject(tmp_path, f'[tool.slopguard.types.forbidden]\n"{key}" = false\n')
    assert not [name for name in load_config(tmp_path)["types"]["forbidden"] if "RDD" in name]


def test_invalid_toml_is_an_error(tmp_path):
    write_pyproject(tmp_path, "[tool.slopguard\n")
    with pytest.raises(ConfigError, match="invalid TOML"):
        load_config(tmp_path)


def test_config_show_prints_effective_config(tmp_path, monkeypatch, capsys):
    write_pyproject(tmp_path, "[tool.slopguard.edit]\nmax_complexity = 9\n")
    monkeypatch.chdir(tmp_path)
    assert main(["config", "show"]) == 0
    assert json.loads(capsys.readouterr().out)["edit"]["max_complexity"] == 9


def test_config_show_reports_errors(tmp_path, monkeypatch, capsys):
    write_pyproject(tmp_path, "[tool.slopguard]\nbogus = 1\n")
    monkeypatch.chdir(tmp_path)
    assert main(["config", "show"]) == 1
    assert (
        "config error: [tool.slopguard] in pyproject.toml: unknown key" in capsys.readouterr().err
    )
