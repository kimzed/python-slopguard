"""Where a name leads: through imports and re-exports, to a definition or into a library."""

import ast
import builtins
from collections.abc import Iterable, Iterator
from typing import NamedTuple, Protocol

from slopguard.checks.module_lookup import HIDDEN

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DEFINITIONS = (*FUNCTIONS, ast.ClassDef)
TYPE_ALIAS = getattr(ast, "TypeAlias", ())  # the `type X = ...` statement, Python 3.12+


class ModuleFinder(Protocol):
    """The modules of a project, by dotted name."""

    def parse(self, module: str) -> list[ast.stmt]: ...

    def find(self, name: str, importer: str, imported: list[str]) -> str | None: ...

    def is_module(self, name: str) -> bool: ...

    def has_init(self, module: str) -> bool: ...


class Ref(NamedTuple):
    """`module.attributes[0].attributes[1]...`. The module of a library starts with HIDDEN."""

    module: str
    attributes: tuple[str, ...]

    @property
    def is_library(self) -> bool:
        return self.module.startswith(f"{HIDDEN}.")


class ModuleNames(NamedTuple):
    definitions: dict[str, list[ast.stmt]]  # several nodes for overloads and if/else variants
    imports: dict[str, Ref]
    star_imports: list[str]
    variables: dict[str, ast.expr]  # with the first value they get


class Names:
    """The names of each module; a module is read when it is first needed."""

    def __init__(self, modules: ModuleFinder) -> None:
        self._modules = modules
        self._names: dict[str, ModuleNames] = {}

    def of(self, module: str) -> ModuleNames:
        if module not in self._names:
            self._names[module] = self._read(module)
        return self._names[module]

    def body(self, module: str) -> list[ast.stmt]:
        return self._modules.parse(module)

    def definition(self, ref: Ref) -> list[ast.stmt]:
        """The top-level class or function that a followed reference is, or is inside of."""
        return [] if ref.is_library else self.of(ref.module).definitions.get(ref.attributes[0], [])

    def follow(self, ref: Ref, seen: set[Ref] | None = None) -> Ref | None:
        """The definition, variable or library name that a reference leads to."""
        module, attributes = ref
        if not attributes or ref.is_library:
            return ref if attributes else None
        seen = set() if seen is None else seen
        found = self._follow_bound(ref, seen)
        submodule = f"{module}.{attributes[0]}"
        if found is None and self._modules.is_module(submodule):
            return self.follow(Ref(submodule, attributes[1:]), seen)
        is_variable = attributes[0] in self.of(module).variables
        return ref if found is None and is_variable else found

    def _follow_bound(self, ref: Ref, seen: set[Ref]) -> Ref | None:
        """Follow a name that the module defines or imports."""
        (name, *rest), names = ref.attributes, self.of(ref.module)
        step = Ref(ref.module, (name,))
        if step in seen:
            return None  # an import of itself, e.g. `from . import name`: a submodule
        seen.add(step)
        if name in names.definitions:
            return ref
        if name in names.imports:
            target = names.imports[name]
            return self.follow(Ref(target.module, (*target.attributes, *rest)), seen)
        return self._follow_stars(ref, seen)

    def _follow_stars(self, ref: Ref, seen: set[Ref]) -> Ref | None:
        """What `import *` gives by this name; what it takes from a library cannot be known."""
        stars = [Ref(module, ref.attributes) for module in self.of(ref.module).star_imports]
        found = [self.follow(star, seen) for star in stars if not star.is_library]
        # A variable last: it may be a private one, which does not hide a submodule.
        is_submodule = self._modules.is_module(f"{ref.module}.{ref.attributes[0]}")
        variables = [] if is_submodule else [other for other in found if other]
        sure = [other for other in found if other and (other.is_library or self.definition(other))]
        return next(iter(sure + variables), None)

    def trail(self, node: ast.expr | None, module: str) -> list[Ref]:
        """What a type name in a module stands for, step by step: `Table`, `pandas.DataFrame`.

        Empty for what is not a name, and for unknown names.
        """
        steps: list[Ref] = []
        found = self._follow_or_builtin(Ref(module, name_chain(node)))
        while found and found not in steps:
            steps.append(found)
            chain = name_chain(self.value(found))
            found = self._follow_or_builtin(Ref(found.module, chain))
        return steps

    def value(self, ref: Ref) -> ast.expr | None:
        """What a followed reference was assigned, if it is a variable."""
        if ref.is_library or self.definition(ref) or len(ref.attributes) > 1:
            return None
        value = self.of(ref.module).variables.get(ref.attributes[0])
        return value and unquoted(value)

    def _follow_or_builtin(self, ref: Ref) -> Ref | None:
        found = self.follow(ref)
        if found is None and len(ref.attributes) == 1 and hasattr(builtins, ref.attributes[0]):
            return Ref(f"{HIDDEN}.builtins", ref.attributes)
        return found

    def imported(self, node: ast.Import | ast.ImportFrom, module: str) -> dict[str, Ref]:
        """The names an import statement binds."""
        if isinstance(node, ast.ImportFrom):
            source = self._import_source(node, module)
            return {alias.asname or alias.name: Ref(source, (alias.name,)) for alias in node.names}
        found = {}
        for alias in node.names:
            target = self.module(alias.name, module, [])
            if alias.asname:
                found[alias.asname] = Ref(target, ())
            else:  # `import a.b` binds `a`
                top = alias.name.split(".")[0]
                found[top] = Ref(target.removesuffix(alias.name.removeprefix(top)), ())
        return found

    def module(self, name: str, importer: str, imported: list[str]) -> str:
        """The module that an absolute import finds."""
        return self._modules.find(name, importer, imported) or f"{HIDDEN}.{name}"

    def _import_source(self, node: ast.ImportFrom, module: str) -> str:
        if not node.level:
            return self.module(node.module or "", module, [alias.name for alias in node.names])
        packages = module.split(".") if self._modules.has_init(module) else module.split(".")[:-1]
        base = packages[: len(packages) - node.level + 1]
        return ".".join([*base, *filter(None, [node.module])])

    def _read(self, module: str) -> ModuleNames:
        names = ModuleNames({}, {}, [], {})
        for node in same_scope(self._modules.parse(module)):
            if isinstance(node, DEFINITIONS):
                names.definitions.setdefault(node.name, []).append(node)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                imported = self.imported(node, module)
                star = imported.pop("*", None)
                names.star_imports.extend([star.module] if star else [])
                names.imports.update(imported)
            else:
                name, value = assignment(node)
                if value is not None:
                    names.variables.setdefault(name, value)
        return names


def assignment(node: ast.AST) -> tuple[str, ast.expr | None]:
    """The name and value of `name = value` in all its forms; no value for anything else."""
    target = None
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
    elif isinstance(node, ast.AnnAssign):
        target = node.target
    elif isinstance(node, TYPE_ALIAS):
        target = node.name
    return (target.id, node.value) if isinstance(target, ast.Name) else ("", None)


def same_scope(nodes: Iterable[ast.AST]) -> Iterator[ast.AST]:
    """The nodes and all that is inside them, except the inside of nested scopes."""
    stack = list(nodes)[::-1]
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, ast.comprehension):
            stack += [*node.ifs, node.iter]  # the target is local to the comprehension
        elif not isinstance(node, (*DEFINITIONS, ast.Lambda)):
            stack += list(ast.iter_child_nodes(node))[::-1]


def unquoted(node: ast.expr) -> ast.expr:
    """The type in a quoted annotation; anything else as it is."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        try:
            return ast.parse(node.value.strip(), mode="eval").body
        except (SyntaxError, ValueError):
            return node
    return node


def name_chain(node: ast.AST | None) -> tuple[str, ...]:
    """("a", "b", "c") for `a.b.c`; empty for anything else, such as `f().b`."""
    attributes: list[str] = []
    while isinstance(node, ast.Attribute):
        attributes.append(node.attr)
        node = node.value
    return (node.id, *reversed(attributes)) if isinstance(node, ast.Name) else ()
