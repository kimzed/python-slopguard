"""`slopguard check --base <ref>`, in checkouts like the ones GitHub Actions makes."""

import os
import shutil

import pytest
from conftest import git
from turns_helper import BAD, SETTINGS, commit, sh, write

from slopguard.checks import ruff_limits
from slopguard.cli import main


@pytest.fixture
def pull_request(me):
    """The server: `main`, and a pull request from an older commit of it."""
    server = me.parent / "upstream"
    sh(server, "checkout", "-b", "feature")
    commit(server, "mine")
    sh(server, "checkout", "main")
    commit(server, "theirs")
    _merge_ref(server)
    return server


def _merge_ref(server):
    """What GitHub makes for a pull request, and what `pull_request` workflows check out."""
    sh(server, "checkout", "--detach", "main")
    sh(server, "merge", "--no-ff", "--no-edit", "feature")
    sh(server, "update-ref", "refs/pull/1/merge", "HEAD")
    sh(server, "checkout", "main")


def checkout(server, monkeypatch, depth=0):
    """The steps of actions/checkout: 0 is all branches with their history."""
    folder = server.parent / "work"
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", f"file://{server}")
    merge = "+refs/pull/1/merge:refs/remotes/pull/1/merge"
    limits = (
        [f"--depth={depth}", merge] if depth else ["+refs/heads/*:refs/remotes/origin/*", merge]
    )
    git(folder, "fetch", "-q", "--no-tags", "origin", *limits)
    git(folder, "checkout", "-q", "--force", "refs/remotes/pull/1/merge")
    monkeypatch.chdir(folder)
    return folder


def check(capsys, base="origin/main"):
    code = main(["check", "--base", base])
    out, err = capsys.readouterr()
    return code, out, err


def test_only_what_the_pull_request_adds(pull_request, monkeypatch, capsys):
    checkout(pull_request, monkeypatch)
    code, out, err = check(capsys)
    assert code == 1
    assert "2 problem(s) must be fixed before the merge:" in out
    assert "mine.py:1: PLR0913" in out
    assert "theirs" not in out
    assert err == ""


def test_good_pull_request_says_what_was_checked(pull_request, monkeypatch, capsys):
    sh(pull_request, "checkout", "feature")
    commit(pull_request, "mine", "x: int = 1\n")
    _merge_ref(pull_request)
    checkout(pull_request, monkeypatch)
    main_commit = sh(pull_request, "rev-parse", "main")[:7]
    code, out, _ = check(capsys)
    assert code == 0
    assert out == (
        "slopguard: no problems."
        f" 1 Python file(s) changed, compared with origin/main at {main_commit}.\n"
    )


def test_no_second_chance_like_at_stop(pull_request, monkeypatch, capsys):
    checkout(pull_request, monkeypatch)
    assert [check(capsys)[0] for _ in range(3)] == [1, 1, 1]


def test_loosened_setting_fails(pull_request, monkeypatch, capsys):
    sh(pull_request, "checkout", "feature")
    (pull_request / "slopguard.toml").write_text(SETTINGS + "[edit]\nmax_args = 9\n")
    commit(pull_request, "mine", "x: int = 1\n")
    _merge_ref(pull_request)
    checkout(pull_request, monkeypatch)
    code, out, _ = check(capsys)
    assert code == 1
    assert "less strict than in origin/main" in out
    assert "a person has to decide" in out
    assert "tell them" not in out


def test_broken_settings_fail(pull_request, monkeypatch, capsys):
    sh(pull_request, "checkout", "feature")
    (pull_request / "slopguard.toml").write_text("max_findings = 'many'\n")
    commit(pull_request, "mine", "x: int = 1\n")
    _merge_ref(pull_request)
    checkout(pull_request, monkeypatch)
    code, out, err = check(capsys)
    assert code == 1
    assert "broken-settings" in out
    assert "max_findings" in err


def test_settings_that_were_broken_can_be_repaired(me, monkeypatch, capsys):
    (me / "slopguard.toml").write_text("nonsense = 1\n")
    commit(me, "older", "x: int = 1\n")
    monkeypatch.chdir(me)
    code, _, err = check(capsys, "main")
    assert code == 2  # still broken, and nothing to compare with
    assert "nonsense" in err
    sh(me, "checkout", "-b", "repair")
    (me / "slopguard.toml").write_text(SETTINGS)
    code, _, err = check(capsys, "main")
    assert code == 0
    assert "the settings in main are not valid, so they were not compared" in err


def test_number_out_of_range_in_the_base(me, monkeypatch, capsys):
    (me / "slopguard.toml").write_text(SETTINGS + "[edit]\nmax_args = -1\nmax_complexity = 5\n")
    commit(me, "older", "x: int = 1\n")
    monkeypatch.chdir(me)
    sh(me, "checkout", "-b", "repair")
    commit(me, "newer", "x: int = 1\n")
    code, out, err = check(capsys, "main")
    assert (code, out) == (2, "")
    assert "'edit.max_args' must be 0 or more, got -1" in err
    (me / "slopguard.toml").write_text(SETTINGS + "[edit]\nmax_args = 4\nmax_complexity = 5\n")
    code, _, err = check(capsys, "main")
    assert (code, err) == (0, "")
    (me / "slopguard.toml").write_text(SETTINGS + "[edit]\nmax_args = 4\nmax_complexity = 60\n")
    code, out, _ = check(capsys, "main")
    assert code == 1
    assert "`edit.max_complexity` went from 5 to 60" in out


def test_shallow_clone_fails(pull_request, monkeypatch, capsys):
    folder = checkout(pull_request, monkeypatch, depth=1)
    code, out, err = check(capsys)
    assert (code, out) == (2, "")
    assert "there is no branch or commit `origin/main`" in err
    assert "fetch-depth: 0" in err
    git(folder, "fetch", "-q", "--depth=1", "origin", "+refs/heads/main:refs/remotes/origin/main")
    code, out, err = check(capsys)
    assert (code, out) == (2, "")
    assert "shallow clone" in err
    assert "fetch-depth: 0" in err


def test_shallow_clone_with_the_base_itself(pull_request, monkeypatch, capsys):
    checkout(pull_request, monkeypatch, depth=2)
    code, out, _ = check(capsys, "HEAD^1")
    assert code == 1
    assert "mine.py" in out
    assert "theirs" not in out


def test_outside_git_and_before_the_first_commit(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    code, _, err = check(capsys)
    assert code == 2
    assert "Git says: fatal: not a git repository" in err
    git(tmp_path, "init", "-q")
    code, _, err = check(capsys)
    assert code == 2
    assert "there is no commit yet" in err


def test_no_commit_in_common(me, monkeypatch, capsys):
    sh(me, "checkout", "--orphan", "other")
    commit(me, "mine")
    monkeypatch.chdir(me)
    code, _, err = check(capsys, "main")
    assert code == 2
    assert "no commit in common" in err


@pytest.mark.parametrize("ref", ["", "-x", "origin/"])
def test_strange_names(me, monkeypatch, capsys, ref):
    monkeypatch.chdir(me)
    assert main(["check", f"--base={ref}"]) == 2
    assert "no branch or commit" in capsys.readouterr().err


def test_a_tool_that_crashes_does_not_pass(me, monkeypatch, capsys):
    monkeypatch.chdir(me)
    write(me, "bad")
    monkeypatch.setattr(ruff_limits, "_lint", _crash)
    code, out, err = check(capsys)
    assert (code, out) == (2, "")
    assert "cannot check everything: ruff_limits failed: boom" in err
    assert "not blocking" not in err


def _crash(*_args: object) -> None:
    raise ruff_limits.ToolError("boom")


@pytest.mark.parametrize("policy", ["skip", "error", "warn"])
def test_a_missing_tool(me, monkeypatch, capsys, policy):
    monkeypatch.setenv("PATH", os.path.dirname(shutil.which("git")))
    if shutil.which("pmd"):
        pytest.skip("PMD is in the same folder as git")
    monkeypatch.chdir(me)
    settings = SETTINGS.replace("[duplication]\nenabled = false\n", "")
    (me / "slopguard.toml").write_text(f'on_missing_tool = "{policy}"\n{settings}')
    write(me, "src/fine", "x: int = 1\n")
    sh(me, "add", "-A")
    sh(me, "commit", "-m", "settings")
    write(me, "src/fine_too", "x: int = 1\n")
    code, out, err = check(capsys, "HEAD")
    assert code == {"skip": 0, "error": 1, "warn": 2}[policy]
    assert ("missing-tool" in out) == (policy == "error")
    assert ("Install it, or set" in err) == (policy == "warn")


def test_whole_branch_with_all_checks(me, monkeypatch, capsys):
    """Dead code and coupling get the base too, not the last commit."""
    (me / "slopguard.toml").write_text(
        "[duplication]\nenabled = false\n[dead_code]\nenabled = false\n"
    )
    for name in "abcdef":
        commit(me, f"src/{name}", "x: int = 1\n")
    sh(me, "branch", "start")
    imports = "\n".join(f"import {name}" for name in "abcdef")
    commit(me, "src/hub", imports + "\n" + BAD)
    commit(me, "src/later", "x: int = 1\n")
    monkeypatch.chdir(me)
    code, out, _ = check(capsys, "start")
    assert code == 1
    assert "PLR0913" in out
    assert "module-imports" in out
