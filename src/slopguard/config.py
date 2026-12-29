"""Load slopguard.toml, or `[tool.slopguard]` from pyproject.toml; merge with defaults, validate."""

import builtins
import copy
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from slopguard.default_types import DESCRIBING_TYPES, FORBIDDEN_TYPES

# A file of its own, so that a project can forbid Claude to edit it and leave pyproject.toml open.
SETTINGS_FILE = "slopguard.toml"
PYPROJECT = "pyproject.toml"
TABLE = f"[tool.slopguard] in {PYPROJECT}"

DEFAULTS: dict[str, Any] = {
    "exclude": [],
    "allow_suppression_comments": False,
    "max_findings": 10,
    "on_missing_tool": "warn",
    "instructions_to_claude_on_block": "Fix by refactoring. Do not add suppression comments.",
    "edit": {
        "enabled": True,
        "max_complexity": 6,
        "max_args": 4,
        "max_positional_args": 4,
        "max_statements": 25,
        "max_nested_blocks": 3,
        "max_file_lines": 400,
        "max_annotation_depth": 3,
        "max_annotation_elements": 7,
        "max_return_tuple": 3,
        "existing_violations": "allow",
        "exclude": [],
    },
    "dead_code": {
        "enabled": True,
        "paths": ["src"],
        "min_confidence": 60,
        "report_unused_code": "ci",
        "ignore_decorators": [],
        "ignore_names": [],
        "whitelist": "vulture_whitelist.py",
    },
    "duplication": {
        "enabled": True,
        "paths": ["src", "tests"],
        "min_tokens": 70,
        "min_occurrences": 3,
        "exclude": [],
    },
    "coupling": {
        "enabled": True,
        "paths": ["src"],
        "max_module_imports": 5,
        "forbid_import_cycles": True,
        "forbid_unstable_imports": True,
        "unstable_import_tolerance": 0.0,
        "max_module_importers": 0,
        "max_dependencies": 5,
        "existing_violations": "allow",
        "exclude": [],
    },
    "types": {
        "enabled": True,
        "require_annotations": True,
        "forbid_empty_schemas": True,
        "existing_violations": "allow",
        # Tests make raw and broken data on purpose, and pytest gives fixtures without types.
        "exclude": [
            *("tests/*", "*/tests/*", "test_*.py", "*/test_*.py", "*_test.py"),
            *("conftest.py", "*/conftest.py"),
        ],
        "forbidden": FORBIDDEN_TYPES,
        "wrappers": dict.fromkeys(DESCRIBING_TYPES, True),
    },
}

# Tables of full import names, which a project can add to, change, and reduce with `false`.
NAME_TABLES = {
    "types.forbidden": "a comment for Claude (a string), or false to allow the type",
    "types.wrappers": "true or false",
}

CHOICES: dict[str, tuple[str, ...]] = {
    "on_missing_tool": ("warn", "skip", "error"),
    "edit.existing_violations": ("allow", "block"),
    "dead_code.report_unused_code": ("ci", "always"),
    "coupling.existing_violations": ("allow", "block"),
    "types.existing_violations": ("allow", "block"),
}

# The lowest and highest value of each number. Outside them its tool fails, or it means nothing.
MAX_INT = 2**63 - 1  # of TOML, and of ruff
ANY_COUNT = (0, MAX_INT)
RANGES: dict[str, tuple[int, int]] = {
    "dead_code.min_confidence": (0, 100),
    "duplication.min_tokens": (1, 2**31 - 1),  # PMD
    "coupling.unstable_import_tolerance": (0, 1),
}

# Vulture is this sure of what is wrong right away, such as an unused import or unreachable code.
# It gives 60 to a function, class or variable that nothing uses, or nothing uses yet.
WRONG_RIGHT_AWAY = 90


class ConfigError(Exception):
    """Invalid slopguard configuration."""


class Settings(NamedTuple):
    config: dict  # the effective one: merged with the defaults
    file: str | None  # where the project has its settings, if it has any
    note: str = ""  # for the user


def load_config(project_dir: Path) -> dict[str, Any]:
    """Return the effective config for the project rooted at `project_dir`."""
    return load_settings(project_dir).config


def load_settings(
    project_dir: Path, *, any_number: bool = False, at_stop: bool = False
) -> Settings:
    """`any_number` leaves out the check that the numbers are in their range.

    `at_stop` gives the config as it applies at the end of a turn.
    """

    def read(name: str) -> str | None:
        file = project_dir / name
        try:
            return file.read_text(encoding="utf-8") if file.is_file() else None
        except (OSError, UnicodeDecodeError) as exc:
            raise ConfigError(f"{name}: cannot be read: {exc}") from exc

    settings = parse_settings(read)
    problems = [] if any_number else out_of_range(settings.config)
    if problems:
        source = TABLE if settings.file == PYPROJECT else SETTINGS_FILE
        raise ConfigError(f"{source}: {'; '.join(problems)}")
    return settings._replace(config=_at_stop(settings.config)) if at_stop else settings


def _at_stop(config: dict) -> dict:
    """Code that nothing uses yet can wait for the merge."""
    dead_code = config["dead_code"]
    if dead_code["report_unused_code"] == "always":
        return config
    confidence = max(dead_code["min_confidence"], WRONG_RIGHT_AWAY)
    return config | {"dead_code": dead_code | {"min_confidence": confidence}}


def out_of_range(config: dict) -> list[str]:
    """What is wrong with the numbers in an effective config."""
    problems = [range_problem(name, value) for name, value in config.items()]
    for section, table in config.items():
        if isinstance(table, dict):
            problems += [range_problem(f"{section}.{key}", value) for key, value in table.items()]
    return [problem for problem in problems if problem]


def range_problem(name: str, value: float | str | list[str]) -> str:
    """Empty if the value is fine, or not a number."""
    lowest, highest = RANGES.get(name, ANY_COUNT)
    if type(value) not in (int, float) or lowest <= value <= highest:
        return ""
    is_plain = highest == MAX_INT and value < lowest
    allowed = f"{lowest} or more" if is_plain else f"a number from {lowest} to {highest}"
    return f"{name!r} must be {allowed}, got {value!r}"


def parse_settings(read: Callable[[str], str | None]) -> Settings:
    """The settings in the files that `read` gives by name, or None for a missing file.

    Numbers can be out of their range: `load_settings` refuses those.
    """
    text = read(SETTINGS_FILE)
    if text is not None:
        config = _effective(SETTINGS_FILE, _parse(SETTINGS_FILE, text))
        note = f"{SETTINGS_FILE} is used, {TABLE} is ignored" if _has_table(read) else ""
        return Settings(config, SETTINGS_FILE, note)
    table = _pyproject_table(read)
    if table is None:
        return Settings(copy.deepcopy(DEFAULTS), None)
    return Settings(_effective(TABLE, table), PYPROJECT)


def _effective(source: str, user: dict) -> dict:
    try:
        return _merge(DEFAULTS, user, prefix="")
    except ConfigError as exc:
        raise ConfigError(f"{source}: {exc}") from exc


def _has_table(read: Callable[[str], str | None]) -> bool:
    try:
        return _pyproject_table(read) is not None
    except ConfigError:
        return False  # not the file that is used, so its errors do not matter


def _pyproject_table(read: Callable[[str], str | None]) -> dict | None:
    tool = _parse(PYPROJECT, read(PYPROJECT) or "").get("tool")
    table = tool.get("slopguard") if isinstance(tool, dict) else None
    if table is not None and not isinstance(table, dict):
        raise ConfigError(f"{PYPROJECT}: 'tool.slopguard' must be a table")
    return table


def _parse(name: str, text: str) -> dict:
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise ConfigError(f"{name}: invalid TOML: {exc}") from exc


def _merge(defaults: dict[str, Any], user: dict[str, Any], prefix: str) -> dict[str, Any]:
    merged = copy.deepcopy(defaults)
    for key, value in user.items():
        name = f"{prefix}{key}"
        if key not in defaults:
            raise ConfigError(f"unknown key {name!r}")
        default = defaults[key]
        if isinstance(default, dict):
            if not isinstance(value, dict):
                raise ConfigError(f"{name!r} must be a table")
            merge = _merge_names if name in NAME_TABLES else _merge
            merged[key] = merge(default, value, prefix=f"{name}.")
            continue
        merged[key] = _check_value(name, value, default)
    return merged


def _merge_names(
    defaults: dict[str, str | bool], user: dict[str, str | bool], prefix: str
) -> dict[str, str | bool]:
    merged = dict(defaults)
    expected = type(next(iter(defaults.values())))
    for key, value in user.items():
        # `X[]` (only without brackets) and `X` are the same entry: one replaces the other.
        plain = key.removesuffix("[]")
        replaced = merged.keys() & {plain, f"{plain}[]"}
        if "." not in plain and not hasattr(builtins, plain):
            problem = 'must be a full import name in quotes, like "pandas.DataFrame"'
        elif value is False:
            problem = "" if replaced else "is false, but it is not one of the defaults"
        else:
            is_valid = type(value) is expected
            problem = "" if is_valid else f"must be {NAME_TABLES[prefix.removesuffix('.')]}"
        if problem:
            raise ConfigError(f"{f'{prefix}{key}'!r} {problem}")
        merged = {name: kept for name, kept in merged.items() if name not in replaced}
        merged |= {key: value} if value is not False else {}
    return merged


def _check_value(name: str, value: Any, default: Any) -> Any:
    if type(default) is float and type(value) is int:
        return value if range_problem(name, value) else float(value)
    # `type(...) is` so that `true` is not accepted where an integer is expected.
    if type(value) is not type(default):
        expected = "a number" if type(default) is float else type(default).__name__
        raise ConfigError(f"{name!r} must be {expected}, got {type(value).__name__}")
    if isinstance(value, list) and not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{name!r} must be a list of strings")
    choices = CHOICES.get(name)
    if choices and value not in choices:
        raise ConfigError(f"{name!r} must be one of {', '.join(choices)}; got {value!r}")
    return value
