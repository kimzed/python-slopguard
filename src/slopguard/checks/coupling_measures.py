"""The coupling numbers of a project: of its modules via pyscn, of its classes and functions."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable
from importlib.util import find_spec
from pathlib import Path
from typing import NamedTuple

from slopguard import vcs
from slopguard.checks.base import Context, MissingToolError, ToolError, is_excluded
from slopguard.checks.definition_usage import Definition, DefinitionId, Project
from slopguard.checks.module_lookup import Modules, SourceFile

# -P: pyscn runs in a copy of the project, whose modules must not shadow the standard library.
PYSCN = [sys.executable, "-P", "-m", "pyscn"]
PYSCN_MISSING = (
    "pyscn is not installed; it has no build for this platform"
    " (only macOS arm64, Linux x86_64/aarch64, and Windows x86_64)"
)
# Replaces pyscn's default excludes (tests, docs, migrations...), which an empty list does not:
# `paths` and `exclude` decide. Its location also stops pyscn's search for a project root.
PYSCN_CONFIG = '[analysis]\nexclude_patterns = ["<none>"]\n'
# Files by which pyscn recognizes the directory that imports are resolved from. Those of the
# project directory itself are left out: they would hide a root further down, like `api/src`.
ROOT_MARKERS = ("pyproject.toml", "setup.cfg", "setup.py", "requirements.txt")


class Module(NamedTuple):
    path: str  # relative to the project
    name: str  # dotted, as imported
    imports: frozenset[str]  # keys of the project modules it imports; their number is Ce
    importers: frozenset[str] = frozenset()  # and of those that import it; their number is Ca

    @property
    def instability(self) -> float:
        """0: only imported by others. 1: only imports others."""
        links = len(self.imports) + len(self.importers)
        return len(self.imports) / links if links else 0.0


# Modules by path without `.py` or `/__init__.py`, so that turning a module into a package
# does not make it a new module.
Graph = dict[str, Module]


class Measures(NamedTuple):
    modules: Graph
    definitions: dict[DefinitionId, Definition]


def measure(ctx: Context, *, before_change: bool = False) -> Measures:
    """Every coupling number, over a limit or not.

    Classes and functions are measured in the changed files, or in all if `ctx.changed` is None.
    """
    if find_spec("pyscn") is None:
        raise MissingToolError(PYSCN_MISSING)
    paths = scanned_paths(ctx)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        _copy_project(ctx.project_dir, root, paths)
        if before_change:
            _roll_back(ctx, root, paths)
        found, modules = _read_modules(root, paths)
        graph = _without_excluded(found, ctx.config["exclude"] + ctx.config["coupling"]["exclude"])
        measured = graph if ctx.changed is None else graph.keys() & set(map(_key, ctx.changed))
        return Measures(graph, _definitions(graph, measured, Project(modules)))


def scanned_paths(ctx: Context) -> list[str]:
    """The configured paths that exist inside the project, relative to it."""
    root = ctx.project_dir
    paths = [os.path.relpath(root / path, root) for path in ctx.config["coupling"]["paths"]]
    return [path for path in paths if (root / path).exists() and Path(path).parts[:1] != ("..",)]


def _copy_project(project_dir: Path, root: Path, paths: list[str]) -> None:
    (root / ".pyscn.toml").write_text(PYSCN_CONFIG, encoding="utf-8")
    for path in vcs.unignored_files(project_dir, paths):
        if path.endswith(".py"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(project_dir / path, root / path)
    parents = {parent for path in paths for parent in (Path(path), *Path(path).parents)} - {Path()}
    for marker in (parent / name for parent in parents for name in ROOT_MARKERS):
        if (project_dir / marker).is_file() and (root / marker.parent).is_dir():
            (root / marker).touch()


def _roll_back(ctx: Context, root: Path, paths: list[str]) -> None:
    """Turn the copy of the project into its state before the change."""
    for path in ctx.changed or []:
        if path.endswith(".py"):
            (root / path).unlink(missing_ok=True)
    for path in vcs.committed_files_changed(ctx.project_dir, paths, ctx.base):
        if path.endswith(".py"):
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            content = vcs.committed_content(ctx.project_dir, path, ctx.base)
            (root / path).write_text(content, encoding="utf-8")


def _read_modules(root: Path, paths: list[str]) -> tuple[Graph, Modules]:
    """The import graph of the copy, without imports of libraries named like a module in it."""
    graph = _analyze(root, paths)
    files = {module.name: SourceFile(key, Path(module.path)) for key, module in graph.items()}
    modules = Modules(root, files)
    if modules.hide_library_imports():
        graph = _analyze(root, paths)
    return graph, modules


def _analyze(root: Path, paths: list[str]) -> Graph:
    scanned = [path for path in paths if (root / path).exists()]
    if not any(root.rglob("*.py")):
        return {}  # pyscn fails when there is no Python file
    command = [*PYSCN, "analyze", "--select", "deps", "--json", "--output", "-", *scanned]
    result = subprocess.run(
        command, cwd=root, capture_output=True, text=True, encoding="utf-8", check=False
    )
    if result.returncode != 0:
        # The first line holds the actual error; the usage text follows.
        output = (result.stderr or result.stdout).strip().splitlines() or [""]
        raise ToolError(f"pyscn exited {result.returncode}: {output[0]}")
    return parse(result.stdout, root)


def parse(json_text: str, root: Path) -> Graph:
    """The import graph in a pyscn report.

    pyscn's own list of cycles is not used: it leaves out imports inside functions, so hiding
    an import there would hide the cycle.
    """
    metrics = json.loads(json_text)["system"]["dependency_analysis"]["module_metrics"] or {}
    paths = {
        name: Path(os.path.relpath(module["file_path"], root)).as_posix()
        for name, module in metrics.items()
    }
    return {
        _key(paths[name]): Module(
            paths[name],
            name,
            frozenset(_key(paths[dep]) for dep in module["direct_dependencies"] or []),
        )
        for name, module in metrics.items()
    }


def _key(path: str) -> str:
    return path.removesuffix(".py").removesuffix("/__init__")


def _without_excluded(graph: Graph, patterns: list[str]) -> Graph:
    """The graph without the excluded modules, and with the importers of each module."""
    kept = {key: mod for key, mod in graph.items() if not is_excluded(mod.path, patterns)}
    importers = defaultdict(set)
    for key, module in kept.items():
        for target in module.imports & kept.keys():
            importers[target].add(key)
    return {
        key: mod._replace(imports=mod.imports & kept.keys(), importers=frozenset(importers[key]))
        for key, mod in kept.items()
    }


def _definitions(
    graph: Graph, measured: Iterable[str], project: Project
) -> dict[DefinitionId, Definition]:
    """The classes and functions of the measured modules; uses of excluded modules are left out."""
    return {
        definition_id: definition._replace(
            outside=frozenset(used for used in definition.outside if used.module_key in graph)
        )
        for key in measured
        for definition_id, definition in project.definitions(graph[key].name).items()
    }
