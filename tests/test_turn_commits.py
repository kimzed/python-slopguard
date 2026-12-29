"""What Claude commits during a turn is checked; what arrives from others is not."""

import pytest
from conftest import git, identity
from turns_helper import BAD, SETTINGS, commit, now, prompt, reported, sh, stop, write

GOOD = "def {name}(a: int) -> int:\n    return a\n"


def others(me, name, content=BAD):
    commit(me.parent / "upstream", name, content)


def test_committed_work_is_checked(me):
    prompt(me)
    commit(me, "bad")
    write(me, "bad_too")
    outcome = stop(me)
    assert outcome.exit_code == 2
    assert reported(outcome) == {"bad", "bad_too"}


def test_only_new_violations_count_in_committed_files(me):
    commit(me, "legacy", BAD.replace("{name}", "first"))
    prompt(me)
    commit(me, "legacy", BAD.replace("{name}", "first") + "\n\n" + BAD.replace("{name}", "second"))
    assert "`second`" not in stop(me).stderr  # ruff does not name the function
    assert stop(me).stderr.count("PLR0913") == 1


def test_forgotten_at_the_next_message(me):
    prompt(me)
    commit(me, "bad")
    assert stop(me).exit_code == 2
    assert stop(me, stop_hook_active=True).exit_code == 0
    prompt(me)
    assert stop(me).stderr == ""


def test_uncommitted_leftovers_are_still_checked(me):
    write(me, "bad")
    prompt(me)
    assert reported(stop(me)) == {"bad"}


def test_loosened_and_committed_setting(me):
    prompt(me)
    (me / "slopguard.toml").write_text(SETTINGS + "[edit]\nmax_args = 9\n")
    commit(me, "bad")
    outcome = stop(me)
    assert outcome.exit_code == 2
    assert "loosened-setting" in outcome.stderr
    assert "also if it is committed" in outcome.stderr


def test_loosened_setting_that_arrives_by_pull(me):
    prompt(me)
    (me.parent / "upstream" / "slopguard.toml").write_text(SETTINGS + "[edit]\nmax_args = 9\n")
    others(me, "theirs")
    sh(me, "pull", "--ff-only")
    assert stop(me).stderr == ""


def test_removed_file(me):
    prompt(me)
    sh(me, "rm", "old.py")
    sh(me, "commit", "-m", "gone")
    assert stop(me).stderr == ""


@pytest.mark.parametrize(
    "arrive",
    [
        ["pull", "--no-rebase", "--no-edit"],
        ["pull", "--rebase"],
        ["-c", "pull.rebase=false", "pull", "--no-ff", "--no-edit"],
    ],
)
@pytest.mark.parametrize("mine_first", [True, False])
def test_pull(me, arrive, mine_first):
    others(me, "theirs")
    prompt(me)
    if mine_first:
        commit(me, "mine")
    sh(me, *arrive)
    if not mine_first:
        commit(me, "mine")
    assert reported(stop(me)) == {"mine"}


def test_pull_only(me):
    others(me, "theirs")
    prompt(me)
    sh(me, "pull")
    assert stop(me).stderr == ""


def test_fetch_and_merge_or_rebase(me):
    others(me, "theirs")
    prompt(me)
    commit(me, "mine")
    sh(me, "fetch")
    sh(me, "merge", "--no-edit", "origin/main")
    others(me, "theirs_too")
    sh(me, "fetch")
    sh(me, "rebase", "origin/main")
    assert reported(stop(me)) == {"mine"}


def test_merge_with_a_conflict(me):
    commit(me, "both", "x = 1\n")
    others(me, "both", "x = 2\n")
    others(me, "theirs")
    prompt(me)
    sh(me, "fetch")
    sh(me, "merge", "origin/main", check=False)
    commit(me, "both", BAD, "solved")
    assert reported(stop(me)) == {"both"}


def test_rebase_with_a_conflict(me):
    commit(me, "both", "x = 1\n")
    others(me, "both", "x = 2\n")
    others(me, "theirs")
    prompt(me)
    sh(me, "fetch")
    sh(me, "rebase", "origin/main", check=False)
    write(me, "both")
    sh(me, "add", "-A")
    sh(me, "rebase", "--continue")
    assert reported(stop(me)) == {"both"}


def test_rebase_of_earlier_work_is_not_new(me):
    commit(me, "earlier")
    others(me, "theirs")
    prompt(me)
    sh(me, "pull", "--rebase")
    assert stop(me).stderr == ""


def test_amend_of_an_earlier_commit(me):
    commit(me, "earlier")
    prompt(me)
    write(me, "mine")
    sh(me, "add", "-A")
    sh(me, "commit", "--amend", "-m", "again")
    assert reported(stop(me)) == {"mine"}


def test_reset_to_uncommitted(me):
    commit(me, "earlier")
    prompt(me)
    commit(me, "mine")
    sh(me, "reset", "HEAD~1")
    assert reported(stop(me)) == {"mine"}


def test_new_branch(me):
    prompt(me)
    sh(me, "checkout", "-b", "feature")
    commit(me, "mine")
    sh(me, "checkout", "main")
    sh(me, "merge", "feature")  # a fast-forward
    assert reported(stop(me)) == {"mine"}


def test_new_branch_from_others(me):
    others(me, "theirs")
    prompt(me)
    sh(me, "fetch")
    sh(me, "checkout", "-b", "feature", "origin/main")
    commit(me, "mine")
    assert reported(stop(me)) == {"mine"}


def test_branch_that_was_there(me):
    sh(me, "checkout", "-b", "feature")
    commit(me, "earlier")
    sh(me, "checkout", "main")
    prompt(me)
    sh(me, "checkout", "feature")
    assert stop(me).stderr == ""
    commit(me, "mine")
    assert reported(stop(me)) == {"mine"}


def test_merge_of_a_branch_that_was_there(me):
    sh(me, "checkout", "-b", "feature")
    commit(me, "earlier")
    sh(me, "checkout", "main")
    prompt(me)
    commit(me, "mine")
    sh(me, "merge", "--no-edit", "feature")
    assert reported(stop(me)) == {"mine"}


@pytest.mark.parametrize("command", ["cherry-pick", "revert"])
def test_commits_that_git_makes_here(me, command):
    commit(me, "again")
    sh(me, "rm", "again.py")
    sh(me, "commit", "-m", "gone")
    prompt(me)
    # Both bring the file back.
    sh(me, command, *(["HEAD~1"] if command == "cherry-pick" else ["--no-edit", "HEAD"]))
    assert reported(stop(me)) == {"again"}


def test_detached_head(me):
    sh(me, "checkout", "--detach")
    prompt(me)
    commit(me, "mine")
    assert reported(stop(me)) == {"mine"}


def test_without_a_reflog_everything_counts(me):
    prompt(me)
    commit(me, "mine")
    (me / ".git" / "logs" / "HEAD").unlink()
    assert reported(stop(me)) == {"mine"}


def test_first_commits_of_a_repo(tmp_path, monkeypatch):
    monkeypatch.setattr("slopguard.history.time.time", now)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    git(tmp_path, "init", "-q")
    identity(tmp_path)
    (tmp_path / "slopguard.toml").write_text(SETTINGS)
    prompt(tmp_path)
    write(tmp_path, "early")
    assert reported(stop(tmp_path)) == {"early"}
    commit(tmp_path, "mine")
    commit(tmp_path, "mine_too")
    assert reported(stop(tmp_path)) == {"early", "mine", "mine_too"}


def test_subdirectory(me, monkeypatch):
    project = me / "backend"
    write(me, "backend/old")
    (project / "slopguard.toml").write_text(SETTINGS)
    commit(me, "root")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    prompt(project)
    commit(me, "backend/mine")
    commit(me, "outside")
    assert reported(stop(project)) == {"mine"}


def test_other_branch_is_compared_with_itself(me):
    commit(me, "legacy")
    sh(me, "checkout", "-b", "cleaned")
    commit(me, "legacy", GOOD)
    prompt(me)
    sh(me, "checkout", "main")
    commit(me, "mine")
    assert reported(stop(me)) == {"mine"}


def test_own_commit_of_before_that_comes_back(me):
    commit(me, "earlier")
    sh(me, "push", "origin", "main:refs/heads/shared")
    sh(me, "reset", "--hard", "HEAD~1")
    prompt(me)
    sh(me, "pull", "origin", "shared")
    assert stop(me).stderr == ""
