import json
import shutil
import subprocess
from pathlib import Path

import pytest
from turns_helper import SETTINGS, commit, now, sh

FIXTURES = Path(__file__).parent / "fixtures"


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def identity(repo: Path) -> None:
    git(repo, "config", "user.email", "test@example.com")
    git(repo, "config", "user.name", "test")
    git(repo, "config", "commit.gpgsign", "false")


def commit_all(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "snapshot")


def copy_fixture(name: str, repo: Path, dest: str) -> Path:
    target = repo / dest
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / name, target)
    return target


def stop_input(repo: Path, retry: bool = False) -> str:
    """Real Stop hook JSON captured by the M0 probe, pointed at `repo`."""
    name = "stop_retry.json" if retry else "stop_first.json"
    payload = json.loads((FIXTURES / "hooks" / name).read_text())
    payload["cwd"] = str(repo)
    return json.dumps(payload)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q")
    identity(tmp_path)
    (tmp_path / "README.md").write_text("fixture repo\n")
    commit_all(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def me(tmp_path, monkeypatch):
    """A clone; `upstream`, next to it, has the work of other people."""
    monkeypatch.setattr("slopguard.history.time.time", now)
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    git(upstream, "init", "-q", "-b", "main")
    identity(upstream)
    (upstream / "slopguard.toml").write_text(SETTINGS)
    commit(upstream, "old")
    sh(tmp_path, "clone", str(upstream), "me")
    folder = tmp_path / "me"
    identity(folder)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(folder))
    return folder
