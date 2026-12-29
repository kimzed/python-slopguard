import shutil
from importlib.util import find_spec
from pathlib import Path

import pytest
from conftest import commit_all, git, stop_input

from slopguard.checks import coupling_measures
from slopguard.checks.base import Context, MissingToolError, ToolError
from slopguard.checks.coupling_measures import Measures, Module, _without_excluded
from slopguard.checks.pyscn_coupling import Coupling, report
from slopguard.config import load_config
from slopguard.hooks import run_stop
from slopguard.vcs import changed_files

needs_pyscn = pytest.mark.skipif(find_spec("pyscn") is None, reason="no pyscn on this platform")
LEAVES = ["m1", "m2", "m3", "m4", "m5", "m6", "m7"]


def write(repo, files):
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)


def package(repo, files, root="src/app"):
    """Commit a package of seven leaf modules plus `files`."""
    leaves = {f"{name}.py": "X = 1\n" for name in LEAVES}
    modules = {"__init__.py": "", **leaves, **files}
    write(repo, {f"{root}/{name}": text for name, text in modules.items()})
    commit_all(repo)


def imports(count):
    return "".join(f"from app import {name}\n" for name in LEAVES[:count])


def run(repo, **coupling):
    config = load_config(repo)
    config["coupling"].update(coupling)
    return Coupling().run(Context(repo, config, changed_files(repo)))


def codes(findings):
    return [(finding.path, finding.code) for finding in findings]


def graph(**modules):
    imports = {key: frozenset(imported.split()) for key, imported in modules.items()}
    unlinked = {key: Module(f"{key}.py", key, imports[key]) for key in modules}
    return Measures(_without_excluded(unlinked, []), {})


def cycles(after, before, changed):
    config = load_config(Path("/nonexistent"))
    config["coupling"]["forbid_unstable_imports"] = False
    findings = report(after, before, Context(Path(), config, changed))
    return [finding.message.split(". ")[0] for finding in findings]


def test_only_cycles_that_need_a_new_import_are_reported():
    before = graph(a="b", b="c", c="a", d="")
    assert cycles(before, before, ["a.py"]) == []
    # Shrinking a cycle is an improvement, not a new cycle.
    longer = graph(a="b", b="c a", c="a", d="")
    assert cycles(graph(a="b", b="a", c="a", d=""), longer, ["b.py"]) == []
    grown = graph(a="b", b="c", c="a d", d="a")
    assert cycles(grown, before, ["c.py", "d.py"]) == ["new import cycle: c -> d -> a -> b -> c"]


def test_a_cycle_whose_imports_are_all_new_is_reported_once():
    assert cycles(graph(a="b", b="a"), graph(), ["a.py", "b.py"]) == [
        "new import cycle: a -> b -> a"
    ]


def test_cycle_without_a_changed_file_is_not_reported():
    assert cycles(graph(a="b", b="a", c=""), graph(c=""), ["c.py"]) == []


def test_missing_pyscn_follows_on_missing_tool(repo, monkeypatch):
    write(repo, {"src/app/a.py": "print()\n"})
    monkeypatch.setattr(coupling_measures, "find_spec", lambda name: None)
    with pytest.raises(MissingToolError, match="no build for this platform"):
        run(repo)
    only_coupling = "[tool.slopguard.duplication]\nenabled = false\n"
    (repo / "pyproject.toml").write_text(only_coupling)
    outcome = run_stop(stop_input(repo))
    assert (outcome.exit_code, "coupling skipped: pyscn is not" in outcome.stderr) == (0, True)
    for policy, exit_code in (("error", 2), ("skip", 0)):
        settings = f'[tool.slopguard]\non_missing_tool = "{policy}"\n{only_coupling}'
        (repo / "pyproject.toml").write_text(settings)
        assert run_stop(stop_input(repo)).exit_code == exit_code


def test_tool_error_is_not_a_finding(repo, monkeypatch):
    write(repo, {"src/app/a.py": "X = 1\n"})
    monkeypatch.setattr(
        coupling_measures, "PYSCN", ["sh", "-c", "echo boom >&2; echo usage >&2; exit 1"]
    )
    with pytest.raises(ToolError, match="^pyscn exited 1: boom$"):
        run(repo)


def test_changes_outside_paths_do_not_run_pyscn(repo, monkeypatch):
    package(repo, {})
    write(repo, {"scripts/tool.py": "X = 1\n"})
    monkeypatch.setattr(
        coupling_measures, "find_spec", lambda name: pytest.fail("pyscn was needed")
    )
    assert run(repo) == []
    assert run(repo, paths=["missing"]) == []
    assert run(repo, paths=["../elsewhere"]) == []


@needs_pyscn
def test_module_over_the_limit_is_flagged(repo):
    package(repo, {"hub.py": imports(5)})
    write(repo, {"src/app/hub.py": imports(6)})
    [finding] = run(repo)
    assert (finding.path, finding.line, finding.code) == ("src/app/hub.py", 1, "module-imports")
    assert (
        "imports 6 of the project's own modules (> 5): app.m1, app.m2, app.m3, app.m4, app.m5,"
        " app.m6. Added by this change: app.m6."
    ) in finding.message


@needs_pyscn
def test_module_at_the_limit_is_not_flagged(repo):
    package(repo, {"hub.py": imports(4)})
    write(repo, {"src/app/hub.py": imports(5) + "import json\nimport requests\n"})
    assert run(repo) == []
    assert run(repo, max_module_imports=4) != []
    assert run(repo, max_module_imports=0) == []  # no limit


@needs_pyscn
@pytest.mark.parametrize(("count", "flagged"), [(7, True), (6, False), (0, False)])
def test_module_already_over_the_limit_is_flagged_only_if_it_gets_worse(repo, count, flagged):
    package(repo, {"hub.py": imports(6)})
    write(repo, {"src/app/hub.py": imports(count) + "Y = 2\n"})
    assert bool(run(repo)) == flagged


@needs_pyscn
def test_existing_violations_block_does_not_apply(repo):
    package(repo, {"hub.py": imports(7), "a.py": "import app.b\n", "b.py": "import app.a\n"})
    (repo / "pyproject.toml").write_text('[tool.slopguard.edit]\nexisting_violations = "block"\n')
    write(repo, {"src/app/hub.py": imports(7) + "Y = 2\n", "src/app/a.py": "import app.b  # x\n"})
    assert run(repo) == []


@needs_pyscn
def test_committed_repo_then_new_cycle_blocks_stop(repo):
    package(repo, {"a.py": "from app import b\n\nprint(b)\n", "b.py": "X = 1\n"})
    (repo / "vulture_whitelist.py").write_text("X\n")
    assert run_stop(stop_input(repo)).exit_code == 0
    write(repo, {"src/app/b.py": "from app import a\n\nprint(a)\n"})
    outcome = run_stop(stop_input(repo))
    assert outcome.exit_code == 2
    assert (
        "src/app/b.py:1: import-cycle new import cycle: app.b -> app.a -> app.b." in outcome.stderr
    )
    assert "Do not hide the import (inside a function, with importlib)" in outcome.stderr
    (repo / "pyproject.toml").write_text("[tool.slopguard.coupling]\nenabled = false\n")
    assert run_stop(stop_input(repo)).exit_code == 0


@needs_pyscn
def test_import_inside_a_function_does_not_hide_a_cycle(repo):
    package(repo, {"a.py": "from app import b\n", "b.py": "X = 1\n"})
    write(repo, {"src/app/b.py": "def load():\n    from app import a\n    return a\n"})
    assert codes(run(repo)) == [("src/app/b.py", "import-cycle")]
    assert run(repo, forbid_import_cycles=False) == []


@needs_pyscn
def test_type_checking_import_is_not_a_cycle(repo):
    package(repo, {"a.py": "from app import b\n", "b.py": "X = 1\n"})
    guarded = "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from app import a\n"
    write(repo, {"src/app/b.py": guarded})
    assert run(repo) == []


@needs_pyscn
def test_turning_a_module_into_a_package_keeps_its_baseline(repo):
    package(repo, {"a.py": "import app.b\n", "b.py": "import app.a\n" + imports(6)})
    (repo / "src/app/b").mkdir()
    git(repo, "mv", "src/app/b.py", "src/app/b/__init__.py")
    assert run(repo) == []


@needs_pyscn
def test_deleted_and_staged_files_belong_to_the_baseline(repo):
    package(repo, {"old.py": "X = 1\n", "hub.py": imports(5) + "from app import old\n"})
    (repo / "src/app/old.py").unlink()
    write(
        repo, {"src/app/new.py": "X = 1\n", "src/app/hub.py": imports(5) + "from app import new\n"}
    )
    git(repo, "add", "src/app/new.py")
    assert run(repo) == []


@needs_pyscn
def test_ignored_module_does_not_look_like_a_new_import(repo):
    (repo / ".gitignore").write_text("_version.py\n")
    package(repo, {"_version.py": "V = 1\n", "hub.py": imports(5) + "from app import _version\n"})
    write(repo, {"src/app/hub.py": imports(5) + "from app import _version\n\nY = 2\n"})
    assert run(repo) == []


@needs_pyscn
def test_everything_is_new_before_the_first_commit(tmp_path):
    git(tmp_path, "init", "-q")
    write(tmp_path, {"src/app/a.py": "import app.b\n", "src/app/b.py": "import app.a\n"})
    assert codes(run(tmp_path)) == [("src/app/a.py", "import-cycle")]


def test_skipped_with_a_warning_outside_git(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    write(tmp_path, {"src/a.py": "import b\n\nprint(b)\n", "src/b.py": "import a\n\nprint(a)\n"})
    outcome = run_stop(stop_input(tmp_path))
    assert (outcome.exit_code, "and coupling were skipped" in outcome.stderr) == (0, True)


@needs_pyscn
def test_excluded_modules_are_neither_reported_nor_counted(repo):
    package(repo, {"a.py": "X = 1\n"})
    write(repo, {"src/app/hub.py": imports(6), "src/app/a.py": "import app.b\n"})
    write(repo, {"src/app/b.py": "import app.a\n"})
    assert len(run(repo)) == 2
    assert run(repo, exclude=["src/app/hub.py", "src/app/b.py"]) == []
    assert codes(run(repo, exclude=["src/app/m1.py"])) == [("src/app/a.py", "import-cycle")]


@needs_pyscn
def test_project_pyscn_settings_and_default_excludes_do_not_apply(repo):
    package(repo, {}, root="src/app/testing")
    (repo / ".pyscn.toml").write_text('[analysis]\nexclude_patterns = ["**/*.py"]\n')
    (repo / "pyproject.toml").write_text('[tool.pyscn.analysis]\nexclude_patterns = ["**/*.py"]\n')
    hub = imports(6).replace("from app ", "from app.testing ")
    write(repo, {"src/app/testing/test_hub.py": hub})
    assert codes(run(repo)) == [("src/app/testing/test_hub.py", "module-imports")]


@needs_pyscn
@pytest.mark.parametrize(
    ("root", "paths"),
    [
        ("app", ["app"]),
        ("app", ["."]),
        ("backend/src/app", ["backend/src"]),
        ("backend/app", ["backend"]),
    ],
)
@pytest.mark.parametrize("packaging", ["regular", "namespace", "single pyproject.toml"])
def test_other_project_layouts(repo, root, paths, packaging):
    write(repo, {"pyproject.toml": "", "backend/pyproject.toml": ""})
    package(repo, {"api/v1/users.py": "X = 1\n"}, root=root)
    if packaging == "namespace":
        (repo / root / "__init__.py").unlink()
        commit_all(repo)
    if packaging == "single pyproject.toml":
        (repo / "backend/pyproject.toml").unlink()
    write(repo, {f"{root}/api/v1/users.py": imports(6)})
    assert codes(run(repo, paths=paths)) == [(f"{root}/api/v1/users.py", "module-imports")]


@needs_pyscn
def test_a_path_can_be_a_file(repo):
    package(repo, {}, root="app")
    write(repo, {"main.py": imports(6)})
    assert codes(run(repo, paths=["main.py", "app"])) == [("main.py", "module-imports")]


@needs_pyscn
def test_project_is_left_untouched_and_its_code_is_not_run(repo):
    package(repo, {}, root="app")
    write(repo, {"platform.py": "raise SystemExit('project code ran')\n", "app/hub.py": imports(6)})
    before = sorted(path for path in repo.rglob("*") if ".git" not in path.parts)
    assert len(run(repo, paths=["."])) == 1
    assert sorted(path for path in repo.rglob("*") if ".git" not in path.parts) == before


@needs_pyscn
def test_unparsable_files_are_not_findings(repo):
    write(repo, {"src/app/a.py": "def (\n"})
    assert run(repo) == []


@needs_pyscn
def test_removed_package_is_not_an_error(repo):
    package(repo, {})
    shutil.rmtree(repo / "src/app")
    write(repo, {"src/other.py": "X = 1\n"})
    assert run(repo) == []
