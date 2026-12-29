"""Whether a schema class of the project says anything."""

import ast

from slopguard.checks.name_lookup import FUNCTIONS, Names, Ref, name_chain, same_scope
from slopguard.checks.type_names import TypeNames

# A class made from one of these is its fields. They have none themselves.
SCHEMA_BASES = (
    "pandera.DataFrameModel",  # also that of pandera.polars, pandera.pyspark, ...
    "pandera.SchemaModel",
    "pandera.DatasetModel",
    "patito.Model",
    "pydantic.BaseModel",
    "typing.TypedDict",
    "typing.NamedTuple",
)
# A DataArrayModel can name the dimensions in its Config, without any field.
PLAIN_BASES = ("object", "abc.ABC", "typing.Generic", "typing.Protocol", "pandera.DataArrayModel")


def is_empty_schema(ref: Ref, names: Names) -> bool:
    """Whether it is a class of the project that has no fields, also not from its bases.

    A class that is not made from a known schema class may describe its data in methods, and
    nobody knows what an unknown base class brings along: these are not empty.
    """
    classes = [
        found
        for node in names.definition(ref)[:1]
        for found in _with_bases(ref.module, node, names)
    ]
    if not classes or not all(isinstance(node, ast.ClassDef) for _, node in classes):
        return False
    statements = [part for _, node in classes for part in node.body]
    if any(isinstance(part, ast.AnnAssign) for part in statements):
        return False
    bases = [base for module, node in classes for base in _library_bases(module, node, names)]
    schemas = TypeNames(SCHEMA_BASES, names, ref.module)
    plain = TypeNames(PLAIN_BASES, names, ref.module)
    if not all(base and (schemas.match(base) or plain.match(base)) for base in bases):
        return False
    is_schema = any(base and schemas.match(base) for base in bases)
    return is_schema or all(_says_nothing(part) for part in statements)


def declares_fields(module: str, node: ast.ClassDef, names: Names) -> bool:
    """Whether a class or a base of it in the project writes down a field with its type."""
    return any(
        isinstance(part, ast.AnnAssign)
        or (isinstance(part, FUNCTIONS) and any(map(_is_field_of_self, same_scope(part.body))))
        for _, found in _with_bases(module, node, names)
        for part in getattr(found, "body", [])
    )


def _is_field_of_self(node: ast.AST) -> bool:
    return isinstance(node, ast.AnnAssign) and name_chain(node.target)[:1] == ("self",)


def _with_bases(module: str, node: ast.stmt, names: Names) -> list[tuple[str, ast.stmt]]:
    """The definition and those of its bases in the project, each with its module."""
    found = [(module, node)]
    for holder, current in found:  # grows on the way
        bases = [base for base in _bases(holder, current, names) if base]
        definitions = [(base.module, part) for base in bases for part in names.definition(base)[:1]]
        found += [definition for definition in definitions if definition not in found]
    return found


def _bases(module: str, node: ast.stmt, names: Names) -> list[Ref | None]:
    """What each base class leads to; None if that cannot be told."""
    bases = node.bases if isinstance(node, ast.ClassDef) else []
    trails = [
        names.trail(base.value if isinstance(base, ast.Subscript) else base, module)
        for base in bases
    ]
    return [trail[-1] if trail else None for trail in trails]


def _library_bases(module: str, node: ast.stmt, names: Names) -> list[Ref | None]:
    bases = _bases(module, node, names)
    return [base for base in bases if base is None or not names.definition(base)]


def _says_nothing(node: ast.stmt) -> bool:
    is_text = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    return is_text or isinstance(node, ast.Pass)
