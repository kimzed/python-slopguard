"""Plays the user, Claude, and other people in a real git repo."""

import json
import os
import subprocess
import time
from pathlib import Path

from slopguard.hooks import Outcome, run_prompt, run_stop

HOOKS = Path(__file__).parent / "fixtures" / "hooks"
# Only the fast checks: these tests are about which files are looked at.
SETTINGS = """
[dead_code]
enabled = false
[duplication]
enabled = false
[coupling]
enabled = false
"""
BAD = "def {name}(a: int, b: int, c: int, d: int, e: int) -> int:\n    return a\n"
# Git notes whole seconds. Work of before a message has to be older than the message.
_clock = [int(time.time()) - 100_000]


def sh(folder: Path, *args: str, check: bool = True) -> str:
    """Runs git, each time a minute later than the time before."""
    _clock[0] += 60
    date = f"{_clock[0]} +0000"
    env = {**os.environ, "GIT_COMMITTER_DATE": date, "GIT_AUTHOR_DATE": date, "GIT_EDITOR": "true"}
    result = subprocess.run(
        ["git", *args], cwd=folder, env=env, capture_output=True, text=True, check=False
    )
    assert not check or result.returncode == 0, result.stderr
    return result.stdout.strip()


def now() -> float:
    _clock[0] += 60
    return float(_clock[0])


def write(folder: Path, name: str, content: str = BAD) -> None:
    path = folder / f"{name}.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content.format(name=path.stem))


def commit(folder: Path, name: str, content: str = BAD, message: str = "work") -> None:
    write(folder, name, content)
    sh(folder, "add", "-A")
    sh(folder, "commit", "-m", message)


def prompt(folder: Path, session: str = "one") -> None:
    """Real hook JSON, pointed at `folder`."""
    payload = json.loads((HOOKS / "user_prompt.json").read_text())
    run_prompt(json.dumps(payload | {"session_id": session, "cwd": str(folder)}))


def stop(folder: Path, session: str = "one", **more: object) -> Outcome:
    return run_stop(json.dumps({"session_id": session, "cwd": str(folder), **more}))


def reported(outcome: Outcome) -> set[str]:
    """Names of the files with a finding."""
    lines = [line for line in outcome.stderr.splitlines() if "PLR0913" in line]
    return {line.split(".py:")[0] for line in lines}
