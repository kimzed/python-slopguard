"""The places of a module where a type is, or should be, written for others to read."""

import ast
from collections.abc import Iterator
from typing import NamedTuple

from slopguard.checks.name_lookup import (
    FUNCTIONS,
    TYPE_ALIAS,
    assignment,
    name_chain,
    same_scope,
)


class Place(NamedTuple):
    line: int
    label: str  # unique in the module, except for overloads and the like
    type: ast.expr | None  # None if it is left out
    is_alias: bool = False
    object_is_fine: bool = False  # in a method that Python calls with anything, or as a base
    subclass: ast.ClassDef | None = None  # for a base class, the class that inherits from it


class Scope(NamedTuple):
    """The class or function around a node; no name for the module itself."""

    name: str = ""
    is_function: bool = False
    self_class: str = ""  # for a method, its class

    def inner(self, name: str) -> str:
        return f"{self.name}.{name}" if self.name else name


MODULE = Scope()
# Methods that Python itself calls, with objects of any type: `object` is right there.
TAKE_ANYTHING = {
    *("__eq__", "__ne__", "__lt__", "__le__", "__gt__", "__ge__", "__contains__"),
    *("__exit__", "__aexit__", "__get__", "__set__", "__delete__", "__setattr__"),
    *("__instancecheck__", "__subclasscheck__", "__init_subclass__", "__class_getitem__"),
    *("__deepcopy__", "__getstate__", "__setstate__", "__reduce__", "__reduce_ex__"),
}
# What `Table = ...` can be a type alias of; `[int]` and `"int"` are plain values.
TYPE_LIKE = (ast.Name, ast.Attribute, ast.Subscript, ast.BinOp, ast.Call)


def type_places(body: list[ast.stmt], scope: Scope = MODULE) -> Iterator[Place]:
    """Parameters, return types, base classes, class fields and type aliases, no local variables."""
    is_class = bool(scope.name) and not scope.is_function
    for node in same_scope(body):
        if isinstance(node, FUNCTIONS):
            name = scope.inner(node.name)
            places = [*_parameters(node, name, is_method=is_class), *_returned(node, name)]
            is_fine = is_class and node.name in TAKE_ANYTHING
            yield from (place._replace(object_is_fine=is_fine) for place in places)
            yield from type_places(node.body, Scope(name, True, scope.name if is_class else ""))
        elif isinstance(node, ast.ClassDef):
            name = scope.inner(node.name)
            label = f"the base class of `{name}`"
            yield from (Place(node.lineno, label, base, False, True, node) for base in node.bases)
            yield from type_places(node.body, Scope(name))
        elif isinstance(node, (ast.Assign, ast.AnnAssign, TYPE_ALIAS)):
            yield from _assigned(node, scope)


def _parameters(
    function: ast.FunctionDef | ast.AsyncFunctionDef, name: str, *, is_method: bool
) -> Iterator[Place]:
    args = function.args
    positional = [*args.posonlyargs, *args.args]
    decorators = [name_chain(decorator)[-1:] for decorator in function.decorator_list]
    has_self = is_method and ("staticmethod",) not in decorators
    if has_self and positional and positional[0].annotation is None:
        positional = positional[1:]  # self or cls
    starred = [(f"*{args.vararg.arg}", args.vararg)] if args.vararg else []
    named = [(arg.arg, arg) for arg in [*positional, *args.kwonlyargs]] + starred
    named += [(f"**{args.kwarg.arg}", args.kwarg)] if args.kwarg else []
    for label, arg in named:
        yield Place(arg.lineno, f"parameter `{label}` of `{name}`", arg.annotation)


def _returned(function: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> Iterator[Place]:
    if function.returns or _gives_a_value(function):
        yield Place(function.lineno, f"the return type of `{name}`", function.returns)


def _gives_a_value(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Whether leaving out the return type hides something: not if it can only be None."""
    last = function.body[-1]
    if isinstance(last, ast.Expr) and isinstance(last.value, ast.Constant):
        return last.value.value is Ellipsis  # a protocol or abstract method
    return any(
        isinstance(node, (ast.Yield, ast.YieldFrom))
        or (isinstance(node, ast.Return) and not _is_none(node.value))
        for node in same_scope(function.body)
    )


def _is_none(node: ast.expr | None) -> bool:
    return node is None or (isinstance(node, ast.Constant) and node.value is None)


def _assigned(node: ast.stmt, scope: Scope) -> Iterator[Place]:
    if scope.is_function:
        field = name_chain(node.target) if isinstance(node, ast.AnnAssign) else ()
        if scope.self_class and field[:1] == ("self",) and len(field) == 2:
            label = f"field `{field[1]}` of `{scope.self_class}`"
            yield Place(node.lineno, label, node.annotation)
        return
    name, value = assignment(node)
    is_annotated = isinstance(node, ast.AnnAssign)
    if is_annotated and name_chain(node.annotation)[-1:] != ("TypeAlias",):
        if scope.name and isinstance(node.target, ast.Name):
            label = f"field `{node.target.id}` of `{scope.name}`"
            yield Place(node.lineno, label, node.annotation)
    elif isinstance(value, TYPE_LIKE) or (value and not isinstance(node, ast.Assign)):
        yield Place(node.lineno, f"type alias `{scope.inner(name)}`", value, is_alias=True)
