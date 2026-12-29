"""The interface every check implements."""

from collections import Counter
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from slopguard.report import Finding

# A violation is identified by its rule and a text that survives line shifts between the
# earlier and current versions of a file: the flagged line, or the name of the place.
Key = tuple[str, str]


class ToolError(Exception):
    """An external tool failed; never reported to Claude as a finding."""


class MissingToolError(ToolError):
    """An external tool is not installed."""


@dataclass(frozen=True)
class Context:
    project_dir: Path
    config: dict[str, Any]
    # Paths of changed files, relative to the project, or None outside a git repo.
    changed: list[str] | None
    base: str = "HEAD"  # the commit, or tree, that they are compared with


class Results(NamedTuple):
    findings: list[Finding]
    missing: list[str]  # tools that are not installed, if the user wants to know
    failures: list[str]  # tools that did not work


class Check(Protocol):
    name: str

    def run(self, ctx: Context) -> list[Finding]: ...


def run_checks(checks: list[Check], ctx: Context) -> Results:
    results = Results([], [], [])
    for check in checks:
        try:
            results.findings.extend(check.run(ctx))
        except MissingToolError as exc:
            policy = ctx.config["on_missing_tool"]
            if policy == "error":
                results.findings.append(Finding("-", 0, "missing-tool", str(exc)))
            elif policy == "warn":
                results.missing.append(f"{check.name} skipped: {exc}")
        except ToolError as exc:
            results.failures.append(f"{check.name} failed: {exc}")
    return results


def is_excluded(path: str, patterns: list[str]) -> bool:
    return any(fnmatch(path, pattern) for pattern in patterns)


def edit_targets(ctx: Context) -> list[str]:
    """Changed Python files subject to the `[edit]` limits."""
    return changed_targets(ctx, "edit")


def changed_targets(ctx: Context, section: str) -> list[str]:
    """Changed Python files that a section of the config does not exclude."""
    patterns = ctx.config["exclude"] + ctx.config[section]["exclude"]
    return [
        path
        for path in ctx.changed or []
        if path.endswith(".py") and not is_excluded(path, patterns)
    ]


def new_only(after: list[tuple[Finding, Key]], before: list[tuple[Finding, Key]]) -> list[Finding]:
    """Findings in `after` that were not already present in `before`."""
    remaining = Counter(key for _, key in before)
    new = []
    for finding, key in after:
        if remaining[key]:
            remaining[key] -= 1
        else:
            new.append(finding)
    return new
