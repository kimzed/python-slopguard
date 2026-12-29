"""All that is wrong with a project compared with an earlier state: the settings and the code."""

from pathlib import Path
from typing import NamedTuple

from slopguard import vcs
from slopguard.checks.registry import run_enabled_checks
from slopguard.config import ConfigError, load_settings
from slopguard.report import Finding
from slopguard.settings_change import settings_changes


class Review(NamedTuple):
    settings: list[Finding]  # what became less strict
    code: list[Finding]
    notes: list[str]
    missing: list[str]  # checks that were skipped, because a tool is not installed
    failures: list[str]  # why something else could not be checked
    changed: list[str] | None  # the changed Python files; None outside git
    config: dict  # empty if it cannot be used
    compared: bool  # whether the earlier settings could be compared with these


def review(project_dir: Path, base: str = "HEAD", *, at_stop: bool = True) -> Review:
    settings = settings_changes(project_dir, base)
    nothing = Review(
        settings=settings or [],
        code=[],
        notes=[],
        missing=[],
        failures=[],
        changed=[],
        config={},
        compared=settings is not None,
    )
    try:
        config, _, note = load_settings(project_dir, at_stop=at_stop)
    except ConfigError as exc:
        return nothing._replace(failures=[f"config error, checks skipped: {exc}"])
    notes = [note] if note else []
    files = vcs.changed_files(project_dir, base)
    changed = None if files is None else [path for path in files if path.endswith(".py")]
    if changed == []:
        return nothing._replace(notes=notes, config=config)
    if files is None:
        notes.append("not a git repo, limits on changed files and coupling were skipped")
    code, missing, failures = run_enabled_checks(project_dir, config, files, base)
    return nothing._replace(
        code=code, notes=notes, missing=missing, failures=failures, changed=changed, config=config
    )
