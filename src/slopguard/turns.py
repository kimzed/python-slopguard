"""Where each turn of a Claude session started, kept in the .git folder.

A starting point only moves on when a turn has ended and was checked. Claude Code gives no sign
of an interrupted turn, and also runs the hook for messages the user did not type.
"""

import json
import os
import re
import time
from pathlib import Path

from slopguard.history import Snapshot, take_snapshot
from slopguard.vcs import git_output

DAYS_KEPT = 30


def begin_turn(project_dir: Path, session: str) -> None:
    file = _state_file(project_dir, session)
    if file and not _is_open(file):
        file.parent.mkdir(exist_ok=True)
        _remove_old(file.parent)
        _write(file, take_snapshot(project_dir), is_open=True)


def turn_start(project_dir: Path, session: str) -> Snapshot | None:
    """None if nothing was noted, as in projects that only have the Stop hook."""
    file = _state_file(project_dir, session)
    state = _read(file) if file else {}
    return Snapshot(*state["snapshot"]) if state else None


def end_turn(project_dir: Path, session: str, now: Snapshot, *, still_working: bool) -> None:
    """All until `now` was checked. If agents are `still_working`, what they do next is not."""
    file = _state_file(project_dir, session)
    if file and file.is_file():
        _write(file, now, is_open=still_working)


def _state_file(project_dir: Path, session: str) -> Path | None:
    folder = git_output(project_dir, "rev-parse", "--git-common-dir")
    name = re.sub(r"[^\w-]", "_", session) or "unknown"
    return project_dir / folder / "slopguard" / f"{name}.json" if folder else None


def _is_open(file: Path) -> bool:
    return bool(_read(file).get("is_open"))


def _read(file: Path) -> dict:
    try:
        state = json.loads(file.read_text(encoding="utf-8"))
        Snapshot(*state["snapshot"])
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return state


def _write(file: Path, snapshot: Snapshot, *, is_open: bool) -> None:
    new = file.with_suffix(f".{os.getpid()}")
    new.write_text(json.dumps({"is_open": is_open, "snapshot": snapshot}), encoding="utf-8")
    new.replace(file)


def _remove_old(folder: Path) -> None:
    oldest = time.time() - DAYS_KEPT * 24 * 3600
    for file in folder.iterdir():
        if file.stat().st_mtime < oldest:
            file.unlink(missing_ok=True)
