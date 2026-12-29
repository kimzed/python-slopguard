import sys

import pytest
from conftest import commit_all, git, stop_input

from slopguard.checks.base import Context
from slopguard.checks.hidden_types import HiddenTypes
from slopguard.config import DEFAULTS, load_config
from slopguard.hooks import run_stop
from slopguard.vcs import changed_files

HEADER = """\
import typing
import numpy as np, numpy.typing as npt, pandas as pd, polars as pl, torch, geopandas
import pandera.typing as pat
from collections.abc import Callable
from typing import Annotated, Any, Literal, NewType, Optional, TypeAlias
from jaxtyping import Float
from pandas import DataFrame as DF
from pandera.pandas import DataFrameModel
from pyspark.sql import DataFrame as SparkFrame


"""


def write(repo, files):
    for path, text in files.items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)


def run(repo, settings=""):
    """The findings, without those for left out annotations unless the settings ask for them."""
    settings = settings or "require_annotations = false\n"
    (repo / "pyproject.toml").write_text(f"[tool.slopguard.types]\n{settings}")
    return HiddenTypes().run(Context(repo, load_config(repo), changed_files(repo)))


def found(repo, source, settings=""):
    write(repo, {"mod.py": HEADER + source})
    return [(finding.code, finding.message.split(" (")[0]) for finding in run(repo, settings)]


def is_flagged(repo, annotation):
    findings = found(repo, f"def f(x: {annotation}) -> None: ...\n")
    assert findings in ([], [("forbidden-type", "parameter `x` of `f`")])
    return bool(findings)


@pytest.mark.parametrize(
    "annotation",
    [
        *("pd.DataFrame", "DF", "'pd.DataFrame'", "pd.DataFrame | None", "Optional[DF]"),
        *("dict[str, Any]", "dict[str, 'Any']", "list[pd.DataFrame] | None", "typing.Any"),
        *("Callable[[pd.DataFrame], int]", "Callable[..., Any]", "type[pd.DataFrame]"),
        *("pd.Series", "pd.Series[float]", "geopandas.GeoDataFrame", "geopandas.GeoSeries"),
        *("pl.DataFrame", "pl.LazyFrame", "pl.Series", "SparkFrame", "torch.Tensor"),
        *("np.ndarray", "np.ndarray[Any, np.dtype[np.float64]]", "npt.NDArray[np.float64]"),
        # The modules that define them.
        *("pd.core.frame.DataFrame", "pl.dataframe.frame.DataFrame", "torch._tensor.Tensor"),
        *("np._typing._array_like.NDArray", "geopandas.geodataframe.GeoDataFrame"),
    ],
)
def test_types_that_hide_what_is_inside(repo, annotation):
    assert is_flagged(repo, annotation)


@pytest.mark.parametrize(
    "annotation",
    [
        *(
            "int",
            "dict[str, int]",
            "dict",
            "Literal['Any', 'pd.DataFrame']",
            "np.float64",
        ),
        *("pat.DataFrame[Schema]", "pat.DataFrame['Schema'] | None", "list[pat.Series[float]]"),
        *("Float[torch.Tensor, 'batch height width']", "Float[np.ndarray, 'Any']"),
        *("Annotated[pd.DataFrame, Schema]", "'Annotated[pd.DataFrame, Schema]'", "pd.Timestamp"),
        *("Unknown", "np.dtype[np.float64]", "'not valid python'"),
    ],
)
def test_types_that_are_fine(repo, annotation):
    assert not is_flagged(repo, annotation)


@pytest.mark.parametrize(
    ("statement", "name"),
    [
        ("from pyspark.sql.dataframe import DataFrame", "DataFrame"),
        ("import pyspark.sql.dataframe", "pyspark.sql.dataframe.DataFrame"),
        ("from pyspark.sql.connect import dataframe as d", "d.DataFrame"),
        ("from typing_extensions import Any", "Any"),
        ("try:\n    import pandas as x\nexcept ImportError:\n    x = None", "x.DataFrame"),
        ("if typing.TYPE_CHECKING:\n    from pandas import DataFrame", "'DataFrame'"),
    ],
)
def test_import_forms(repo, statement, name):
    write(repo, {"a.py": f"import typing\n{statement}\n\ndef f(x: {name}) -> None: ...\n"})
    assert [finding.code for finding in run(repo)] == ["forbidden-type"]


def test_a_class_with_the_same_name_is_not_the_library_one(repo):
    write(repo, {"a.py": "class DataFrame: ...\n\ndef f(x: DataFrame) -> DataFrame: ...\n"})
    write(repo, {"b.py": "from other import DataFrame\n\ndef f(x: DataFrame) -> None: ...\n"})
    assert run(repo) == []


def test_places(repo):
    source = """\
def f(a: DF, /, b: DF, *args: DF, c: DF, **kwargs: DF) -> DF:
    local: DF = pd.read_csv("x")
    def inner(d: DF) -> None: ...

class Loader:
    raw: DF
    count: int = 0
    Table = DF

    def __init__(self) -> None:
        self.table: DF = pd.DataFrame()
        other: DF = self.table

    async def load(self) -> "DF": ...

TABLE: DF = pd.DataFrame()
"""
    assert [label for _, label in found(repo, source)] == [
        *("parameter `a` of `f`", "parameter `b` of `f`", "parameter `c` of `f`"),
        *("parameter `*args` of `f`", "parameter `**kwargs` of `f`", "the return type of `f`"),
        "parameter `d` of `f.inner`",
        *("field `raw` of `Loader`", "type alias `Loader.Table`", "field `table` of `Loader`"),
        "the return type of `Loader.load`",
    ]


@pytest.mark.parametrize(
    "alias",
    [
        *("Table = pd.DataFrame", "Table = DF | None", "Table = list['pd.DataFrame']"),
        *("Table: TypeAlias = pd.DataFrame", "Table: TypeAlias = 'pd.DataFrame'"),
        "Table = NewType('Table', pd.DataFrame)",
    ],
)
def test_aliases_do_not_hide_it(repo, alias):
    alone = [("forbidden-type", "type alias `Table`")]
    assert found(repo, f"{alias}\n") == alone
    # Also if the alias was there before.
    commit_all(repo)
    use = f"{alias}\nTwice = Table\n\ndef f(x: dict[str, Table]) -> None: ...\n"
    assert found(repo, use) == [
        ("forbidden-type", "type alias `Twice`"),
        ("forbidden-type", "parameter `x` of `f`"),
    ]


@pytest.mark.skipif(sys.version_info < (3, 12), reason="no type statement")
def test_type_statement(repo):
    source = "type Table = list[pd.DataFrame]\n\ndef f(x: Table, y: int) -> None: ...\n"
    assert [code for code, _ in found(repo, source)] == ["forbidden-type"] * 2


@pytest.mark.parametrize(
    "assignment",
    [
        *("table = pd.DataFrame({'a': [1]})", "x = {'a': 1}\ny = x['Any']", "TYPES = [DF]"),
        *("x = {DF: 1}\ny = x[DF]", "Frame = pat.DataFrame", "x = 'pd.DataFrame'", "x = x"),
        *("Rows = pat.DataFrame[Schema]", "a = b\nb = a\n\ndef f(x: a) -> None: ..."),
    ],
)
def test_assignments_that_are_fine(repo, assignment):
    assert found(repo, f"{assignment}\n") == []


def test_wrappers_without_brackets(repo):
    source = "Frame = pat.DataFrame\n\ndef f(x: pat.DataFrame, y: Frame, z: Float) -> None: ...\n"
    assert [code for code, _ in found(repo, source)] == ["bare-type"] * 3
    write(repo, {"mod.py": "import pandera.typing.polars as p\n\ndef f() -> p.LazyFrame: ...\n"})
    [finding] = run(repo)
    assert finding.message == (
        "the return type of `f` (`p.LazyFrame`) uses `pandera.typing.LazyFrame` without `[...]`,"
        " which hides what is inside. Describe it in the brackets."
    )


@pytest.mark.parametrize(
    ("schema", "is_empty"),
    [
        ("class S(DataFrameModel): ...", True),
        (
            "class S(DataFrameModel):\n    '''Orders.'''\n    class Config:\n        strict = True",
            True,
        ),
        ("class S: pass", True),
        ("class Base(DataFrameModel): ...\nclass S(Base): ...", True),
        ("class S(DataFrameModel):\n    a: int", False),
        ("class Base(DataFrameModel):\n    a: int\nclass S(Base): ...", False),
        ("from company import Orders\nclass S(Orders): ...", False),
        ("class S:\n    def validate(self, x: int) -> None: ...", False),
        ("S = make_schema()", False),
        ("from company import S", False),
    ],
)
def test_empty_schemas(repo, schema, is_empty):
    source = f"{schema}\n\ndef f(x: pat.DataFrame[S]) -> Annotated[pd.DataFrame, S]: ...\n"
    codes = [code for code, _ in found(repo, source)]
    assert codes == ["empty-schema"] * 2 * is_empty
    settings = "require_annotations = false\nforbid_empty_schemas = false\n"
    assert found(repo, source, settings) == []


def test_empty_class_as_a_marker_is_fine(repo):
    assert found(repo, "class M: ...\n\ndef f(x: Annotated[int, M]) -> None: ...\n") == []


FORBIDDEN = "require_annotations = false\n[tool.slopguard.types.forbidden]\n"


def test_project_changes_the_list(repo):
    source = "def f(a: DF, b: np.ndarray, c: dict[str, int], d: torch.nn.Module) -> None: ...\n"
    settings = FORBIDDEN + (
        '"pandas.DataFrame" = "Use a patito model"\n"numpy.ndarray" = false\n'
        '"torch.nn.Module" = "Name the model"\n"dict" = "Use a dataclass"\n'
    )
    write(repo, {"mod.py": HEADER + source})
    assert [finding.message.split("inside. ")[1] for finding in run(repo, settings)] == [
        *("Use a patito model", "Use a dataclass", "Name the model"),
    ]


def test_project_changes_the_wrappers(repo):
    source = (
        "from app import Box\n\ndef f(a: Box[DF], b: Annotated[DF, 'x'], c: Box) -> None: ...\n"
    )
    assert found(repo, source) == [("forbidden-type", "parameter `a` of `f`")]
    settings = "require_annotations = false\n[tool.slopguard.types.wrappers]\n"
    settings += '"app.Box" = true\n"typing.Annotated" = false\n'
    assert found(repo, source, settings) == [
        ("forbidden-type", "parameter `b` of `f`"),
        ("bare-type", "parameter `c` of `f`"),
    ]


LEFT_OUT = """\
def f(a, *args, b=1, **kwargs):
    return a

def g(): print(1)

def h():
    if g(): return None
    def inner(): return 1
    return

class A:
    limit = 3

    def __init__(self, x): self.x = x

    @classmethod
    def make(cls): yield 1

    @staticmethod
    def build(x) -> int: ...

    def load(self): ...
"""


def test_annotations_left_out(repo):
    findings = found(repo, LEFT_OUT, "require_annotations = true\n")
    assert {code for code, _ in findings} == {"missing-annotation"}
    assert [label.split(" has no type")[0] for _, label in findings] == [
        *("parameter `a` of `f`", "parameter `b` of `f`", "parameter `*args` of `f`"),
        *("parameter `**kwargs` of `f`", "the return type of `f`"),
        "the return type of `h.inner`",
        "parameter `x` of `A.__init__`",
        "the return type of `A.make`",
        "parameter `x` of `A.build`",
        "the return type of `A.load`",
    ]
    assert found(repo, LEFT_OUT) == []


OLD = "def f(x: DF, y) -> DF:\n    return x\n\n\nclass A:\n    raw: DF\n"


def test_only_what_the_change_adds_is_reported(repo):
    settings = "require_annotations = true\n"
    write(repo, {"mod.py": HEADER + OLD})
    commit_all(repo)
    assert found(repo, "\n" + OLD, settings) == []
    # A new parameter, a described one, and a field: the old ones on the same line are not new.
    changed = OLD.replace("y) -> DF", "y, z: Any = 1, t=2) -> pat.DataFrame[S]")
    assert found(repo, changed + "    new: list[DF]\n", settings) == [
        ("forbidden-type", "parameter `z` of `f`"),
        (
            "missing-annotation",
            "parameter `t` of `f` has no type. Write it, so that others know what to expect.",
        ),
        ("forbidden-type", "field `new` of `A`"),
    ]
    # Taking an annotation away is not a way out.
    assert [code for code, _ in found(repo, OLD.replace("x: DF", "x"), settings)] == [
        "missing-annotation"
    ]


def test_unparsable_and_excluded_files(repo):
    write(repo, {"a.py": "def f(:\n", "tests/helpers.py": LEFT_OUT, "app/test_x.py": LEFT_OUT})
    assert run(repo, "require_annotations = true\n") == []
    write(repo, {"b.py": LEFT_OUT})
    assert run(repo, 'exclude = ["*.py"]\n') == []


def test_blocks_the_stop_and_can_be_turned_off(repo):
    (repo / "pyproject.toml").write_text("[tool.slopguard.dead_code]\nenabled = false\n")
    write(repo, {"backend/a.py": "from pandas import DataFrame\n\nT = DataFrame\n"})
    outcome = run_stop(stop_input(repo))
    comment = DEFAULTS["types"]["forbidden"]["pandas.DataFrame"]
    assert outcome.exit_code == 2
    assert (
        "\nbackend/a.py:3: forbidden-type type alias `T` (`DataFrame`) uses `pandas.DataFrame`,"
        f" which hides what is inside. {comment}\n"
    ) in outcome.stderr
    with (repo / "pyproject.toml").open("a") as file:
        file.write("[tool.slopguard.types]\nenabled = false\n")
    assert run_stop(stop_input(repo)).exit_code == 0


def test_renamed_file_counts_as_new(repo):
    write(repo, {"a.py": HEADER + OLD})
    commit_all(repo)
    git(repo, "mv", "a.py", "b.py")
    assert len(run(repo)) == 3
