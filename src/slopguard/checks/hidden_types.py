"""Types that hide what is inside, like a plain `pandas.DataFrame`, where others read them."""

import ast
from collections.abc import Iterable

from slopguard.checks.annotation_reader import type_problems
from slopguard.checks.base import Context, Key, changed_targets, new_only
from slopguard.checks.name_lookup import Names
from slopguard.checks.project_files import both_versions, module_name
from slopguard.report import Finding


class HiddenTypes:
    name = "types"

    def run(self, ctx: Context) -> list[Finding]:
        paths = changed_targets(ctx, "types")
        versions = both_versions(ctx) if paths else ()
        types = ctx.config["types"]
        return [found for path in paths for found in _reported(path, versions, types)]


def _reported(path: str, versions: Iterable[Names], types: dict) -> list[Finding]:
    now, before = versions
    after = _violations(path, now, types)
    if types["existing_violations"] == "block":
        return [finding for finding, _ in after]
    return new_only(after, _violations(path, before, types))


def _violations(path: str, names: Names, types: dict) -> list[tuple[Finding, Key]]:
    """Known by their place and type, so that other changes to a signature do not renew them."""
    results = []
    for place, problem in type_problems(names, module_name(path), types):
        source = f" (`{ast.unparse(place.type)}`)" if place.type else ""
        message = f"{place.label}{source} {problem.message}"
        finding = Finding(path, place.line, problem.code, message)
        results.append((finding, (problem.code, f"{place.label} {problem.type}")))
    return results
