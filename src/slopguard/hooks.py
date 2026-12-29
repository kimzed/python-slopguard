"""What Claude Code and CI run.

The hook at a new message notes where things stand. The one at Stop checks what is new since. In
CI, `check_branch` checks what a branch adds.
"""

import json
import os
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from slopguard.history import CannotCompareError, compare_with, fork_point, take_snapshot
from slopguard.report import format_report, format_settings
from slopguard.review import Review, review
from slopguard.turns import begin_turn, end_turn, turn_start
from slopguard.vcs import git_output

ALLOW = 0
BLOCK = 2
# Background tasks that do not write code. Any other kind may be an agent that commits.
NOT_AGENTS = {"shell", "monitor", "MCP task", "cloud session"}


PASSED = 0
FOUND_PROBLEMS = 1
CANNOT_CHECK = 2
MISSING_TOOL = "Install it, or set `enabled = false` for this check in the settings."


@dataclass
class Outcome:
    exit_code: int
    stderr: str
    stdout: str = ""


def run_prompt(stdin_text: str) -> None:
    """Silent whatever happens: output would reach Claude, and an error the user."""
    with suppress(Exception):
        payload = json.loads(stdin_text)
        begin_turn(_project_dir(payload), payload["session_id"])


def run_stop(stdin_text: str) -> Outcome:
    payload = json.loads(stdin_text or "{}")
    project_dir, session = _project_dir(payload), payload.get("session_id", "")
    now = take_snapshot(project_dir)
    start = turn_start(project_dir, session)
    reports, warnings = [], []
    for checkout in _checkouts(project_dir, payload):
        found = review(checkout, compare_with(checkout, start) if start else "HEAD")
        report = _report(found)
        if report and checkout != project_dir:
            report = f"slopguard: in the worktree {checkout}:\n{report}"
        reports += [report] if report else []
        skipped = [f"{failure} (not blocking)" for failure in found.failures]
        warnings += [f"slopguard: {text}" for text in found.notes + found.missing + skipped]
    if reports and not payload.get("stop_hook_active"):
        return Outcome(BLOCK, "\n".join([*warnings, *reports]))
    tasks = payload.get("background_tasks") or []
    still_working = any(task.get("type") not in NOT_AGENTS for task in tasks)
    with suppress(OSError):
        end_turn(project_dir, session, now, still_working=still_working)
    # One fix attempt was already made; do not trap Claude in a loop.
    note = ["slopguard: still failing after one attempt, not blocking again."] if reports else []
    return Outcome(ALLOW, "\n".join([*warnings, *note, *reports]))


def check_branch(project_dir: Path, ref: str) -> Outcome:
    try:
        base = fork_point(project_dir, ref)
    except CannotCompareError as exc:
        return Outcome(CANNOT_CHECK, f"slopguard: cannot check: {exc}")
    found = review(project_dir, base, at_stop=False)
    notes = list(found.notes)
    if not found.compared:
        notes.append(f"the settings in {ref} are not valid, so they were not compared")
    unchecked = found.failures + [f"{text}. {MISSING_TOOL}" for text in found.missing]
    notes += [f"cannot check everything: {text}" for text in unchecked]
    stderr = "\n".join(f"slopguard: {text}" for text in notes)
    reports = [format_settings(found.settings, ref)] if found.settings else []
    reports += [format_report(found.code, found.config, "merge")] if found.code else []
    if reports:
        return Outcome(FOUND_PROBLEMS, stderr, "\n".join(reports))
    if unchecked:
        return Outcome(CANNOT_CHECK, stderr)
    count = len(found.changed or [])
    where = f"compared with {ref} at {base[:7]}"
    passed = f"slopguard: no problems. {count} Python file(s) changed, {where}."
    return Outcome(PASSED, stderr, passed)


def _report(found: Review) -> str:
    reports = [format_settings(found.settings)] if found.settings else []
    reports += [format_report(found.code, found.config)] if found.code else []
    return "\n".join(reports)


def _project_dir(payload: dict) -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or payload.get("cwd") or ".")


def _checkouts(project_dir: Path, payload: dict) -> list[Path]:
    """The project, also in the worktree that Claude works in if it went to another one."""
    cwd = Path(payload.get("cwd") or project_dir)
    if not cwd.is_dir():
        return [project_dir]
    tops = [git_output(path, "rev-parse", "--show-toplevel") for path in (project_dir, cwd)]
    folders = [
        (path / git_output(path, "rev-parse", "--git-common-dir")).resolve()
        for path in (project_dir, cwd)
    ]
    if not all(tops) or tops[0] == tops[1] or folders[0] != folders[1]:
        return [project_dir]
    other = Path(tops[1]) / git_output(project_dir, "rev-parse", "--show-prefix")
    return [project_dir, other] if other.is_dir() else [project_dir]
