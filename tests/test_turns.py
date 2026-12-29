"""When a starting point moves on, and to which checkout it belongs."""

import json
import subprocess
import sys

import pytest
from turns_helper import commit, prompt, reported, sh, stop, write

from slopguard.cli import main
from slopguard.hooks import run_prompt


def state_files(folder):
    return sorted((folder / ".git" / "slopguard").glob("*"))


def test_interrupted_turn(me):
    prompt(me)
    commit(me, "bad")
    prompt(me)  # no Stop came in between
    assert reported(stop(me)) == {"bad"}


def test_message_during_a_blocked_turn(me):
    prompt(me)
    commit(me, "bad")
    assert stop(me).exit_code == 2
    prompt(me)
    assert reported(stop(me)) == {"bad"}


@pytest.mark.parametrize("kind", ["subagent", "workflow", "teammate", "something new"])
def test_background_agent_that_commits_after_stop(me, kind):
    prompt(me)
    assert stop(me, background_tasks=[{"id": "1", "type": kind}]).exit_code == 0
    commit(me, "bad")
    prompt(me)  # it reports back
    assert reported(stop(me)) == {"bad"}


def test_background_shell_is_not_an_agent(me):
    prompt(me)
    stop(me, background_tasks=[{"id": "1", "type": "shell"}])
    commit(me, "of_the_user")
    prompt(me)
    assert stop(me).stderr == ""


def test_commits_of_the_user_between_turns(me):
    prompt(me)
    stop(me)
    commit(me, "of_the_user")
    prompt(me)
    commit(me, "bad")
    assert reported(stop(me)) == {"bad"}


def test_sessions_have_their_own_start(me):
    prompt(me, "one")
    commit(me, "bad")
    prompt(me, "two")
    assert stop(me, "two").stderr == ""
    assert reported(stop(me, "one")) == {"bad"}


def test_only_the_stop_hook(me):
    commit(me, "committed")
    write(me, "bad")
    assert reported(stop(me)) == {"bad"}
    assert state_files(me) == []


def worktree(me, name, *start):
    folder = me.parent / name
    sh(me, "worktree", "add", "-b", name, str(folder), *start)
    return folder


def test_session_in_a_worktree(me, monkeypatch):
    tree = worktree(me, "tree")
    commit(me, "elsewhere")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tree))
    prompt(tree)
    commit(me, "elsewhere_too")
    commit(tree, "bad")
    assert reported(stop(tree)) == {"bad"}


@pytest.mark.parametrize("when", ["before", "during"])
def test_claude_goes_to_a_worktree(me, when):
    tree = worktree(me, "tree") if when == "before" else None
    prompt(me)
    tree = tree or worktree(me, "tree")
    commit(tree, "bad")
    outcome = stop(tree)  # the project of the session is still `me`
    assert reported(outcome) == {"bad"}
    assert f"in the worktree {tree}" in outcome.stderr


def test_worktree_from_work_of_this_turn_and_of_others(me):
    commit(me.parent / "upstream", "theirs")
    prompt(me)
    sh(me, "fetch")
    assert stop(worktree(me, "from_others", "origin/main")).stderr == ""
    commit(me, "bad")
    sh(me, "branch", "-f", "keep")
    tree = worktree(me, "tree")
    sh(me, "reset", "--hard", "HEAD~1")
    assert reported(stop(tree)) == {"bad"}


def test_other_repo_is_not_the_project(me):
    upstream = me.parent / "upstream"
    prompt(me)
    write(upstream, "bad")
    assert stop(upstream).stderr == ""


def test_submodule(me, monkeypatch):
    sh(
        me,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        str(me.parent / "upstream"),
        "sub",
    )
    sub = me / "sub"
    sh(sub, "config", "user.name", "t")
    sh(sub, "config", "user.email", "t@example.com")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(sub))
    prompt(sub)
    commit(sub, "bad")
    assert reported(stop(sub)) == {"bad"}


@pytest.mark.parametrize("payload", ["", "not json", "[]", "{}", '{"session_id": 3}'])
def test_prompt_hook_survives_anything(me, payload, capsys, monkeypatch):
    run_prompt(payload)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(me / "nowhere"))
    run_prompt(json.dumps({"session_id": "one"}))
    assert capsys.readouterr() == ("", "")


def test_prompt_hook_from_the_command_line(me, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    for folder in (me, outside):
        result = subprocess.run(
            [sys.executable, "-m", "slopguard.cli", "hook", "prompt"],
            input=json.dumps({"session_id": "../x y", "cwd": str(folder)}),
            env={"PATH": "/usr/bin:/bin", "CLAUDE_PROJECT_DIR": str(folder)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    assert [file.name for file in state_files(me)] == ["___x_y.json"]
    assert sh(me, "status", "--short") == ""


def test_broken_state_is_like_none(me):
    prompt(me)
    [file] = state_files(me)
    file.write_text("{")
    write(me, "bad")
    assert reported(stop(me)) == {"bad"}


def test_doctor_tells_about_a_missing_hook(me, monkeypatch, capsys):
    monkeypatch.chdir(me)
    main(["init"])
    main(["doctor"])
    assert "only has the Stop hook" not in capsys.readouterr().out
    file = me / ".claude" / "settings.json"
    settings = json.loads(file.read_text())
    del settings["hooks"]["UserPromptSubmit"]
    settings["hooks"]["Stop"][0]["hooks"][0]["command"] = "uv run slopguard hook stop"
    file.write_text(json.dumps(settings))
    main(["doctor"])
    assert "only has the Stop hook" in capsys.readouterr().out
    main(["init"])
    [group] = json.loads(file.read_text())["hooks"]["UserPromptSubmit"]
    command = "uv run slopguard hook prompt || true"
    assert group["hooks"] == [{"type": "command", "command": command, "timeout": 10}]
