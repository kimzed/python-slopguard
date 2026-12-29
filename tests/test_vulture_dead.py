import subprocess
import sys

import pytest
from conftest import FIXTURES, commit_all, copy_fixture, git, stop_input

from slopguard.checks import vulture_dead
from slopguard.checks.base import Context
from slopguard.checks.vulture_dead import VultureDead, _parse
from slopguard.cli import main
from slopguard.config import load_config
from slopguard.hooks import run_stop
from slopguard.vcs import changed_files


def run(repo, **dead_code):
    config = load_config(repo)
    config["dead_code"].update(dead_code)
    return VultureDead().run(Context(repo, config, changed_files(repo)))


def names(findings):
    return sorted(finding.message for finding in findings)


def test_parses_real_vulture_output_and_skips_other_lines():
    findings = _parse((FIXTURES / "vulture_output.txt").read_text())
    assert len(findings) == 7
    assert findings[4].path == "src/app.py"
    assert findings[4].line == 6
    assert findings[4].message == "unused function 'unused_helper'"


def test_parses_output_without_size_suffix():
    [finding] = _parse("src/a.py:3: unused class 'Foo' (60% confidence)\n")
    assert (finding.path, finding.line, finding.code) == ("src/a.py", 3, "dead-code")


def test_unused_function_is_flagged(repo):
    copy_fixture("dead.py", repo, "src/app.py")
    assert names(run(repo)) == ["unused function 'handler'", "unused function 'unused_helper'"]


def test_decorator_ignored_function_is_not_flagged(repo):
    copy_fixture("dead.py", repo, "src/app.py")
    assert names(run(repo, ignore_decorators=["@route"])) == ["unused function 'unused_helper'"]


def test_whitelisted_function_is_not_flagged(repo):
    copy_fixture("dead.py", repo, "src/app.py")
    (repo / "vulture_whitelist.py").write_text("unused_helper\nhandler\n")
    assert run(repo) == []


def test_generated_whitelist_exempts_existing_dead_code(repo):
    copy_fixture("dead.py", repo, "src/app.py")
    whitelist = subprocess.run(
        [sys.executable, "-m", "vulture", "src", "--make-whitelist"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    (repo / "vulture_whitelist.py").write_text(whitelist)
    assert run(repo) == []


def test_missing_paths_are_skipped(repo):
    assert run(repo, paths=["does_not_exist"]) == []


def test_excluded_paths_are_skipped(repo):
    copy_fixture("dead.py", repo, "src/generated/app.py")
    (repo / "pyproject.toml").write_text('[tool.slopguard]\nexclude = ["*/generated/*"]\n')
    assert run(repo) == []


def test_tool_error_is_not_a_finding(repo, monkeypatch):
    copy_fixture("dead.py", repo, "src/app.py")
    crash = "import sys; sys.exit('boom')"
    monkeypatch.setattr(vulture_dead, "VULTURE", [sys.executable, "-c", crash])
    outcome = run_stop(stop_input(repo))
    assert outcome.exit_code == 0
    assert "dead_code failed: vulture exited 1: boom (not blocking)" in outcome.stderr


@pytest.fixture
def stop_then_check(repo, monkeypatch, capsys):
    """What a turn reports about a new `src/app.py`, and then CI once it is committed."""

    def run_both(source, settings=""):
        (repo / "slopguard.toml").write_text(
            f"[duplication]\nenabled = false\n[dead_code]\n{settings}\n"
        )
        commit_all(repo)
        git(repo, "branch", "start")
        (repo / "src").mkdir()
        (repo / "src/app.py").write_text(source)
        at_stop = run_stop(stop_input(repo))
        commit_all(repo)
        monkeypatch.chdir(repo)
        code = main(["check", "--base", "start"])
        return (at_stop.exit_code, at_stop.stderr), (code, capsys.readouterr().out)

    return run_both


UNUSED = (FIXTURES / "dead.py").read_text()


def test_new_unused_function_waits_for_the_merge(stop_then_check):
    at_stop, in_ci = stop_then_check(UNUSED)
    assert at_stop == (0, "")
    assert in_ci[0] == 1
    assert "src/app.py:5: dead-code unused function 'unused_helper'" in in_ci[1]


def test_new_unused_function_at_every_turn(stop_then_check):
    results = stop_then_check(UNUSED, 'report_unused_code = "always"')
    assert [code for code, _ in results] == [2, 1]
    for _, text in results:
        assert "src/app.py:5: dead-code unused function 'unused_helper'" in text


SURE = """import os


def add(a: int, b: int) -> int:
    return a
    print(a)


add(1, 2)
"""


@pytest.mark.parametrize(
    ("settings", "has_import"),
    [("", True), ("min_confidence = 0", True), ("min_confidence = 100", False)],
)
def test_what_is_wrong_right_away_never_waits(stop_then_check, settings, has_import):
    results = stop_then_check(SURE, settings)
    assert [code for code, _ in results] == [2, 1]
    for _, text in results:
        assert "unreachable code after 'return'" in text
        assert ("unused import 'os'" in text) == has_import
