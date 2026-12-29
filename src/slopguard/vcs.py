"""Changed files and earlier content, via git.

All paths are relative to the project directory, which can be a subdirectory of the repo. `base`
is the commit, or tree, that the project is compared with.
"""

import subprocess
from pathlib import Path


def changed_files(project_dir: Path, base: str = "HEAD") -> list[str] | None:
    """Paths of files that differ from `base` or are untracked, and still exist.

    Returns None when `project_dir` is not inside a git work tree.
    """
    if git_output(project_dir, "rev-parse", "--is-inside-work-tree") != "true":
        return None
    options = ["--relative", "--name-only", "-z", "--no-renames"]
    tracked = git(project_dir, "diff", *options, base, "--", ".")
    if tracked.returncode != 0:  # no commit yet
        tracked = git(project_dir, "diff", *options, empty_tree(project_dir), "--", ".")
    untracked = git(project_dir, "ls-files", "-z", "--others", "--exclude-standard")
    paths = dict.fromkeys((tracked.stdout + untracked.stdout).split("\0"))
    return [path for path in paths if path and (project_dir / path).is_file()]


def committed_content(project_dir: Path, path: str, base: str = "HEAD") -> str:
    """Content of `path` in `base`, or "" if it is not there."""
    return committed_file(project_dir, path, base) or ""


def committed_file(project_dir: Path, path: str, base: str = "HEAD") -> str | None:
    """Content of `path` in `base`, or None if it is not there."""
    result = git(project_dir, "show", f"{base}:./{path}")
    return result.stdout if result.returncode == 0 else None


def unignored_files(project_dir: Path, paths: list[str]) -> set[str]:
    """Paths of existing files under `paths`, tracked or not, that git does not ignore."""
    result = git(
        project_dir, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *paths
    )
    return {path for path in result.stdout.split("\0") if path and (project_dir / path).is_file()}


def committed_files_changed(project_dir: Path, paths: list[str], base: str = "HEAD") -> list[str]:
    """Paths of files in `base`, under `paths`, that were modified or deleted since."""
    options = ["--relative", "--name-only", "-z", "--no-renames", "--diff-filter=a"]
    result = git(project_dir, "diff", *options, base, "--", *paths)
    return [path for path in result.stdout.split("\0") if path]


def empty_tree(project_dir: Path) -> str:
    """What there was before the first commit."""
    return git(project_dir, "hash-object", "-t", "tree", "--stdin").stdout.strip()


def git_output(project_dir: Path, *args: str) -> str:
    """The output, without the line end; empty if git fails."""
    result = git(project_dir, *args)
    return result.stdout.removesuffix("\n") if result.returncode == 0 else ""


def git(project_dir: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=project_dir,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
