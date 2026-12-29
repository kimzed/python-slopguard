"""Stability, importers, and dependencies of classes and functions, with the real pyscn."""

import json
import subprocess
from importlib.util import find_spec

import pytest
from conftest import commit_all, git, stop_input
from test_pyscn_coupling import codes, package, run, write

from slopguard.checks.base import Context
from slopguard.checks.coupling_measures import PYSCN, Measures, Module, measure
from slopguard.checks.pyscn_coupling import report
from slopguard.config import load_config
from slopguard.hooks import run_stop

pytestmark = pytest.mark.skipif(find_spec("pyscn") is None, reason="no pyscn on this platform")
OFF = {
    "max_module_imports": 0,
    "forbid_import_cycles": False,
    "forbid_unstable_imports": False,
    "max_module_importers": 0,
    "max_dependencies": 0,
}
PARTS = "".join(f"class C{i}: ...\n\n\ndef f{i}(): ...\n\n\n" for i in range(1, 5))


def only(repo, **setting):
    """The findings of one limit, with the others turned off."""
    return run(repo, **{**OFF, **setting})


def uses(*names, kind="class Unit:\n    parts = "):
    return f"from app.parts import {', '.join(names)}\n\n\n{kind}[{', '.join(names)}]\n"


# `stable` has two importers and imports nothing; `shaky` imports two modules (instability 1).
STABILITY = {
    "stable.py": "X = 1\n",
    "user1.py": "import app.stable\n",
    "user2.py": "import app.stable\n",
    "shaky.py": "import app.m1\nimport app.m2\n",
}


def test_new_import_of_a_less_stable_module_is_reported(repo):
    package(repo, STABILITY)
    write(repo, {"src/app/stable.py": "import app.shaky\nimport app.m3\n"})
    [finding] = only(repo, forbid_unstable_imports=True)
    assert (finding.path, finding.code) == ("src/app/stable.py", "unstable-import")
    assert (
        "new import of app.shaky, which is less stable than this module: instability 0.67 > 0.50"
        in finding.message
    )
    assert only(repo) == []


def test_import_of_an_equally_stable_module_is_fine(repo):
    # Both import one module and are imported by one: instability 0.5.
    package(repo, {"top.py": "import app.a\n", "a.py": "X = 1\n", "b.py": "import app.m1\n"})
    write(repo, {"src/app/a.py": "import app.b\n"})
    assert only(repo, forbid_unstable_imports=True) == []


def test_tolerance_for_less_stable_imports(repo):
    package(repo, STABILITY)
    write(repo, {"src/app/stable.py": "import app.shaky\nimport app.m3\n"})  # 0.50 and 0.67
    assert only(repo, forbid_unstable_imports=True, unstable_import_tolerance=0.2) == []
    [finding] = only(repo, forbid_unstable_imports=True, unstable_import_tolerance=0.1)
    assert "instability 0.67 > 0.50 + 0.1 tolerated (the share" in finding.message
    assert only(repo, unstable_import_tolerance=0.1) == []  # the limit itself is off


def is_reported(tmp_path, importing, imported, tolerance):
    """For modules with 20 links, of which these numbers are imports: instability times 20."""
    others = {f"m{i}": Module(f"m{i}.py", f"m{i}", frozenset()) for i in range(20)}
    links = [*others]
    importers = frozenset(links[importing:])
    graph = {
        "a": Module("a.py", "a", frozenset(["b", *links[1:importing]]), importers),
        "b": Module("b.py", "b", frozenset(links[:imported]), frozenset(links[imported:])),
        **others,
    }
    config = load_config(tmp_path)
    config["coupling"] |= OFF | {"forbid_unstable_imports": True}
    config["coupling"]["unstable_import_tolerance"] = tolerance
    context = Context(tmp_path, config, ["a.py"])
    return bool(report(Measures(graph, {}), Measures({}, {}), context))


@pytest.mark.parametrize(
    ("importing", "imported", "tolerance"),
    [
        *((10, 12, 0.1), (10, 10, 0.0), (1, 20, 1.0)),
        # Exactly the tolerance, whatever floating point makes of it.
        *((share, share + 2, 0.1) for share in range(1, 19)),
        *((share, share + 3, 0.15) for share in range(1, 18)),
    ],
)
def test_up_to_the_tolerance_is_fine(tmp_path, importing, imported, tolerance):
    assert not is_reported(tmp_path, importing, imported, tolerance)


@pytest.mark.parametrize(
    ("importing", "imported", "tolerance"),
    [(10, 13, 0.1), (10, 11, 0.0), *((share, share + 3, 0.1) for share in range(1, 18))],
)
def test_over_the_tolerance_is_reported(tmp_path, importing, imported, tolerance):
    assert is_reported(tmp_path, importing, imported, tolerance)


def test_existing_unstable_import_is_not_reported(repo):
    package(repo, {**STABILITY, "stable.py": "import app.shaky\n"})
    # The imported module gets even less stable, but the import itself is not new.
    write(repo, {"src/app/stable.py": "import app.shaky  # x\n"})
    write(repo, {"src/app/shaky.py": "import app.m1\nimport app.m2\nimport app.m3\n"})
    assert only(repo, forbid_unstable_imports=True) == []


def test_too_many_importers_is_reported_where_the_import_is_added(repo):
    package(repo, {**STABILITY, "other.py": "X = 1\n"})
    write(repo, {"src/app/other.py": "import app.stable\n", "src/app/stable.py": "X = 2\n"})
    [finding] = only(repo, max_module_importers=2)
    assert (finding.path, finding.code) == ("src/app/other.py", "module-importers")
    assert "app.stable, which 3 of the project's modules now import (> 2)" in finding.message
    assert only(repo, max_module_importers=3) == []
    assert codes(run(repo)) == []  # off by default


def test_replacing_one_importer_by_another_is_not_worse(repo):
    package(repo, {**STABILITY, "other.py": "X = 1\n"})
    write(repo, {"src/app/other.py": "import app.stable\n", "src/app/user1.py": "X = 1\n"})
    assert only(repo, max_module_importers=1) == []


def test_users_of_a_class_are_not_its_dependencies(repo):
    users = "".join(f"class U{i}(Base): ...\n" for i in range(5))
    package(repo, {})
    write(repo, {"src/app/base.py": "class Base: ...\n"})
    write(repo, {"src/app/users.py": f"from app.base import Base\n\n{users}"})
    assert only(repo, max_dependencies=1) == []


@pytest.mark.parametrize("kind", ["class Unit:\n    parts = ", "def unit():\n    return "])
def test_dependencies_count_classes_and_functions_of_other_files(repo, kind):
    near = "\n\ndef near(): ...\n\n\nclass Near: ...\n"
    package(repo, {"parts.py": PARTS, "unit.py": uses("C1", "f1", kind=kind) + near})
    text = uses("C1", "f1", "f2", kind=kind).replace("[", "[near, Near, ") + near
    write(repo, {"src/app/unit.py": text})
    [finding] = only(repo, max_dependencies=2)
    assert (finding.path, finding.line, finding.code) == ("src/app/unit.py", 4, "dependencies")
    assert "uses 3 classes and functions from the project's other files (> 2)" in finding.message
    assert "Added by this change: app.parts.f2." in finding.message
    assert only(repo, max_dependencies=3) == []


@pytest.mark.parametrize(
    ("names", "flagged"), [(("C1", "C2", "C3", "C4"), True), (("C2", "C3", "C4"), False)]
)
def test_definition_already_over_the_limit_is_flagged_only_if_it_gets_worse(repo, names, flagged):
    package(repo, {"parts.py": PARTS, "unit.py": uses("C1", "C2", "C3")})
    write(repo, {"src/app/unit.py": uses(*names) + "\n\nX = 1\n"})
    assert bool(only(repo, max_dependencies=1)) == flagged


def test_unchanged_files_are_not_blamed(repo):
    names = ("C1", "C2")
    package(repo, {"parts.py": "C1 = 1\n\n\nclass C2: ...\n", "unit.py": uses(*names)})
    write(repo, {"src/app/parts.py": PARTS})  # C1 becomes a class: `Unit` now uses two
    assert only(repo, max_dependencies=1) == []
    write(repo, {"src/app/unit.py": uses(*names) + "\n\nX = 1\n"})
    assert codes(only(repo, max_dependencies=1)) == [("src/app/unit.py", "dependencies")]


def test_turning_a_module_into_a_package_keeps_the_baseline_of_its_classes(repo):
    package(repo, {"parts.py": PARTS, "unit.py": uses("C1", "C2", "C3")})
    (repo / "src/app/unit").mkdir()
    git(repo, "mv", "src/app/unit.py", "src/app/unit/__init__.py")
    assert only(repo, max_dependencies=1) == []


def test_excluded_modules_do_not_count_for_the_new_limits(repo):
    package(repo, {"parts.py": PARTS, **STABILITY})
    write(repo, {"src/app/unit.py": uses("C1", "C2", "f1")})
    write(repo, {"src/app/user3.py": "import app.stable\n"})
    limits = {"max_dependencies": 1, "max_module_importers": 2}
    found = [code for _, code in codes(only(repo, **limits))]
    assert found == ["module-importers", "dependencies"]
    assert only(repo, **limits, exclude=["src/app/parts.py", "src/app/user1.py"]) == []


def test_dependencies_block_stop_after_a_commit(repo):
    (repo / "pyproject.toml").write_text(
        "[tool.slopguard.dead_code]\nenabled = false\n"
        "[tool.slopguard.coupling]\nmax_dependencies = 2\n"
    )
    package(repo, {"parts.py": PARTS, "unit.py": uses("C1", "C2")})
    write(repo, {"src/app/unit.py": uses("C1", "C2") + "\n\nX = 1\n"})
    assert run_stop(stop_input(repo)).exit_code == 0
    write(repo, {"src/app/unit.py": uses("C1", "C2", "C3")})
    outcome = run_stop(stop_input(repo))
    assert outcome.exit_code == 2
    assert "src/app/unit.py:4: dependencies `Unit` uses 3" in outcome.stderr


def test_measure_gives_every_number_and_agrees_with_pyscn(repo):
    package(repo, {**STABILITY, "parts.py": PARTS, "unit.py": uses("C1", "f1")})
    write(repo, {"src/app/user1.py": "import app.stable\nimport app.shaky\n"})
    commit_all(repo)
    modules, definitions = measure(Context(repo, load_config(repo), changed=None))
    command = [*PYSCN, "analyze", "--select", "deps", "--json", "--output", "-", "src"]
    output = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=True).stdout
    expected = json.loads(output)["system"]["dependency_analysis"]["module_metrics"]
    assert {module.name for module in modules.values()} == set(expected)
    for module in modules.values():
        pyscn = expected[module.name]
        assert len(module.imports) == pyscn["efferent_coupling"]
        assert len(module.importers) == pyscn["afferent_coupling"]
        assert module.instability == pytest.approx(pyscn["instability"])
    counts = {name: len(definition.outside) for (_, name), definition in definitions.items()}
    assert (counts["Unit"], counts["C1"], len(counts)) == (2, 0, 9)
