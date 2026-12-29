"""`existing_violations = "block"` for the coupling and the types check: clean up file by file."""

from importlib.util import find_spec

import pytest
from conftest import commit_all, stop_input
from test_hidden_types import run as run_types
from test_hidden_types import write
from test_pyscn_coupling import run as run_coupling

from slopguard.checks import pyscn_coupling
from slopguard.hooks import run_stop

needs_pyscn = pytest.mark.skipif(find_spec("pyscn") is None, reason="no pyscn on this platform")
BLOCK = {"existing_violations": "block"}
LEGACY = {
    "src/app/__init__.py": "",
    "src/app/parts.py": "class A: ...\nclass B: ...\n",
    # Imports three modules, one of them in a circle, and uses two classes.
    "src/app/hub.py": "import app.left\nimport app.shaky\nfrom app.parts import A, B\n\n"
    "class Hub:\n    parts = [A, B]\n",
    "src/app/left.py": "import app.hub\n",
    "src/app/top.py": "import app.hub\n",
    "src/app/shaky.py": "import app.parts\nimport app.x\nimport app.y\n",
    "src/app/x.py": "import app.y\n",
    "src/app/y.py": "import app.x\n",
}
LIMITS = {"max_module_imports": 2, "max_dependencies": 1, "max_module_importers": 0}


@pytest.fixture
def legacy(repo):
    write(repo, LEGACY)
    commit_all(repo)
    return repo


def change(repo, *names):
    """Change only these modules, without touching their imports."""
    write(repo, LEGACY)
    for name in names:
        write(repo, {f"src/app/{name}.py": LEGACY[f"src/app/{name}.py"] + "\nX = 1\n"})


def found(findings):
    return sorted((finding.path.split("/")[-1], finding.code) for finding in findings)


@needs_pyscn
def test_old_coupling_of_a_changed_file(legacy):
    change(legacy, "hub")
    assert run_coupling(legacy, **LIMITS) == []
    findings = run_coupling(legacy, **LIMITS, **BLOCK)
    assert found(findings) == [
        ("hub.py", "dependencies"),
        ("hub.py", "import-cycle"),
        ("hub.py", "module-imports"),
        ("hub.py", "unstable-import"),
    ]
    messages = " ".join(finding.message for finding in findings)
    assert "import cycle: app.hub -> app.left -> app.hub." in messages
    assert "new import" not in messages
    assert "Added by this change" not in messages


@needs_pyscn
def test_old_cycles_are_reported_only_in_the_files_they_go_through(legacy):
    change(legacy, "shaky")  # imports both modules of the cycle x <-> y, but is not in it
    codes = [code for _, code in found(run_coupling(legacy, **BLOCK))]
    assert "import-cycle" not in codes
    change(legacy, "x", "y")
    assert found(run_coupling(legacy, **BLOCK)) == [("x.py", "import-cycle")]


@needs_pyscn
def test_cycle_through_a_changed_file_that_is_not_the_shortest(repo):
    write(repo, {"src/app/__init__.py": "", "src/app/a.py": "import app.b\nimport app.c\n"})
    write(repo, {"src/app/b.py": "import app.a\n", "src/app/c.py": "import app.b\n"})
    commit_all(repo)
    write(repo, {"src/app/c.py": "import app.b\n\nX = 1\n"})
    [finding] = [one for one in run_coupling(repo, **BLOCK) if one.code == "import-cycle"]
    assert (finding.path, "app.c -> app.b -> app.a -> app.c" in finding.message) == (
        "src/app/c.py",
        True,
    )


@needs_pyscn
def test_too_many_importers(legacy):
    limits = {"forbid_import_cycles": False, "forbid_unstable_imports": False} | BLOCK
    # In the file that imports it, or in the module itself if that is changed too.
    change(legacy, "x")  # imports `y`, which `shaky` imports too
    itself, imported = run_coupling(legacy, **limits, max_module_importers=1)
    assert itself.path == imported.path == "src/app/x.py"
    assert "2 of the project's modules import this one (> 1)." in itself.message
    assert "import of app.y, which 2 of the project's modules now import" in imported.message
    change(legacy, "shaky", "x", "y")
    assert found(run_coupling(legacy, **limits, max_module_importers=1)) == [
        ("shaky.py", "module-importers"),  # of `parts`, which is not changed
        ("x.py", "module-importers"),
        ("y.py", "module-importers"),
    ]
    assert run_coupling(legacy, **limits, max_module_importers=2) == []


@needs_pyscn
def test_the_last_commit_is_not_measured_for_nothing(legacy, monkeypatch):
    change(legacy, "hub")
    calls = []
    measure = pyscn_coupling.measure
    monkeypatch.setattr(
        pyscn_coupling, "measure", lambda ctx, **options: calls.append(options) or measure(ctx)
    )
    run_coupling(legacy, **BLOCK)
    assert calls == [{}]


OLD = "import pandas as pd\n\ndef f(x: pd.DataFrame, y) -> None: ...\n"


def test_old_types_of_a_changed_file(repo):
    write(repo, {"a.py": OLD, "b.py": OLD})
    commit_all(repo)
    write(repo, {"a.py": OLD + "\nX = 1\n"})
    settings = "require_annotations = true\n"
    assert run_types(repo, settings) == []
    assert found(run_types(repo, settings + 'existing_violations = "block"\n')) == [
        ("a.py", "forbidden-type"),
        ("a.py", "missing-annotation"),
    ]


@needs_pyscn
def test_each_table_has_its_own_setting(repo):
    write(repo, {**LEGACY, "src/app/old.py": OLD + "\nprint(f)\n"})
    commit_all(repo)
    write(repo, {"src/app/old.py": OLD + "\nprint(f, 1)\n"})
    write(repo, {"src/app/y.py": LEGACY["src/app/y.py"] + "\nprint(1)\n"})
    for table, code in [("edit", ""), ("types", "forbidden-type"), ("coupling", "import-cycle")]:
        write(
            repo,
            {
                "pyproject.toml": "[tool.slopguard.dead_code]\nenabled = false\n"
                f'[tool.slopguard.{table}]\nexisting_violations = "block"\n'
            },
        )
        outcome = run_stop(stop_input(repo))
        assert outcome.exit_code == (2 if code else 0)
        for other in ("forbidden-type", "import-cycle"):
            assert (other in outcome.stderr) == (other == code)
