"""The modules of the project as files, now or before the change, looked up when needed."""

import ast
import sys
from collections.abc import Callable
from pathlib import Path

from slopguard import vcs
from slopguard.checks.base import Context
from slopguard.checks.module_lookup import parse_source
from slopguard.checks.name_lookup import Names


class ProjectFiles:
    """Modules are named by their path in the project: src/app/a.py is `src.app.a`."""

    def __init__(self, project_dir: Path, read: Callable[[str], str | None]) -> None:
        self._root = project_dir
        self._read = read  # gives None for a file that does not exist
        self._sources: dict[str, str | None] = {}

    def parse(self, module: str) -> list[ast.stmt]:
        return parse_source((self._source(module) or "").removeprefix("\ufeff"))

    def find(self, name: str, importer: str, imported: list[str]) -> str | None:
        """The project module that `import name` finds in a module, or None if it is a library's.

        `imported` are the names that a `from name import ...` takes from it.
        """
        if name.split(".")[0] in sys.stdlib_module_names:
            return None
        found = (f"{folder}{name}" for folder in self._import_roots(importer))
        return next(
            (
                module
                for module in found
                # A torch.py that imports `torch` means the library.
                if module != importer
                # A folder without `__init__.py` is no proof: it can have the name of a library.
                and any(self._exists(file) for file in [module, *_inside(module, imported)])
            ),
            None,
        )

    def is_module(self, name: str) -> bool:
        return self._exists(name) or (self._root / _path(name)).is_dir()

    def has_init(self, module: str) -> bool:
        return self._file(f"{_path(module)}/__init__.py") is not None

    def _import_roots(self, importer: str) -> list[str]:
        """The folders that imports may start from: around the importing file, but not a package."""
        parts = importer.split(".")
        folders = [
            "".join(f"{part}." for part in parts[:end]) for end in range(len(parts) - 1, -1, -1)
        ]
        roots = [folder for folder in folders if not self.has_init(folder)]
        return [root for folder in roots for root in (folder, f"{folder}src.")]

    def _exists(self, module: str) -> bool:
        return self._source(module) is not None

    def _source(self, module: str) -> str | None:
        source = self._file(f"{_path(module)}/__init__.py")
        return self._file(f"{_path(module)}.py") if source is None else source

    def _file(self, path: str) -> str | None:
        path = path.lstrip("/")
        if path not in self._sources:
            self._sources[path] = self._read(path)
        return self._sources[path]


def both_versions(ctx: Context) -> tuple[Names, Names]:
    """The names in the project now and before the change."""
    readers = _read_now(ctx.project_dir), _read_before(ctx)
    now, before = (Names(ProjectFiles(ctx.project_dir, read)) for read in readers)
    return now, before


def _read_now(project_dir: Path) -> Callable[[str], str | None]:
    def read(path: str) -> str | None:
        file = project_dir / path
        return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None

    return read


def _read_before(ctx: Context) -> Callable[[str], str | None]:
    read_now = _read_now(ctx.project_dir)
    changed = set(vcs.committed_files_changed(ctx.project_dir, ["."], ctx.base))
    new = set(ctx.changed or []) - changed

    def read(path: str) -> str | None:
        if path in changed:
            return vcs.committed_content(ctx.project_dir, path, ctx.base)
        return None if path in new else read_now(path)

    return read


def module_name(path: str) -> str:
    # A dot in the name of a folder (`.github/`) would split the name; no import contains "\0".
    parts = path.removesuffix(".py").removesuffix("/__init__").split("/")
    return ".".join(part.replace(".", "\0") for part in parts)


def _path(module: str) -> str:
    return module.strip(".").replace(".", "/").replace("\0", ".")


def _inside(module: str, names: list[str]) -> list[str]:
    return [f"{module}.{name}" for name in names]
