"""What in an annotation hides what is inside: types on the list, and schemas that are empty."""

import ast
from collections.abc import Iterator
from typing import NamedTuple

from slopguard.checks.name_lookup import Names, Ref, unquoted
from slopguard.checks.schema_fields import declares_fields, is_empty_schema
from slopguard.checks.type_names import TypeNames
from slopguard.checks.type_places import Place, type_places


class Problem(NamedTuple):
    code: str
    type: str
    message: str


LEFT_OUT = Problem(
    "missing-annotation", "", "has no type. Write it, so that others know what to expect."
)


# A subclass that declares its fields says what is inside. Not so for a table: there a field is
# an attribute, not a column.
DESCRIBED_BY_FIELDS = ("types.SimpleNamespace", "argparse.Namespace", "omegaconf.DictConfig")


def type_problems(names: Names, module: str, types: dict) -> Iterator[tuple[Place, Problem]]:
    """What is wrong with the annotations of a module; `types` is that part of the config."""
    reader = AnnotationReader(names, module, types)
    for place in type_places(names.body(module)):
        if place.subclass:
            problems = reader.base_problems(place.type, place.subclass)
        elif place.type:
            problems = reader.problems(place.type, is_alias=place.is_alias)
        else:
            problems = [LEFT_OUT] if types["require_annotations"] else []
        for problem in problems:
            if not _is_fine(place, problem, names, module):
                yield place, problem


def _is_fine(place: Place, problem: Problem, names: Names, module: str) -> bool:
    if place.subclass and problem.type in DESCRIBED_BY_FIELDS:
        return declares_fields(module, place.subclass, names)
    return place.object_is_fine and problem.type == "object"


class AnnotationReader:
    """Reads the annotations of one module."""

    def __init__(self, names: Names, module: str, types: dict) -> None:
        self._names = names
        self._module = module
        self._types = types
        # `X[]` in the config: forbidden only without brackets, like the wrappers.
        generics = [name.removesuffix("[]") for name in types["forbidden"] if name.endswith("[]")]
        always = [name for name in types["forbidden"] if not name.endswith("[]")]
        self._forbidden = TypeNames(always, names, module)
        self._wrappers = TypeNames(types["wrappers"], names, module)
        self._need_brackets = TypeNames([*types["wrappers"], *generics], names, module)
        self._literal = TypeNames(["typing.Literal"], names, module)
        self._new_type = TypeNames(["typing.NewType"], names, module)

    def problems(self, node: ast.expr, *, is_alias: bool) -> list[Problem]:
        if is_alias and self._match(self._need_brackets, node, self._module):
            return []  # `Frame = pandera.typing.DataFrame` still gets its brackets
        # Each type counts once.
        return list({found.type: found for found in self._read(node, self._module)}.values())

    def base_problems(self, base: ast.expr, subclass: ast.ClassDef) -> list[Problem]:
        """For `class Table(pd.DataFrame)`: once, here, and not at every use of `Table`."""
        itself = Ref(self._module, (subclass.name,))
        if self._need_brackets.match(itself) or self._forbidden.match(itself):
            return []  # the project says itself how it is to be used
        return list(self._read_base(base, self._module))

    def _read_base(
        self, node: ast.expr, module: str, seen: tuple[Ref, ...] = ()
    ) -> Iterator[Problem]:
        """Without its brackets: `Iterator[pd.DataFrame]` is an iterator, not a table."""
        ref = next(reversed(self._names.trail(node, module)), None)
        value = self._names.value(ref) if ref and ref not in seen else None
        if ref and isinstance(value, ast.Subscript):
            yield from self._read_base(value, ref.module, (*seen, ref))
        elif isinstance(node, ast.Subscript) and not self._match(
            self._need_brackets, node.value, module
        ):
            yield from self._read_base(node.value, module, seen)
        else:
            yield from self._read(node, module)

    def _read(self, node: ast.expr, module: str, seen: tuple[Ref, ...] = ()) -> Iterator[Problem]:
        node = unquoted(node)
        if isinstance(node, (ast.Name, ast.Attribute)):
            yield from self._read_name(node, module, seen)
        elif isinstance(node, ast.Subscript):
            yield from self._read_brackets(node, module, seen)
        elif isinstance(node, ast.Call):
            is_new_type = self._match(self._new_type, node.func, module)
            for argument in node.args[1:] if is_new_type else []:
                yield from self._read(argument, module, seen)
        else:
            for child in ast.iter_child_nodes(node):
                yield from self._read(child, module, seen)

    def _read_name(self, node: ast.expr, module: str, seen: tuple[Ref, ...]) -> Iterator[Problem]:
        forbidden = self._match(self._forbidden, node, module)
        bare = self._match(self._need_brackets, node, module)
        if forbidden:
            message = f"uses `{forbidden}`, which hides what is inside."
            yield Problem(
                "forbidden-type", forbidden, f"{message} {self._types['forbidden'][forbidden]}"
            )
        elif bare:
            message = f"uses `{bare}` without `[...]`, which hides what is inside."
            comment = self._types["forbidden"].get(f"{bare}[]", "Describe it in the brackets.")
            yield Problem("bare-type", bare, f"{message} {comment}")
        else:
            for ref in self._names.trail(node, module)[-1:]:
                value = self._names.value(ref)
                if value and ref not in seen:
                    yield from self._read(value, ref.module, (*seen, ref))

    def _read_brackets(
        self, node: ast.Subscript, module: str, seen: tuple[Ref, ...]
    ) -> Iterator[Problem]:
        if self._match(self._literal, node.value, module) or self._is_data(node.value, module):
            return
        if self._match(self._forbidden, node.value, module):
            yield from self._read_name(node.value, module, seen)
        elif self._match(self._wrappers, node.value, module):
            yield from self._empty_schemas(node, module)
        else:
            if not self._match(self._need_brackets, node.value, module):
                yield from self._read(node.value, module, seen)
            yield from self._read(node.slice, module, seen)

    def _empty_schemas(self, node: ast.Subscript, module: str) -> Iterator[Problem]:
        parts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
        # `Annotated[int, Marker]` is not about a schema.
        is_about_schema = len(parts) == 1 or any(self._read(node.slice, module))
        if not is_about_schema or not self._types["forbid_empty_schemas"]:
            return
        for part in parts:
            for ref in self._names.trail(unquoted(part), module)[-1:]:
                if is_empty_schema(ref, self._names):
                    name = ".".join(ref.attributes)
                    message = (
                        f"uses the schema `{name}`, which has no fields. Describe the data in it."
                    )
                    yield Problem("empty-schema", name, message)

    def _is_data(self, node: ast.expr, module: str) -> bool:
        """Whether brackets after it take an item: `CONFIG["x"]`, where CONFIG is a dict."""
        values = [self._names.value(ref) for ref in self._names.trail(node, module)]
        types = (ast.Name, ast.Attribute, ast.Subscript, ast.BinOp)
        return any(value and not isinstance(value, types) for value in values)

    def _match(self, listed: TypeNames, node: ast.expr, module: str) -> str | None:
        return next(filter(None, map(listed.match, self._names.trail(node, module))), None)
