import json
from importlib.util import find_spec

import pytest
from conftest import commit_all, copy_fixture, stop_input

from slopguard import doctor
from slopguard.cli import main
from slopguard.config import DEFAULTS, load_config
from slopguard.hooks import run_stop
from slopguard.init import HOOK_COMMAND, init_project

USER_SOUND_HOOK = {
    "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "paplay complete.oga || true"}]}],
        "Notification": [{"hooks": [{"type": "command", "command": "paplay message.oga"}]}],
    },
    "model": "opus",
}


def settings(repo):
    return json.loads((repo / ".claude" / "settings.json").read_text())


def test_init_on_empty_project(repo):
    init_project(repo)
    assert load_config(repo) == DEFAULTS
    assert not (repo / "pyproject.toml").exists()
    text = (repo / "slopguard.toml").read_text()
    assert (
        "[coupling]\nenabled = true\n"
        'paths = ["src"]\n'
        "max_module_imports = 5\nforbid_import_cycles = true\nforbid_unstable_imports = true\n"
        "unstable_import_tolerance = 0.0\n"
        "max_module_importers = 0\nmax_dependencies = 5\n"
    ) in text
    assert "[types]\nenabled = true\nrequire_annotations = true\n" in text
    # The examples are valid once they are not comments any more.
    (repo / "slopguard.toml").write_text(text.replace('# "', '"'))
    forbidden = load_config(repo)["types"]["forbidden"]
    assert forbidden["myproject.RawTable"] == "Use CleanTable instead"
    assert "numpy.ndarray" not in forbidden
    [group] = settings(repo)["hooks"]["Stop"]
    assert group["hooks"] == [{"type": "command", "command": HOOK_COMMAND, "timeout": 120}]


def test_init_preserves_existing_hooks_and_settings(repo):
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text(json.dumps(USER_SOUND_HOOK))
    init_project(repo)
    result = settings(repo)
    assert result["model"] == "opus"
    assert result["hooks"]["Notification"] == USER_SOUND_HOOK["hooks"]["Notification"]
    stop_commands = [
        hook["command"] for group in result["hooks"]["Stop"] for hook in group["hooks"]
    ]
    assert stop_commands == ["paplay complete.oga || true", HOOK_COMMAND]


def test_init_is_idempotent(repo):
    init_project(repo)
    first = (repo / "slopguard.toml").read_text(), settings(repo)
    actions = init_project(repo)
    assert ((repo / "slopguard.toml").read_text(), settings(repo)) == first
    config_action, whitelist_action, hook_action = actions
    assert config_action == "kept existing slopguard.toml"
    assert whitelist_action == "no dead_code paths exist yet; whitelist not generated"
    assert hook_action.startswith("kept existing")


def test_init_keeps_existing_config_and_other_tables(repo):
    original = '[project]\nname = "demo"\n\n[tool.slopguard.edit]\nmax_complexity = 9\n'
    (repo / "pyproject.toml").write_text(original)
    assert init_project(repo)[0] == "kept existing [tool.slopguard] in pyproject.toml"
    assert (repo / "pyproject.toml").read_text() == original
    assert not (repo / "slopguard.toml").exists()


def test_init_leaves_pyproject_alone(repo):
    original = '[project]\nname = "demo"'
    (repo / "pyproject.toml").write_text(original)
    assert init_project(repo)[0] == "wrote slopguard.toml"
    assert (repo / "pyproject.toml").read_text() == original
    assert load_config(repo) == DEFAULTS


def test_init_adds_no_permission_rule(repo):
    init_project(repo)
    assert "permissions" not in settings(repo)


def test_init_and_doctor_say_which_settings_are_used(repo, monkeypatch, capsys):
    (repo / "slopguard.toml").write_text("[edit]\nmax_args = 3\n")
    (repo / "pyproject.toml").write_text("[tool.slopguard]\nmax_findings = 3\n")
    note = "slopguard.toml is used, [tool.slopguard] in pyproject.toml is ignored"
    assert init_project(repo)[0] == f"kept existing slopguard.toml; {note}"
    monkeypatch.chdir(repo)
    main(["doctor"])
    assert note in capsys.readouterr().out


def test_init_whitelist_makes_existing_dead_code_pass(repo):
    copy_fixture("dead.py", repo, "src/app.py")
    commit_all(repo)
    (repo / "slopguard.toml").write_text('[dead_code]\nreport_unused_code = "always"\n')
    (repo / "src" / "app.py").write_text((repo / "src" / "app.py").read_text() + "\n")
    assert run_stop(stop_input(repo)).exit_code == 2
    actions = init_project(repo)
    assert "wrote vulture_whitelist.py exempting 2 existing dead-code item(s)" in actions
    assert run_stop(stop_input(repo)).exit_code == 0


def test_init_refuses_invalid_settings_json(repo, monkeypatch, capsys):
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text("{not json")
    monkeypatch.chdir(repo)
    assert main(["init"]) == 1
    assert "init failed" in capsys.readouterr().err
    assert (repo / ".claude" / "settings.json").read_text() == "{not json"


def test_doctor_reports_missing_java(monkeypatch):
    real_which = doctor.shutil.which
    monkeypatch.setattr(
        doctor.shutil, "which", lambda name: None if name == "java" else real_which(name)
    )
    ok, lines = doctor.run_doctor()
    assert not ok
    assert "FAIL java: java not found on PATH; PMD needs a Java 8+ runtime" in lines


def test_doctor_reports_missing_pmd_with_pinned_download(monkeypatch):
    monkeypatch.setattr(
        doctor.shutil, "which", lambda name: None if name == "pmd" else "/usr/bin/" + name
    )
    _, lines = doctor.run_doctor()
    [pmd_line] = [line for line in lines if "pmd" in line.split(":")[0]]
    assert pmd_line.startswith(
        "FAIL pmd: pmd not found on PATH; install PMD 7.28.0 from https://github.com/pmd/pmd/releases/download/pmd_releases/7.28.0/"
    )


@pytest.mark.parametrize(
    ("banner", "ok"), [("PMD 7.28.0 (abc)", True), ("PMD 7.27.1 (abc)", False)]
)
def test_doctor_enforces_pmd_pin(monkeypatch, banner, ok):
    monkeypatch.setattr(doctor.shutil, "which", lambda name: "/usr/bin/pmd")
    monkeypatch.setattr(
        doctor, "_output", lambda command: f"  ascii art\n{banner}\nJava version: 21"
    )
    _, _, problem = doctor._pmd()
    assert (problem is None) == ok
    if not ok:
        assert "found PMD 7.27.1, slopguard is pinned to 7.28.0" in problem


def test_doctor_reports_missing_pyscn(monkeypatch):
    monkeypatch.setattr(doctor, "find_spec", lambda name: None)
    ok, lines = doctor.run_doctor()
    assert not ok
    [line] = [line for line in lines if line.startswith("FAIL pyscn: ")]
    assert "no build for this platform" in line
    assert "the coupling check cannot run here" in line


@pytest.mark.skipif(find_spec("pyscn") is None, reason="no pyscn on this platform")
def test_doctor_reports_pinned_pyscn():
    _, lines = doctor.run_doctor()
    assert "ok   pyscn: pyscn version 1.35.0" in lines


def test_doctor_reports_pinned_python_tools():
    _, lines = doctor.run_doctor()
    assert "ok   ruff: ruff 0.16.9" in lines
    assert "ok   vulture: vulture 2.16" in lines
