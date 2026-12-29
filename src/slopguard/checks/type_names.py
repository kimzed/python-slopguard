"""Whether a type is one of a list of full names."""

from collections.abc import Iterable
from fnmatch import fnmatchcase

from slopguard.checks.module_lookup import HIDDEN
from slopguard.checks.name_lookup import Names, Ref


class TypeNames:
    """Full import names, as in the config; `importer` is the module that is being checked."""

    def __init__(self, listed: Iterable[str], names: Names, importer: str) -> None:
        self._listed = {name: _definition(name, names, importer) for name in listed}

    def match(self, ref: Ref) -> str | None:
        """The listed name of a type; the longest if there are several."""
        full = ".".join([ref.module, *ref.attributes]).removeprefix(f"{HIDDEN}.")
        parts = full.split(".")
        # A module of the project is named by its path: `src.app.a` is imported as `app.a`.
        starts = 1 if ref.is_library else len(parts)
        candidates = [parts[start:] for start in range(starts)]
        found = [
            name
            for name, definition in self._listed.items()
            if (definition == ref if definition else any(covers(name, c) for c in candidates))
        ]
        return max(found, key=len, default=None)


def _definition(name: str, names: Names, importer: str) -> Ref | None:
    """Where the project defines it, if it does."""
    module, _, attribute = name.rpartition(".")
    if not module:
        return None
    found = names.follow(Ref(names.module(module, importer, [attribute]), (attribute,)))
    return None if found and found.is_library else found


def covers(listed: str, parts: list[str]) -> bool:
    """Whether they are the same, or the second is the same name from deeper in the package."""
    *package, name = _public(listed.split("."))
    *module, attribute = _public(parts)
    is_inside = module[: len(package)] == package if package else not module
    return is_inside and fnmatchcase(attribute, name)


def _public(parts: list[str]) -> list[str]:
    """`numpy._typing` holds what `numpy.typing` gives, `typing_extensions` what `typing` does."""
    first, *others = [part.lstrip("_") for part in parts]
    if first == "builtins":
        return others
    return ["typing" if first == "typing_extensions" else first, *others]
