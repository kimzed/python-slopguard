"""Which classes and functions of the project's other files each class or function uses.

pyscn has no such number: its class coupling counts classes of outside libraries too, without
saying where a class comes from, and it does not count functions.
"""

import ast
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from slopguard.checks.module_lookup import Modules
from slopguard.checks.name_lookup import DEFINITIONS, Names, Ref, name_chain, same_scope

# Whether names used only in type annotations count as used. Set to False to ignore them.
COUNT_ANNOTATIONS = True

ANNOTATION_FIELDS = ("annotation", "returns", "type_params")
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class DefinitionId(NamedTuple):
    module_key: str
    name: str


class Definition(NamedTuple):
    line: int
    outside: frozenset[DefinitionId]  # classes and functions it uses, from other files


# Names bound inside a function or class. None is a plain variable, which hides an outer name.
Scope = dict[str, Ref | None]


class Visit(NamedTuple):
    node: ast.AST
    scope: Scope
    enclosing: Scope  # what a nested function sees: `scope` without the names of a class body
    in_annotation: bool = False


class Project:
    """The project's classes and functions."""

    def __init__(self, modules: Modules) -> None:
        self._modules = modules
        self._names = Names(modules)

    def definitions(self, module: str) -> dict[DefinitionId, Definition]:
        key = self._modules.files[module].key
        return {
            DefinitionId(key, name): Definition(nodes[0].lineno, self._outside(module, nodes))
            for name, nodes in self._names.of(module).definitions.items()
        }

    def _outside(self, module: str, nodes: list[ast.stmt]) -> frozenset[DefinitionId]:
        key = self._modules.files[module].key
        used = {self._names.follow(ref) for node in nodes for ref in self._refs(node, module)}
        definitions = {
            DefinitionId(self._modules.files[ref.module].key, ref.attributes[0])
            for ref in used
            if ref and self._names.definition(ref)
        }
        return frozenset(found for found in definitions if found.module_key != key)

    def _refs(self, definition: ast.AST, module: str) -> Iterator[Ref]:
        """The names a definition uses, except its own local variables."""
        stack = [Visit(definition, {}, {})]
        while stack:
            visit = stack.pop()
            chain = name_chain(visit.node)
            if not chain:
                stack.extend(self._inside(visit, module))
                continue
            # What is not local is a name of the module.
            ref = visit.scope.get(chain[0], Ref(module, chain[:1]))
            if ref:
                yield Ref(ref.module, ref.attributes + chain[1:])

    def _inside(self, visit: Visit, module: str) -> Iterable[Visit]:
        """The parts of a node, each with the names that are local there."""
        node = visit.node
        if visit.in_annotation and isinstance(node, (ast.Constant, ast.Subscript)):
            return _inside_annotation(visit)
        if not isinstance(node, (*DEFINITIONS, *COMPREHENSIONS, ast.Lambda)):
            return _children(visit)
        local = self._local_names(node, module)
        if isinstance(node, COMPREHENSIONS):
            inner = {**visit.scope, **local}
            return _children(visit._replace(scope=inner, enclosing=inner))
        inner = {**visit.enclosing, **local}
        enclosing = visit.enclosing if isinstance(node, ast.ClassDef) else inner
        body = node.body if isinstance(node.body, list) else [node.body]
        return [
            *(part for part in _children(visit) if part.node not in body),
            *(Visit(part, inner, enclosing) for part in body),
        ]

    def _local_names(self, node: ast.AST, module: str) -> Scope:
        local: Scope = {}
        outer: set[str] = set()
        for part in same_scope(_scope_roots(node)):
            if isinstance(part, (ast.Import, ast.ImportFrom)):
                local.update(self._names.imported(part, module))
            elif isinstance(part, (ast.Global, ast.Nonlocal)):
                outer.update(part.names)
            else:
                name = _bound_name(part)
                local.setdefault(name, None)
        return {name: ref for name, ref in local.items() if name and name not in outer}


def _scope_roots(node: ast.AST) -> list[ast.AST]:
    """The parts of a function, class, lambda or comprehension that can bind its local names."""
    if isinstance(node, COMPREHENSIONS):
        return [generator.target for generator in node.generators]
    body = node.body if isinstance(node.body, list) else [node.body]
    arguments = [] if isinstance(node, ast.ClassDef) else [node.args]
    return [*arguments, *getattr(node, "type_params", []), *body]


def _bound_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id if isinstance(node.ctx, ast.Store) else None
    if isinstance(node, (ast.alias, ast.keyword)):
        return None  # parts of an import statement and of a call
    # Definitions, `except ... as name`, type parameters; parameters; match patterns.
    names = (getattr(node, field, None) for field in ("name", "arg", "rest"))
    return next((name for name in names if isinstance(name, str)), None)


def _children(visit: Visit) -> Iterator[Visit]:
    for field, value in ast.iter_fields(visit.node):
        in_annotation = visit.in_annotation or field in ANNOTATION_FIELDS
        if in_annotation and not COUNT_ANNOTATIONS:
            continue
        for child in value if isinstance(value, list) else [value]:
            if isinstance(child, ast.AST):
                yield visit._replace(node=child, in_annotation=in_annotation)


def _inside_annotation(visit: Visit) -> Iterable[Visit]:
    """Like `_children`, but reads quoted annotations, and not strings that are plain values."""
    node = visit.node
    if isinstance(node, ast.Constant):
        return [visit._replace(node=part) for part in _quoted(node)]
    head = name_chain(node.value)[-1:]
    if head == ("Literal",):
        return []
    if head == ("Annotated",) and isinstance(node.slice, ast.Tuple):
        first, *metadata = node.slice.elts
        values = [visit._replace(node=part, in_annotation=False) for part in metadata]
        return [visit._replace(node=first), *values]
    return _children(visit)


def _quoted(node: ast.Constant) -> list[ast.AST]:
    if not isinstance(node.value, str):
        return []
    try:
        return [ast.parse(node.value.strip(), mode="eval").body]
    except (SyntaxError, ValueError):
        return []
