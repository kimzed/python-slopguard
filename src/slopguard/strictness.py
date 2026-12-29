"""Which settings became less strict, for every setting there is."""

import json
from collections.abc import Callable, Iterable, Iterator
from fnmatch import fnmatchcase
from math import inf
from pathlib import PurePosixPath
from posixpath import normpath

from slopguard.checks.type_names import covers
from slopguard.config import CHOICES, range_problem
from slopguard.default_types import DESCRIBING_TYPES

Rule = Callable[..., bool]  # of the old and the new value: whether the new one is less strict

# Their brackets hold a schema, not a blocked type. So without them nothing is reported any more:
# not an empty schema, nor `DataFrame` without brackets. It is the other way round for `Float`.
SCHEMA_WRAPPERS = [name for name in DESCRIBING_TYPES if name.startswith(("pandera.", "patito."))]


def _higher(old: float, new: float) -> bool:
    return new > old


def _higher_or_zero(old: int, new: int) -> bool:
    return (new or inf) > (old or inf)


def _lower(old: int, new: int) -> bool:
    return new < old


def _turned_off(old: bool, new: bool) -> bool:
    return old and not new


def _turned_on(old: bool, new: bool) -> bool:
    return new and not old


def _choice(*from_loose_to_strict: str) -> Rule:
    order = from_loose_to_strict.index
    return lambda old, new: order(new) < order(old)


def _more_patterns(old: list[str], new: list[str]) -> bool:
    """Whether anything is left out that was not before; `src/a/*` is part of `src/*`."""
    known = {*old, *_split(old)}
    return any(not _is_part(pattern, known) for pattern in _split(new) if pattern not in old)


def _more_excluded(old: list[str], new: list[str]) -> bool:
    """For the general list. Vulture reads a pattern without wildcards as `*pattern*`."""
    plain = [part for part in _split(new) if part not in _split(old) and not set(part) & set("*?[")]
    return _more_patterns(old, [*new, *(f"*{part}*" for part in plain)])


def _split(patterns: list[str]) -> list[str]:
    """Vulture gets its patterns as one text with commas."""
    return [part for pattern in patterns for part in pattern.split(",")]


def _is_part(pattern: str, known: set[str]) -> bool:
    # Only `*` can be compared by matching the one pattern with the other.
    simple = [other for other in known if not set(other) & set("?[")]
    return pattern in known or (
        "[" not in pattern and any(fnmatchcase(pattern, other) for other in simple)
    )


def _fewer_paths(old: list[str], new: list[str]) -> bool:
    """Whether a folder is not checked any more; `src` is part of `.`."""
    folders = [PurePosixPath(normpath(path)) for path in new]
    kept = [any(PurePosixPath(normpath(path)).is_relative_to(f) for f in folders) for path in old]
    return not all(kept)


# `instructions_to_claude_on_block` is the only one left out: a text is not more or less strict.
# The tables of type names are compared by entry, below.
RULES: dict[str, Rule] = {
    "exclude": _more_excluded,
    "allow_suppression_comments": _turned_on,
    "max_findings": _lower,  # Claude sees less of what is wrong
    "on_missing_tool": _choice("skip", "warn", "error"),
    "edit.enabled": _turned_off,
    "edit.max_complexity": _higher,
    "edit.max_args": _higher,
    "edit.max_positional_args": _higher,
    "edit.max_statements": _higher,
    "edit.max_nested_blocks": _higher,
    "edit.max_file_lines": _higher,
    "edit.max_annotation_depth": _higher,
    "edit.max_annotation_elements": _higher,
    "edit.max_return_tuple": _higher,
    "edit.existing_violations": _choice(*CHOICES["edit.existing_violations"]),
    "edit.exclude": _more_patterns,
    "dead_code.enabled": _turned_off,
    "dead_code.paths": _fewer_paths,
    "dead_code.min_confidence": _higher,
    "dead_code.report_unused_code": _choice(*CHOICES["dead_code.report_unused_code"]),
    "dead_code.ignore_decorators": _more_patterns,
    "dead_code.ignore_names": _more_patterns,
    "duplication.enabled": _turned_off,
    "duplication.paths": _fewer_paths,
    "duplication.min_tokens": _higher,
    "duplication.min_occurrences": _higher,
    "duplication.exclude": _more_patterns,
    "coupling.enabled": _turned_off,
    "coupling.paths": _fewer_paths,
    "coupling.max_module_imports": _higher_or_zero,
    "coupling.forbid_import_cycles": _turned_off,
    "coupling.forbid_unstable_imports": _turned_off,
    "coupling.unstable_import_tolerance": _higher,
    "coupling.max_module_importers": _higher_or_zero,
    "coupling.max_dependencies": _higher_or_zero,
    "coupling.existing_violations": _choice(*CHOICES["coupling.existing_violations"]),
    "coupling.exclude": _more_patterns,
    "types.enabled": _turned_off,
    "types.require_annotations": _turned_off,
    "types.forbid_empty_schemas": _turned_off,
    "types.existing_violations": _choice(*CHOICES["types.existing_violations"]),
    "types.exclude": _more_patterns,
}


def loosened(old: dict, new: dict) -> list[str]:
    """What became less strict between two effective configs: "`max_args` went from 4 to 9"."""
    changes = []
    for name, rule in RULES.items():
        section, _, key = name.rpartition(".")
        before, after = (config[section] if section else config for config in (old, new))
        if section and not before["enabled"]:
            continue  # nothing was checked
        if range_problem(name, before[key]):
            continue  # it did not work, so any other value is no worse
        # What the general list left out may move to the list of a section.
        extra = old["exclude"] if section and key == "exclude" else []
        is_looser = rule(extra + before[key] if extra else before[key], after[key])
        if is_looser or range_problem(name, after[key]):
            changes.append(_change(name, json.dumps(before[key]), json.dumps(after[key])))
    return changes + (
        list(_type_names(old["types"], new["types"])) if old["types"]["enabled"] else []
    )


def _type_names(old: dict, new: dict) -> Iterator[str]:
    unblocked = [
        name
        for name in old["forbidden"]
        if not any(_is_blocked(name, listed) for listed in new["forbidden"])
    ]
    for name in unblocked:
        is_partly = f"{name}[]" in new["forbidden"]
        now = "blocked only without brackets" if is_partly else "allowed"
        yield _change(f'types.forbidden."{name}"', "blocked", now)
    for name in _not_covered(new["wrappers"], old["wrappers"]):
        yield _change(f'types.wrappers."{name}"', "not listed", "true")
    for name in _not_covered(
        [name for name in SCHEMA_WRAPPERS if name in old["wrappers"]], new["wrappers"]
    ):
        yield _change(f'types.wrappers."{name}"', "true", "not listed")


def _not_covered(names: Iterable[str], listed: Iterable[str]) -> list[str]:
    return [name for name in names if not any(covers(one, name.split(".")) for one in listed)]


def _is_blocked(name: str, listed: str) -> bool:
    """Whether an entry of the list still blocks all that `name` did."""
    is_partly = listed.endswith("[]") and not name.endswith("[]")
    return not is_partly and covers(listed.removesuffix("[]"), name.removesuffix("[]").split("."))


def _change(name: str, before: str, after: str) -> str:
    return f"`{name}` went from {before} to {after}"
