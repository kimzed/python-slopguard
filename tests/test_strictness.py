"""What counts as less strict, setting by setting."""

import copy

import pytest

from slopguard.config import DEFAULTS, NAME_TABLES
from slopguard.strictness import RULES, loosened


def changed(old, new):
    """The settings that became less strict between two sets of changes to the defaults."""
    configs = []
    for changes in (old, new):
        config = copy.deepcopy(DEFAULTS)
        for name, value in changes.items():
            section, _, key = name.rpartition(".")
            (config[section] if section else config)[key] = value
        configs.append(config)
    return [change.split("`")[1] for change in loosened(*configs)]


def test_every_setting_has_a_rule():
    """A new setting needs one, or a reason why it has none."""
    names = [
        f"{section}.{key}" if section else key
        for section, table in [("", DEFAULTS), *DEFAULTS.items()]
        if isinstance(table, dict)
        for key, value in table.items()
        if section or not isinstance(value, dict)
    ]
    without = {*NAME_TABLES, "instructions_to_claude_on_block", "dead_code.whitelist"}
    assert set(RULES) == set(names) - without


SCALARS = [
    # setting, stricter, less strict
    ("allow_suppression_comments", False, True),
    ("max_findings", 10, 9),
    ("on_missing_tool", "error", "warn"),
    ("on_missing_tool", "warn", "skip"),
    *(
        (f"{section}.enabled", True, False)
        for section in ("edit", "dead_code", "duplication", "coupling", "types")
    ),
    *((f"edit.{key}", 6, 60) for key in DEFAULTS["edit"] if key.startswith("max_")),
    *(
        (f"{section}.existing_violations", "block", "allow")
        for section in ("edit", "coupling", "types")
    ),
    ("dead_code.min_confidence", 60, 61),
    ("dead_code.report_unused_code", "always", "ci"),
    ("duplication.min_tokens", 70, 71),
    ("duplication.min_occurrences", 2, 3),
    *((f"coupling.{key}", 5, 6) for key in DEFAULTS["coupling"] if key.startswith("max_")),
    # 0 is off there.
    *((f"coupling.{key}", 5, 0) for key in DEFAULTS["coupling"] if key.startswith("max_")),
    ("coupling.forbid_import_cycles", True, False),
    ("coupling.forbid_unstable_imports", True, False),
    ("coupling.unstable_import_tolerance", 0.0, 0.1),
    ("types.require_annotations", True, False),
    ("types.forbid_empty_schemas", True, False),
    # Out of range: the tool refuses them, or they mean nothing.
    ("edit.max_complexity", 6, -1),
    ("dead_code.min_confidence", 60, -1),
    ("dead_code.min_confidence", 100, 101),
    ("duplication.min_tokens", 70, 0),
    ("edit.max_file_lines", 400, -1),
    ("coupling.max_dependencies", 5, -1),
    ("max_findings", 10, -1),
]


@pytest.mark.parametrize(("name", "strict", "loose"), SCALARS)
def test_scalars(name, strict, loose):
    assert changed({name: strict}, {name: loose}) == [name]
    assert changed({name: loose}, {name: strict}) == []
    assert changed({name: loose}, {name: loose}) == []


PATTERNS = [
    # old, new, less strict
    ([], ["a/*"], True),
    (["a/*"], [], False),
    (["a/*", "b/*"], ["b/*", "a/*"], False),
    (["a/*"], ["a/b/*"], False),
    (["a/b/*"], ["a/*"], True),
    (["a/*"], ["a/*", "a/?.py"], False),
    (["a/?.py"], ["a/*.py"], True),
    (["a/?"], ["a/[bc]*"], True),
    (["a*"], ["[ab]*"], True),
    (["test_*"], ["test_*,*"], True),
    (["a,b"], ["b", "a"], False),
    ([], [""], True),
]


@pytest.mark.parametrize(
    "name",
    [
        *("exclude", "edit.exclude", "types.exclude", "coupling.exclude", "duplication.exclude"),
        *("dead_code.ignore_names", "dead_code.ignore_decorators"),
    ],
)
@pytest.mark.parametrize(("old", "new", "is_looser"), PATTERNS)
def test_patterns(name, old, new, is_looser):
    assert changed({name: old}, {name: new}) == [name] * is_looser


def test_one_file_of_an_excluded_folder():
    assert changed({"edit.exclude": ["a/*"]}, {"edit.exclude": ["a/b.py"]}) == []
    # Vulture reads `a/*` as a path from the root, and `a/b.py` as `*a/b.py*`.
    assert changed({"exclude": ["a/*"]}, {"exclude": ["a/b.py"]}) == ["exclude"]


def test_general_exclude_moves_to_a_section_and_back():
    general, section = {"exclude": ["a/*"]}, {"edit.exclude": ["a/*"]}
    assert changed(general, section) == []
    assert changed(section, general) == ["exclude"]


@pytest.mark.parametrize("name", ["dead_code.paths", "duplication.paths", "coupling.paths"])
@pytest.mark.parametrize(
    ("old", "new", "is_looser"),
    [
        (["src"], ["src", "lib"], False),
        (["src", "lib"], ["lib"], True),
        (["src"], ["src/app"], True),
        (["src/app"], ["./src/"], False),
        (["src"], ["."], False),
        (["src"], ["src2"], True),
        (["src"], [], True),
    ],
)
def test_paths(name, old, new, is_looser):
    assert changed({name: old}, {name: new}) == [name] * is_looser


def test_a_section_that_was_off_checked_nothing():
    old = {"edit.enabled": False, "types.enabled": False}
    new = {"edit.max_args": 99, "types.forbidden": {}}
    assert changed(old, new) == []


@pytest.mark.parametrize(
    ("old", "new", "is_looser"),
    [
        ({"a.B": "x"}, {}, True),
        ({}, {"a.B": "x"}, False),
        ({"a.B": "x"}, {"a.B": "another text"}, False),
        ({"a.B": "x"}, {"a.B[]": "x"}, True),
        ({"a.B[]": "x"}, {"a.B": "x"}, False),
        ({"torch.Tensor": "x"}, {"torch.*Tensor": "x"}, False),
        ({"torch.*Tensor": "x"}, {"torch.Tensor": "x"}, True),
        # This matches nothing: `*` works in the last part only.
        ({"a.B": "x"}, {"*.B": "x"}, True),
    ],
)
def test_forbidden_types(old, new, is_looser):
    found = changed({"types.forbidden": old}, {"types.forbidden": new})
    assert bool(found) == is_looser


def test_wrappers():
    wrappers = DEFAULTS["types"]["wrappers"]
    more = {"types.wrappers": {**wrappers, "app.Box": True}}
    assert changed({}, more) == ['types.wrappers."app.Box"']
    assert changed(more, {}) == []

    def without(name):
        return {"types.wrappers": {key: True for key in wrappers if key != name}}

    # `Float[np.ndarray, ...]` is reported then, but a plain `pandera.typing.DataFrame` no more.
    assert changed({}, without("jaxtyping.Float*")) == []
    assert changed({}, without("typing.Annotated")) == []
    name = "pandera.typing.DataFrame"
    assert changed({}, without(name)) == [f'types.wrappers."{name}"']


def test_message_says_from_what_to_what():
    new = copy.deepcopy(DEFAULTS)
    new["edit"]["max_complexity"] = 60
    new["exclude"] = ["src/*"]
    del new["types"]["forbidden"]["numpy.ndarray"]
    new["types"]["forbidden"] = {
        name.replace("typing.Any", "typing.Any[]"): text
        for name, text in new["types"]["forbidden"].items()
    }
    assert loosened(DEFAULTS, new) == [
        '`exclude` went from [] to ["src/*"]',
        "`edit.max_complexity` went from 6 to 60",
        '`types.forbidden."numpy.ndarray"` went from blocked to allowed',
        '`types.forbidden."typing.Any"` went from blocked to blocked only without brackets',
    ]
