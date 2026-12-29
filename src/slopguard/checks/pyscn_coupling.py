"""New coupling inside the project: between its modules, and of its classes and functions."""

from collections import deque

from slopguard import vcs
from slopguard.checks.base import Context
from slopguard.checks.coupling_measures import Graph, Measures, measure, scanned_paths
from slopguard.checks.definition_usage import DefinitionId
from slopguard.report import Finding

MODULE_IMPORTS_HINT = (
    "Give the module one responsibility and move the rest, with its imports, to where it belongs."
)
CYCLE_HINT = (
    "Move what both sides need into a module that imports neither, or pass it in as an argument."
)
UNSTABLE_IMPORT_HINT = (
    "Move what this module needs into a module that itself imports little, or turn the dependency"
    " around: let the less stable module import this one, or pass the object in as an argument."
)
IMPORTERS_HINT = (
    "Changing a module that many import affects them all. Split it by responsibility, so that each"
    " module imports only the part it uses."
)
DEPENDENCIES_HINT = (
    "Split it by responsibility, or let it use fewer, higher-level classes and functions."
    " Do not merge definitions or move them into this file to lower the count."
)
NO_HIDING = (
    "Do not hide the import (inside a function, with importlib) and do not merge files:"
    " the coupling would remain."
)


class Coupling:
    name = "coupling"

    def run(self, ctx: Context) -> list[Finding]:
        paths = scanned_paths(ctx)
        files = vcs.unignored_files(ctx.project_dir, paths) if paths else set()
        # Outside a git repo nothing is "changed": there is no baseline to compare with.
        if not any(path.endswith(".py") and path in files for path in ctx.changed or []):
            return []
        allow = ctx.config["coupling"]["existing_violations"] == "allow"
        return report(measure(ctx), measure(ctx, before_change=True) if allow else None, ctx)


def report(after: Measures, before: Measures | None, ctx: Context) -> list[Finding]:
    """What is worse than `before`, or without it every problem that involves a changed file."""
    cfg = ctx.config["coupling"]
    changed_paths = set(ctx.changed or [])
    changed = {key for key, module in after.modules.items() if module.path in changed_paths}
    modules = (after.modules, before.modules if before else None, changed)
    findings = _too_many_imports(*modules, cfg["max_module_imports"])
    if cfg["forbid_import_cycles"]:
        findings += _import_cycles(*modules)
    if cfg["forbid_unstable_imports"]:
        findings += _unstable_imports(*modules, cfg["unstable_import_tolerance"])
    findings += _too_many_importers(*modules, cfg["max_module_importers"])
    return findings + _too_many_dependencies(after, before, cfg["max_dependencies"])


def _worse(new: int, old: int, limit: int) -> bool:
    """Whether a number is over its limit and higher than before the change; 0 is no limit."""
    return limit > 0 and new > max(limit, old)


def _too_many_imports(
    after: Graph, before: Graph | None, changed: set[str], limit: int
) -> list[Finding]:
    findings = []
    for key in sorted(changed):
        imports = after[key].imports
        old = _imports(before, key)
        if not _worse(len(imports), len(old), limit):
            continue
        message = (
            f"module imports {len(imports)} of the project's own modules (> {limit}):"
            f" {_names(after, imports)}.{_added(before, _names(after, imports - old))}"
            f" {MODULE_IMPORTS_HINT} {NO_HIDING}"
        )
        findings.append(Finding(after[key].path, 1, "module-imports", message))
    return findings


def _import_cycles(after: Graph, before: Graph | None, changed: set[str]) -> list[Finding]:
    """One finding per cycle that needs an import that was not there before.

    Without `before`, the shortest cycle through each import of a changed file.
    """
    cycles: dict[frozenset[str], Finding] = {}
    for key, target in _imports_to_check(after, before, changed if before is None else {*after}):
        chain = _shortest_chain(after, target, key)
        if frozenset(chain) in cycles or changed.isdisjoint(chain):
            continue  # also when the chain is empty: this import closes no cycle
        path = " -> ".join(after[link].name for link in [key, *chain])
        message = f"{_new(before)}import cycle: {path}. {CYCLE_HINT} {NO_HIDING}"
        cycles[frozenset(chain)] = Finding(after[key].path, 1, "import-cycle", message)
    return list(cycles.values())


def _imports_to_check(
    after: Graph, before: Graph | None, modules: set[str]
) -> list[tuple[str, str]]:
    """(importing, imported) for the imports in these modules that are new, or for all."""
    return [
        (key, target)
        for key in sorted(modules)
        for target in sorted(after[key].imports - _imports(before, key))
    ]


def _unstable_imports(
    after: Graph, before: Graph | None, changed: set[str], tolerance: float
) -> list[Finding]:
    allowed = f" + {tolerance:g} tolerated" if tolerance else ""
    findings = []
    for key, target in _imports_to_check(after, before, changed):
        module, imported = after[key], after[target]
        # Rounded, because 0.8 - 0.7 is a little more than 0.1 in floating point.
        if round(imported.instability - module.instability, 9) <= tolerance:
            continue
        message = (
            f"{_new(before)}import of {imported.name}, which is less stable than this module: instability"
            f" {imported.instability:.2f} > {module.instability:.2f}{allowed} (the share of imports among"
            " a module's imports and importers, counting only the project's own modules)."
            f" {UNSTABLE_IMPORT_HINT} {NO_HIDING}"
        )
        findings.append(Finding(module.path, 1, "unstable-import", message))
    return findings


def _too_many_importers(
    after: Graph, before: Graph | None, changed: set[str], limit: int
) -> list[Finding]:
    """One finding per import, in the importing file: for a new import that is the change.

    Without `before`, a changed module with too many importers is reported itself instead.
    """
    reported = changed if before is None else set()
    findings = []
    for key in sorted(reported):
        count = len(after[key].importers)
        if _worse(count, 0, limit):
            message = f"{count} of the project's modules import this one (> {limit})."
            findings.append(_importers_finding(after[key].path, message))
    for key, target in _imports_to_check(after, before, changed):
        count = len(after[target].importers)
        old = len(before[target].importers) if before and target in before else 0
        if target not in reported and _worse(count, old, limit):
            message = (
                f"{_new(before)}import of {after[target].name}, which {count} of the project's"
                f" modules now import (> {limit})."
            )
            findings.append(_importers_finding(after[key].path, message))
    return findings


def _importers_finding(path: str, message: str) -> Finding:
    return Finding(path, 1, "module-importers", f"{message} {IMPORTERS_HINT} {NO_HIDING}")


def _too_many_dependencies(after: Measures, before: Measures | None, limit: int) -> list[Finding]:
    findings = []
    known = before.definitions if before else {}
    for key, definition in sorted(after.definitions.items()):
        used = definition.outside
        old = known[key].outside if key in known else frozenset()
        if not _worse(len(used), len(old), limit):
            continue
        message = (
            f"`{key.name}` uses {len(used)} classes and functions from the project's other files"
            f" (> {limit}): {_full_names(after, used)}."
            f"{_added(before, _full_names(after, used - old))} {DEPENDENCIES_HINT}"
        )
        path = after.modules[key.module_key].path
        findings.append(Finding(path, definition.line, "dependencies", message))
    return findings


def _new(before: Graph | None) -> str:
    return "" if before is None else "new "


def _added(before: Graph | Measures | None, names: str) -> str:
    return "" if before is None else f" Added by this change: {names}."


def _full_names(measures: Measures, ids: frozenset[DefinitionId]) -> str:
    return ", ".join(sorted(f"{measures.modules[key].name}.{name}" for key, name in ids))


def _shortest_chain(graph: Graph, start: str, goal: str) -> list[str]:
    """Modules from `start` to `goal`, each importing the next; empty if there is no such chain."""
    chains = deque([[start]])
    seen = {start}
    while chains:
        chain = chains.popleft()
        if chain[-1] == goal:
            return chain
        unseen = sorted(graph[chain[-1]].imports - seen)
        seen.update(unseen)
        chains.extend([*chain, key] for key in unseen)
    return []


def _imports(graph: Graph | None, key: str) -> frozenset[str]:
    return graph[key].imports if graph and key in graph else frozenset()


def _names(graph: Graph, keys: frozenset[str]) -> str:
    return ", ".join(sorted(graph[key].name for key in keys))
