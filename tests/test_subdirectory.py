"""A project in a subdirectory of its git repo behaves like one at the top of the repo."""

from importlib.util import find_spec

import pytest
from conftest import commit_all, copy_fixture, git, stop_input
from test_pmd_cpd import needs_pmd

from slopguard import review
from slopguard.checks.base import Context
from slopguard.checks.hidden_types import HiddenTypes
from slopguard.checks.pmd_cpd import Location, PmdCpd, report
from slopguard.config import load_config
from slopguard.hooks import run_stop
from slopguard.vcs import changed_files, committed_content, committed_files_changed

needs_pyscn = pytest.mark.skipif(find_spec("pyscn") is None, reason="no pyscn on this platform")
SEVEN_ARGS = "def load(a, b, c, d, e, f, g):\n    return a, b, c, d, e, f, g\n\n\nprint(load)\n"
LONG = "".join(f"x{i} = {i}\nprint(x{i})\n" for i in range(201))
NESTED = "x: dict[str, dict[str, list[int]]] = {}\nprint(x)\n"


@pytest.fixture(params=[".", "backend", "services/backend app"])
def project(repo, request, monkeypatch):
    """A committed project; unless it is the repo itself, there is a `frontend` next to it."""
    root = repo / request.param
    write(root, {"src/old.py": "print(1)\n"})
    if root != repo:
        write(repo, {"frontend/web.py": "print(1)\n", "src/old.py": "print(2)\n"})
    commit_all(repo)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    return root


def write(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)


def stop(project):
    return run_stop(stop_input(project))


def test_changed_files(project):
    write(project, {"src/a.py": "a = 1\nb = 2\nc = 3\n", "src/gone.py": "", "src/é b.py": "1\n"})
    commit_all(project)
    write(project, {"src/old.py": "print(3)\n", "src/new.py": "", "src/é b.py": "2\n"})
    git(project, "mv", "src/a.py", "src/renamed.py")
    (project / "src/gone.py").unlink()
    expected = ["src/new.py", "src/old.py", "src/renamed.py", "src/é b.py"]
    assert sorted(changed_files(project)) == expected
    committed = committed_files_changed(project, ["src"])
    assert sorted(committed) == ["src/a.py", "src/gone.py", "src/old.py", "src/é b.py"]
    assert committed_content(project, "src/old.py") == "print(1)\n"
    assert committed_content(project, "src/new.py") == ""


@pytest.mark.parametrize(
    ("text", "code"),
    [(SEVEN_ARGS, "PLR0913"), (LONG, "file-length"), (NESTED, "annotation-depth")],
    ids=["arguments", "file-length", "annotation-depth"],
)
def test_edit_limits(project, text, code):
    # A new file.
    write(project, {"src/bad.py": text})
    outcome = stop(project)
    assert outcome.exit_code == 2
    assert "\nsrc/bad.py:1: " in outcome.stderr
    assert code in outcome.stderr
    # A modified file: what was there at the last commit is not reported, unless it gets worse.
    commit_all(project)
    write(project, {"src/bad.py": "\n" + text.replace("print", "repr", 1)[:-1]})
    assert stop(project).exit_code == (2 if code == "file-length" else 0)
    write(project, {"src/bad.py": text, "src/old.py": text})
    outcome = stop(project)
    assert (outcome.exit_code, "\nsrc/old.py:1: " in outcome.stderr) == (2, True)
    assert "src/bad.py" not in outcome.stderr


def test_existing_violations_block(project):
    write(project, {"src/bad.py": SEVEN_ARGS})
    (project / "pyproject.toml").write_text(
        '[tool.slopguard.edit]\nexisting_violations = "block"\n'
    )
    commit_all(project)
    write(project, {"src/bad.py": SEVEN_ARGS + "\n"})
    assert "src/bad.py:1: PLR0913" in stop(project).stderr


def test_renamed_file(project):
    write(project, {"src/bad.py": SEVEN_ARGS})
    commit_all(project)
    git(project, "mv", "src/bad.py", "src/renamed.py")
    outcome = stop(project)
    assert outcome.exit_code == 2
    assert "src/renamed.py:1: PLR0913" in outcome.stderr


def test_types_are_compared_with_the_last_commit(project):
    old = "from app.tables import Table\n\n\ndef f(x: Table) -> None: ...\n"
    write(project, {"src/app/tables.py": "import pandas\n\nTable = pandas.DataFrame\n"})
    write(project, {"src/app/use.py": old})
    commit_all(project)
    write(project, {"src/app/use.py": f"\n{old}\n\ndef g(x: Table) -> None: ...\n"})
    context = Context(project, load_config(project), changed_files(project))
    [finding] = HiddenTypes().run(context)
    assert (finding.path, finding.line, finding.code) == ("src/app/use.py", 8, "forbidden-type")


def test_exclude_patterns_are_relative_to_the_project(project):
    write(project, {"src/bad.py": SEVEN_ARGS})
    (project / "pyproject.toml").write_text('[tool.slopguard]\nexclude = ["src/bad.py"]\n')
    assert stop(project).exit_code == 0


def test_dead_code(project):
    copy_fixture("dead.py", project, "src/app.py")
    write(project, {"slopguard.toml": '[dead_code]\nreport_unused_code = "always"\n'})
    outcome = stop(project)
    assert (outcome.exit_code, "src/app.py:5: dead-code" in outcome.stderr) == (2, True)


def test_duplication_involves_a_changed_file(project):
    write(project, {"src/a.py": "1\n"})
    context = Context(project, load_config(project), changed_files(project))
    block = [Location(f"src/{name}.py", 1) for name in ("a", "b", "c")]
    assert [finding.path for finding in report([block], context)] == ["src/a.py"]
    assert report([[*block[1:], Location("src/d.py", 1)]], context) == []


@needs_pmd
def test_real_pmd_flags_three_copies(project):
    for name in ("a", "b"):
        copy_fixture("dup_block.py", project, f"src/{name}.py")
    commit_all(project)
    copy_fixture("dup_block.py", project, "src/c.py")
    findings = PmdCpd().run(Context(project, load_config(project), changed_files(project)))
    assert [(finding.path, finding.code) for finding in findings] == [("src/c.py", "duplication")]


@needs_pyscn
def test_coupling_is_compared_with_the_last_commit(project):
    limits = "max_module_imports = 1\nmax_dependencies = 1\n"
    write(
        project,
        {
            "pyproject.toml": "[tool.slopguard.dead_code]\nenabled = false\n"
            f"[tool.slopguard.coupling]\nforbid_unstable_imports = false\n{limits}",
            "src/app/__init__.py": "",
            "src/app/parts.py": "class A: ...\n\n\nclass B: ...\n\n\nclass C: ...\n",
            "src/app/other.py": "X = 1\n",
            "src/app/unit.py": "from app import other\nfrom app.parts import A, B\n\n\n"
            "class Unit:\n    parts = [A, B]\n",
        },
    )
    commit_all(project)
    unit = project / "src/app/unit.py"
    unit.write_text(unit.read_text() + "\n\nprint(other)\n")
    assert stop(project).exit_code == 0
    # Moving the module and leaving its content alone keeps every number.
    (project / "src/app/unit").mkdir()
    git(project, "mv", "src/app/unit.py", "src/app/unit/__init__.py")
    assert stop(project).exit_code == 0
    unit = project / "src/app/unit/__init__.py"
    unit.write_text(unit.read_text().replace("A, B", "A, B, C"))
    write(project, {"src/app/other.py": "import app.unit\n\nprint(app.unit)\n"})
    outcome = stop(project)
    assert outcome.exit_code == 2
    assert "src/app/unit/__init__.py:5: dependencies" in outcome.stderr
    assert "src/app/other.py:1: import-cycle" in outcome.stderr
    assert "module-imports" not in outcome.stderr


def test_changes_outside_the_project_do_not_count(repo, monkeypatch):
    write(repo, {"backend/src/a.py": "print(1)\n", "frontend/bad.py": "print(1)\n"})
    commit_all(repo)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo / "backend"))
    write(repo, {"frontend/bad.py": SEVEN_ARGS, "src/bad.py": SEVEN_ARGS, "bad.py": SEVEN_ARGS})
    git(repo, "mv", "backend/src/a.py", "frontend/a.py")
    assert changed_files(repo / "backend") == []
    monkeypatch.setattr(review, "run_enabled_checks", lambda *a: pytest.fail("a check ran"))
    assert (stop(repo / "backend").exit_code, stop(repo / "backend").stderr) == (0, "")


def test_file_moved_into_the_project_is_new(repo, monkeypatch):
    write(repo, {"backend/src/a.py": "print(1)\n", "frontend/bad.py": SEVEN_ARGS})
    commit_all(repo)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(repo / "backend"))
    git(repo, "mv", "frontend/bad.py", "backend/src/bad.py")
    assert changed_files(repo / "backend") == ["src/bad.py"]
    assert "src/bad.py:1: PLR0913" in stop(repo / "backend").stderr
