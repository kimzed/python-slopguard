"""Classes that inherit from a type that hides what is inside."""

import pytest
from conftest import commit_all
from test_hidden_types import found, run, write

from slopguard.config import DEFAULTS

HEADER = """\
import argparse
from types import SimpleNamespace
from typing import Generic, TypeVar
from collections.abc import Iterator
from omegaconf import DictConfig
from pyspark import RDD
from sqlalchemy.types import TypeDecorator
T = TypeVar("T")
class Schema(DataFrameModel):
    price: float
class Empty(DataFrameModel): ...
"""
REPORTED = ("forbidden-type", "the base class of `X`")


def codes(repo, source, settings=""):
    return [code for code, _ in found(repo, HEADER + source, settings)]


@pytest.mark.parametrize(
    "definition",
    [
        *(
            "class X(pd.DataFrame): pass",
            "class X(DF): ...",
            "class X(pd.core.frame.DataFrame): ...",
        ),
        *("class X(Generic[T], DF): ...", "class X(DF, metaclass=type): ...", "class X(Any): ..."),
        *("class X(np.ndarray): ...", "class X(npt.NDArray[np.float64]): ...", "class X(Row): ..."),
        *("class X(torch.Tensor): ...", "class X(pl.LazyFrame): ...", "class X(pd.Series): ..."),
        # A field of a table is an attribute, not a column. Methods do not say it either.
        "class X(DF):\n    price: float",
        "class X(DF):\n    def total(self) -> float: ...",
        # Nothing says which settings there are.
        *("class X(argparse.Namespace): ...", "class X(SimpleNamespace):\n    '''Settings.'''"),
        "class X(DictConfig):\n    def show(self) -> None: ...",
    ],
)
def test_reported(repo, definition):
    source = f"from pyspark.sql import Row\n{definition}\n\ndef f(x: X) -> X: ...\n"
    assert found(repo, HEADER + source) == [REPORTED]


@pytest.mark.parametrize(
    "definition",
    [
        *("class X(object): ...", "class X: ..."),
        "class X(argparse.Namespace):\n    rate: float",
        "class X(SimpleNamespace):\n    rate: float = 0.1",
        "class X(DictConfig):\n    rate: float",
        "class X(argparse.Namespace):\n    def __init__(self) -> None:\n        self.rate: float = 1",
        "class Common:\n    rate: float\nclass X(Common, argparse.Namespace): ...",
        *(
            "class X(pat.DataFrame[Schema]): ...",
            "Orders = pat.DataFrame[Schema]\nclass X(Orders): ...",
        ),
        *("class X(pat.DataFrame[T], Generic[T]): ...", "class X(RDD[int]): ..."),
        # Not a table itself.
        *("class X(Iterator[pd.DataFrame]): ...", "class X(TypeDecorator[Any]): ..."),
        *("class X(make_base(DF)): ...", "class X(Unknown): ...", "class X(X): ..."),
        *("a = a[int]\nclass X(a): ...", "a = b[int]\nb = a[int]\nclass X(a): ..."),
    ],
)
def test_fine(repo, definition):
    assert codes(repo, f"{definition}\n\ndef f(x: X) -> X: ...\n") == []


def test_only_the_alias_of_object_is_reported(repo):
    assert found(repo, "Base = object\nclass X(Base): ...\n") == [
        ("forbidden-type", "type alias `Base`")
    ]


def test_wrappers_as_a_base(repo):
    assert codes(repo, "class X(pat.DataFrame): ...\n") == ["bare-type"]
    assert codes(repo, "class X(pat.DataFrame[Empty]): ...\n") == ["empty-schema"]


def test_aliases_and_other_files(repo):
    write(repo, {"tables.py": "import pandas\n\nTable = pandas.DataFrame\nTables = list[Table]\n"})
    commit_all(repo)
    source = "from tables import Table, Tables\n\nclass X(Table): ...\nclass Many(Tables): ...\n"
    write(repo, {"mod.py": source})
    [finding] = run(repo)
    advice = DEFAULTS["types"]["forbidden"]["pandas.DataFrame"]
    assert (finding.path, finding.line) == ("mod.py", 3)
    assert finding.message == (
        "the base class of `X` (`Table`) uses `pandas.DataFrame`, which hides what is inside."
        f" {advice}"
    )


def test_a_subclass_is_reported_once(repo):
    """Not again where it is used, and not for each class made from it."""
    source = "class X(DF): ...\nclass Y(X): ...\n\ndef f(x: X, y: Y) -> list[X]: ...\n"
    assert found(repo, source) == [REPORTED]


def test_nested_classes(repo):
    source = "class A:\n    class B(DF): ...\n\ndef f() -> None:\n    class C(DF): ...\n"
    assert [label for _, label in found(repo, source)] == [
        "the base class of `A.B`",
        "the base class of `f.C`",
    ]


def test_only_new_ones_unless_the_project_cleans_up(repo):
    write(repo, {"mod.py": "from pandas import DataFrame\n\nclass Old(DataFrame): ...\n"})
    commit_all(repo)
    source = "class Old(DF):\n    size = 1\nclass X(DF): ...\n"
    assert found(repo, source) == [REPORTED]
    settings = 'require_annotations = false\nexisting_violations = "block"\n'
    assert len(found(repo, source, settings)) == 2


def test_classes_that_the_project_lists(repo):
    """The project says itself how they are to be used."""
    source = "from typing import Generic, TypeVar\nT = TypeVar('T')\n"
    source += "class Box(DF, Generic[T]): ...\nclass Image(np.ndarray): ...\nclass X(DF): ...\n"
    source += "\ndef f(a: Box[int], b: Image, c: Float[Image, 'h w']) -> None: ...\n"
    settings = "require_annotations = false\n[tool.slopguard.types.wrappers]\n"
    settings += '"mod.Box" = true\n'
    settings += '[tool.slopguard.types.forbidden]\n"mod.Image" = "Say its axes"\n'
    assert found(repo, source, settings) == [REPORTED, ("forbidden-type", "parameter `b` of `f`")]
