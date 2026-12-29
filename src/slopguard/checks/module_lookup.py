"""Which of the project's modules an import finds, and which imports find a library instead."""

import ast
import codecs
import re
import sys
import warnings
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

HIDDEN = "_library_"  # no module is called this
# The first name of `import name...` and `from name...`, and all names of `import a, b`.
IMPORT_START = re.compile(r"(?:^|[;:])[ \t\f]*(?:from|import)[\s\\]+(\w+)", re.MULTILINE)
IMPORT_LIST = re.compile(r"(?:^|[;:])[ \t\f]*import\b([^\n;#]*,.*)", re.MULTILINE)


class SourceFile(NamedTuple):
    key: str  # identifies the module across versions of the project
    path: Path  # relative to the project


class AbsoluteImport(NamedTuple):
    module: str
    names: list[str]  # what `from module import ...` takes from it
    node: ast.ImportFrom | ast.alias


class Imports(NamedTuple):
    absolute: list[AbsoluteImport]
    level: int  # the most dots in a relative import


class Modules:
    """The project's modules, by dotted name."""

    def __init__(self, root: Path, files: dict[str, SourceFile]) -> None:
        self._root = root
        # src/app/a.py, imported as `app.a`, is also `src.app.a`: some projects import it so.
        by_path = {".".join(_module_path(file.path)): file for file in files.values()}
        self.files = by_path | files
        self._names = {file.key: name for name, file in files.items()}
        # Includes namespace packages, which have no file.
        self.importable = {parent for name in self.files for parent in [name, *_parents(name)]}
        self._imports: dict[str, Imports] = {}

    def parse(self, module: str) -> list[ast.stmt]:
        if module not in self.files:
            return []  # a namespace package
        return parse_source((self._root / self.files[module].path).read_bytes())

    def is_module(self, name: str) -> bool:
        return name in self.importable

    def has_init(self, module: str) -> bool:
        return self.files[module].path.name == "__init__.py"

    def find(self, name: str, importer: str, imported: list[str]) -> str | None:
        """The project module that `import name` finds in a module, or None if it is a library's.

        `imported` are the names that a `from name import ...` takes from it.
        """
        for found in self._namesakes(name, importer):
            folder = found.removesuffix(name)
            if self._imports_its_own_name(folder + name.split(".")[0]):
                continue
            # A script finds its neighbours, but a module of a package does not: `import celery`
            # in app/tasks.py is the library, even if there is an app/celery.py.
            if not folder or (
                not self._is_package(folder.removesuffix(".")) and self._mentions(found, imported)
            ):
                return found
        return None

    def hide_library_imports(self) -> bool:
        """Rename, in the files, the libraries that have the name of a project module nearby.

        If pyscn does not know a module, it takes one next to the importing file. Its report does
        not tell such an import from a real one, so it must not see it. True if there were any.
        """
        hidden = False
        for module in filter(self._may_import_library, self._names.values()):
            nodes = [
                imported.node
                for imported in self._imports_of(module).absolute
                if self._namesakes(imported.module, module)
                and self.find(imported.module, module, imported.names) is None
            ]
            if nodes:
                _hide(self._root / self.files[module].path, nodes)
                hidden = True
        return hidden

    def _may_import_library(self, module: str) -> bool:
        """Quick look at the text: parsing every file would take longer than pyscn itself."""
        text = (self._root / self.files[module].path).read_text(encoding="utf-8", errors="replace")
        listed = " ".join(IMPORT_LIST.findall(text))
        return any(
            self._imports_its_own_name(name)
            or any(f"{folder}.{name}" in self.importable for folder in _parents(module))
            for name in {*IMPORT_START.findall(text), *re.findall(r"\w+", listed)}
        )

    def _namesakes(self, name: str, importer: str) -> list[str]:
        """The project modules with this name: from the import root, or next to the importer."""
        is_standard = name.split(".")[0] in sys.stdlib_module_names
        folders = [] if is_standard else _parents(importer)
        names = [name, *(f"{folder}.{name}" for folder in folders)]
        return [found for found in names if found in self.importable]

    def _imports_its_own_name(self, module: str) -> bool:
        """Whether e.g. celery.py imports `celery`: then that name finds the library, not itself."""
        file = self.files.get(module)
        if file is None or file.path.name == "__init__.py":
            return False
        imports = self._imports_of(module).absolute
        return any(found.module.split(".")[0] == file.path.stem for found in imports)

    def _mentions(self, module: str, names: list[str]) -> bool:
        """Whether the module may define one of the names, so that importing it can succeed."""
        if (
            not names
            or "*" in names
            or any(f"{module}.{name}" in self.importable for name in names)
        ):
            return True
        nodes = [node for part in self.parse(module) for node in ast.walk(part)]
        fields = ("id", "name", "asname")
        found = {getattr(node, field, None) for node in nodes for field in fields}
        return not found.isdisjoint([*names, "*"])

    def _is_package(self, folder: str) -> bool:
        """Whether the folder has an `__init__.py`, or is imported as a package without one."""
        return folder in self.files or folder in self._imported_folders

    @cached_property
    def _imported_folders(self) -> set[str]:
        folders: set[str] = set()
        for module in self._names.values():
            imports = self._imports_of(module)
            folders.update(_parents(module)[: imports.level])
            for name, imported, _ in imports.absolute:
                targets = {name, *(f"{name}.{part}" for part in imported)} & self.files.keys()
                for target in targets:
                    folders.update(_parents(self._names[self.files[target].key]))
        return folders

    def _imports_of(self, module: str) -> Imports:
        """Its imports, also those inside functions."""
        if module not in self._imports:
            imports = Imports([], 0)
            for node in (node for part in self.parse(module) for node in ast.walk(part)):
                if isinstance(node, ast.Import):
                    imports.absolute.extend(AbsoluteImport(a.name, [], a) for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level:
                    imports = imports._replace(level=max(imports.level, node.level))
                elif isinstance(node, ast.ImportFrom):
                    names = [alias.name for alias in node.names]
                    imports.absolute.append(AbsoluteImport(node.module or "", names, node))
            self._imports[module] = imports
        return self._imports[module]


def parse_source(source: bytes | str) -> list[ast.stmt]:
    """The statements of a module; none if it is not valid Python."""
    try:
        with warnings.catch_warnings(action="ignore"):  # e.g. invalid escapes in a string
            return ast.parse(source).body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []  # the last three: null bytes, and expressions too long for the parser


def _hide(file: Path, nodes: list[ast.ImportFrom | ast.alias]) -> None:
    """Make these imports lead nowhere, keeping the lines of the file and the names they bind."""
    lines = file.read_bytes().removeprefix(codecs.BOM_UTF8).split(b"\n")
    # From the end, so that the positions of the others on the same line stay right.
    for node in sorted(nodes, key=lambda node: (node.lineno, node.col_offset), reverse=True):
        line = lines[node.lineno - 1]
        before, after = line[: node.col_offset], line[node.col_offset :]
        if isinstance(node, ast.alias):
            name = node.asname or node.name.split(".")[0]
            new = f"{HIDDEN} as {name}".encode()
            after = re.sub(rb"^[^\s,;#]+(\s+as\s+[^\s,;#]+)?", new, after)
        else:
            after = re.sub(rb"^from\s+\S+", f"from {HIDDEN}".encode(), after)
        lines[node.lineno - 1] = before + after
    file.write_bytes(b"\n".join(lines))


def _parents(module: str) -> list[str]:
    """`a.b` and `a` for `a.b.c`."""
    parts = module.split(".")
    return [".".join(parts[:end]) for end in range(len(parts) - 1, 0, -1)]


def _module_path(path: Path) -> tuple[str, ...]:
    return path.parent.parts if path.name == "__init__.py" else path.with_suffix("").parts
