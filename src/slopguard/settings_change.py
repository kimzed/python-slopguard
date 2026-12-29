"""Settings that became less strict than they were in an earlier commit, however that was done."""

import ast
from pathlib import Path

from slopguard import vcs
from slopguard.config import (
    SETTINGS_FILE,
    ConfigError,
    Settings,
    load_settings,
    out_of_range,
    parse_settings,
)
from slopguard.report import Finding
from slopguard.strictness import loosened

SHOWN_NAMES = 10


def settings_changes(project_dir: Path, base: str = "HEAD") -> list[Finding] | None:
    """None if the earlier settings were not valid, so there is nothing to compare with."""
    before = _settings_in(project_dir, base)
    if before is None:
        return None
    if before.file is None:
        return []  # the first set-up
    try:
        now = _settings_now(project_dir, before)
    except ConfigError as exc:
        file = SETTINGS_FILE if (project_dir / SETTINGS_FILE).exists() else before.file
        message = f"the settings cannot be used any more, so no check runs. {exc}"
        return [Finding(file, 1, "broken-settings", message)]
    moved = f" ({before.file} had it before)" if now.file != before.file else ""
    findings = [
        Finding(now.file or before.file, 1, "loosened-setting", f"{change}{moved}")
        for change in loosened(before.config, now.config)
    ]
    old, new = before.config["dead_code"], now.config["dead_code"]
    old_content = vcs.committed_content(project_dir, old["whitelist"], base)
    return findings + (_whitelisted(project_dir, old, new, old_content) if old["enabled"] else [])


def _settings_in(project_dir: Path, base: str) -> Settings | None:
    try:
        return parse_settings(lambda name: vcs.committed_file(project_dir, name, base))
    except ConfigError:
        return None  # no check could run with them


def _settings_now(project_dir: Path, before: Settings) -> Settings:
    """Raises ConfigError, but not for a number out of range if there was one before.

    No check ran then either, and the other settings can still be compared.
    """
    return load_settings(project_dir, any_number=bool(out_of_range(before.config)))


def _whitelisted(project_dir: Path, before: dict, now: dict, old_content: str) -> list[Finding]:
    """Dead code that the whitelist exempts now: more names in it, or another file."""
    file = now["whitelist"]
    if not (project_dir / file).is_file():
        return []
    if file == before["whitelist"] and not vcs.unignored_files(project_dir, [file]):
        return []  # git does not know the file, so there is never something to compare with
    old = _names(old_content)
    new = _names((project_dir / file).read_text(encoding="utf-8", errors="replace")) - old
    if not new:
        return []
    names = ", ".join(f"`{name}`" for name in sorted(new)[:SHOWN_NAMES])
    more = f" and {len(new) - SHOWN_NAMES} more" if len(new) > SHOWN_NAMES else ""
    message = f"the whitelist (`dead_code.whitelist`) now also exempts {names}{more}"
    return [Finding(file, 1, "loosened-setting", message)]


def _names(source: str) -> set[str]:
    """The names a whitelist uses, which vulture then takes for used in the project."""
    try:
        nodes = list(ast.walk(ast.parse(source)))
    except (SyntaxError, ValueError, RecursionError):
        return set()  # vulture cannot read it either
    names = {node.id for node in nodes if isinstance(node, ast.Name)}
    names |= {node.attr for node in nodes if isinstance(node, ast.Attribute)}
    names |= {node.name for node in nodes if isinstance(node, ast.alias)}
    return names - {"_"}
