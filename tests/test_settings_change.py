"""Settings that became less strict since the last commit, at Stop."""

import subprocess

import pytest
from conftest import commit_all, copy_fixture, git, stop_input

from slopguard.hooks import run_stop
from slopguard.init import init_project
from slopguard.settings_change import settings_changes

OWN = "max_findings = 5\n[edit]\nmax_complexity = 5\n"
TABLE = "[tool.slopguard]\nmax_findings = 5\n[tool.slopguard.edit]\nmax_complexity = 5\n"


def write(repo, files):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)


@pytest.fixture
def project(repo):
    write(repo, {"slopguard.toml": OWN})
    commit_all(repo)
    return repo


def messages(repo):
    return [finding.render() for finding in settings_changes(repo) or []]


def test_blocks_once_without_any_python_change(project):
    write(project, {"slopguard.toml": OWN.replace("complexity = 5", "complexity = 60")})
    outcome = run_stop(stop_input(project))
    assert outcome.exit_code == 2
    report = outcome.stderr
    assert "slopguard.toml:1: loosened-setting `edit.max_complexity` went from 5 to 60\n" in report
    assert "If the user changed it or asked for it, leave it as it is" in report
    # Meant for problems in the code.
    assert "must be fixed" not in report
    assert "Fix by refactoring" not in report
    retry = run_stop(stop_input(project, retry=True))
    assert retry.exit_code == 0
    assert "not blocking again" in retry.stderr
    commit_all(project)
    assert run_stop(stop_input(project)).exit_code == 0


def test_not_hidden_by_max_findings(project):
    copy_fixture("slop.py", project, "app/slop.py")
    write(project, {"slopguard.toml": "max_findings = 0\n[edit]\nmax_complexity = 6\n"})
    report = run_stop(stop_input(project)).stderr
    assert "`max_findings` went from 5 to 0" in report
    assert "`edit.max_complexity` went from 5 to 6" in report
    assert "...and 4 more" in report


@pytest.mark.parametrize(
    "files",
    [
        {"slopguard.toml": OWN + "max_args = 3\n"},
        {"slopguard.toml": "# comment\n" + OWN},
        {"slopguard.toml": OWN, "pyproject.toml": "[tool.slopguard.edit]\nmax_args = 99\n"},
    ],
)
def test_stricter_or_the_same_is_fine(project, files):
    write(project, files)
    assert messages(project) == []


@pytest.mark.parametrize("to_own_file", [True, False])
def test_moving_the_settings(repo, to_own_file):
    names = ["pyproject.toml", "slopguard.toml"]
    old, new = names if to_own_file else names[::-1]
    texts = {"pyproject.toml": TABLE, "slopguard.toml": OWN}
    write(repo, {old: texts[old]})
    commit_all(repo)
    (repo / old).unlink()
    write(repo, {new: texts[new]})
    assert messages(repo) == []
    write(repo, {new: texts[new].replace("complexity = 5", "complexity = 9")})
    assert messages(repo) == [
        f"{new}:1: loosened-setting `edit.max_complexity` went from 5 to 9 ({old} had it before)"
    ]


def test_an_empty_file_takes_over(repo):
    write(repo, {"pyproject.toml": TABLE})
    commit_all(repo)
    write(repo, {"slopguard.toml": ""})
    assert [message.split("`")[1] for message in messages(repo)] == ["edit.max_complexity"]


def test_deleting_the_file(project):
    git(project, "rm", "-q", "slopguard.toml")
    [message] = messages(project)
    assert message.startswith(
        "slopguard.toml:1: loosened-setting `edit.max_complexity` went from 5 to 6"
    )


@pytest.mark.parametrize(
    "content", [b"[edit", b"\xff", b"nonsense = 1\n", b"[edit]\nmax_args = '4'\n"]
)
def test_breaking_the_file(project, content):
    copy_fixture("slop.py", project, "app/slop.py")
    (project / "slopguard.toml").write_bytes(content)
    outcome = run_stop(stop_input(project))
    assert outcome.exit_code == 2
    assert (
        "slopguard.toml:1: broken-settings the settings cannot be used any more" in outcome.stderr
    )


def test_breaking_pyproject(repo):
    write(repo, {"pyproject.toml": TABLE})
    commit_all(repo)
    write(repo, {"pyproject.toml": TABLE + "[broken"})
    assert [message.split()[1] for message in messages(repo)] == ["broken-settings"]


def test_first_set_up(repo):
    write(repo, {"pyproject.toml": "[project]\nname = 'x'\n", "src/a.py": "def unused(): ...\n"})
    commit_all(repo)
    init_project(repo)
    assert messages(repo) == []
    write(repo, {"slopguard.toml": "[edit]\nenabled = false\n"})
    assert messages(repo) == []


def test_broken_settings_at_the_last_commit(repo):
    write(repo, {"slopguard.toml": "[edit"})
    commit_all(repo)
    write(repo, {"slopguard.toml": "[edit]\nmax_args = 99\n"})
    assert messages(repo) == []


OUT_OF_RANGE = OWN + "max_args = -1\n[dead_code]\nmin_confidence = 900\n"


@pytest.fixture
def out_of_range(repo):
    """Committed with a slopguard that did not refuse such numbers."""
    write(repo, {"slopguard.toml": OUT_OF_RANGE})
    commit_all(repo)
    return repo


def test_committed_number_out_of_range(out_of_range):
    """No check runs, but Claude is not blocked for what it did not do."""
    copy_fixture("slop.py", out_of_range, "app/slop.py")
    outcome = run_stop(stop_input(out_of_range))
    assert outcome.exit_code == 0
    assert "config error, checks skipped: slopguard.toml: 'edit.max_args' must be" in outcome.stderr


@pytest.mark.parametrize("args", ["-1", "4", "99"])
def test_other_settings_are_compared_with_a_number_out_of_range(out_of_range, args):
    text = OUT_OF_RANGE.replace("max_args = -1", f"max_args = {args}")
    write(out_of_range, {"slopguard.toml": text})
    assert messages(out_of_range) == []
    write(out_of_range, {"slopguard.toml": text.replace("complexity = 5", "complexity = 60")})
    [message] = messages(out_of_range)
    assert "`edit.max_complexity` went from 5 to 60" in message


def test_repaired_number_out_of_range(out_of_range):
    write(out_of_range, {"slopguard.toml": OWN + "max_args = 4\n"})
    outcome = run_stop(stop_input(out_of_range))
    assert (outcome.exit_code, outcome.stderr) == (0, "")


def test_new_number_out_of_range(project):
    write(project, {"slopguard.toml": OWN + "max_args = -1\n"})
    outcome = run_stop(stop_input(project))
    assert outcome.exit_code == 2
    assert "broken-settings" in outcome.stderr
    assert "'edit.max_args' must be 0 or more, got -1" in outcome.stderr


def test_nothing_to_compare_with(tmp_path):
    write(tmp_path, {"slopguard.toml": "[edit]\nmax_args = 99\n"})
    assert messages(tmp_path) == []
    git(tmp_path, "init", "-q")
    assert messages(tmp_path) == []


def test_project_in_a_subdirectory(repo):
    write(repo, {"backend/slopguard.toml": OWN, "slopguard.toml": "[edit]\nmax_complexity = 1\n"})
    commit_all(repo)
    assert messages(repo / "backend") == []
    write(repo, {"backend/slopguard.toml": ""})
    assert len(messages(repo / "backend")) == 1


WHITELIST = "old  # unused function (src/a.py:1)\n_.old_method  # unused method (src/a.py:2)\n"


def test_more_names_in_the_whitelist(project):
    write(project, {"vulture_whitelist.py": WHITELIST})
    commit_all(project)
    # Written again by vulture, in another order.
    write(project, {"vulture_whitelist.py": "_.old_method  # moved\nold\n"})
    assert messages(project) == []
    write(project, {"vulture_whitelist.py": WHITELIST + "_.new\nfrom a import b\n"})
    assert messages(project) == [
        (
            "vulture_whitelist.py:1: loosened-setting the whitelist (`dead_code.whitelist`) now also"
            " exempts `b`, `new`"
        )
    ]
    write(project, {"vulture_whitelist.py": "\n".join(f"n{i}" for i in range(12))})
    assert messages(project)[0].endswith("`n6`, `n7` and 2 more")


def test_another_whitelist(project):
    write(project, {"vulture_whitelist.py": WHITELIST, ".gitignore": "ignored.py\n"})
    commit_all(project)
    write(project, {"ignored.py": WHITELIST + "new\n"})
    write(project, {"slopguard.toml": OWN + '[dead_code]\nwhitelist = "ignored.py"\n'})
    assert [message.split(":")[0] for message in messages(project)] == ["ignored.py"]
    # Git has no old version of it, so this cannot be reported forever.
    commit_all(project)
    assert messages(project) == []


def test_vulture_settings_of_the_project_do_not_apply(project):
    copy_fixture("dead.py", project, "src/app.py")
    write(project, {"slopguard.toml": OWN + '[dead_code]\nreport_unused_code = "always"\n'})
    write(project, {"pyproject.toml": "[tool.vulture]\nignore_names = ['*']\n"})
    assert "src/app.py:5: dead-code" in run_stop(stop_input(project)).stderr
    write(project, {"pyproject.toml": "[broken"})
    assert "src/app.py:5: dead-code" in run_stop(stop_input(project)).stderr


def test_changed_by_a_shell_command(project):
    subprocess.run(
        ["sed", "-i", "s/complexity = 5/complexity = 60/", "slopguard.toml"],
        cwd=project,
        check=True,
    )
    git(project, "add", "-A")
    assert run_stop(stop_input(project)).exit_code == 2
