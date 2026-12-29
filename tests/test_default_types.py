"""The entries of the default list that need more than a name, and what the project makes of it."""

import pytest
from test_hidden_types import run, write

from slopguard.config import DEFAULTS

HEADER = """\
import argparse, duckdb, omegaconf, pyarrow, pyspark, types, xarray as xr
import pandera.typing.pyarrow as pta, pandera.typing.xarray as ptx, pyspark.pandas as ps
from typing import Any
from jaxtyping import Float
from pyspark.sql import Column, GroupedData, Row

"""


def codes(repo, source, settings=""):
    write(repo, {"mod.py": HEADER + source})
    return [finding.code for finding in run(repo, settings)]


@pytest.mark.parametrize(
    "annotation",
    [
        *("ps.DataFrame", "ps.Series[float]", "ps.frame.DataFrame", "Row", "GroupedData"),
        *("pyspark.sql.types.Row", "pyspark.sql.group.GroupedData", "xr.Dataset", "xr.DataArray"),
        *("xr.core.dataset.Dataset", "types.SimpleNamespace", "argparse.Namespace"),
        *("omegaconf.DictConfig", "omegaconf.dictconfig.DictConfig", "pyarrow.Table"),
        *("pyarrow.lib.Table", "duckdb.DuckDBPyRelation", "duckdb._relation.DuckDBPyRelation"),
        *("object", "dict[str, object]", "list['object']", "pyspark.RDD[Row]", "pyspark.RDD[Any]"),
    ],
)
def test_forbidden(repo, annotation):
    assert codes(repo, f"def f(x: {annotation}) -> None: ...\n") == ["forbidden-type"]


@pytest.mark.parametrize(
    "annotation",
    [
        *(
            "pyspark.RDD[int]",
            "'pyspark.core.rdd.RDD[tuple[str, int]]'",
            "Column",
            "ptx.Dataset[S]",
        ),
        *("Float[xr.DataArray, 'lat lon']", "pta.Table[S]", "ptx.DataArray[S]"),
    ],
)
def test_fine(repo, annotation):
    assert codes(repo, f"def f(x: {annotation}) -> None: ...\n") == []


@pytest.mark.parametrize("annotation", ["pyspark.RDD", "pyspark.core.rdd.RDD | None", "Rdd"])
def test_rdd_without_a_type(repo, annotation):
    write(repo, {"mod.py": f"{HEADER}Rdd = pyspark.RDD\n\ndef f(x: {annotation}) -> None: ...\n"})
    [finding] = run(repo)
    assert finding.code == "bare-type"
    assert "uses `pyspark.RDD` without `[...]`, which hides what is inside." in finding.message
    assert finding.message.endswith(DEFAULTS["types"]["forbidden"]["pyspark.RDD[]"])


def test_rdd_entry_of_the_project(repo):
    source = "def f(a: pyspark.RDD, b: pyspark.RDD[int]) -> None: ...\n"
    table = "require_annotations = false\n[tool.slopguard.types.forbidden]\n"
    assert codes(repo, source, f'{table}"pyspark.RDD" = "No"\n') == ["forbidden-type"] * 2
    assert codes(repo, source, f'{table}"pyspark.RDD[]" = false\n') == []


def test_empty_xarray_schemas(repo):
    source = """\
import pandera.xarray as px
class Empty(px.DatasetModel): ...
class Weather(px.DatasetModel):
    temperature: float
class Nothing(px.DataArrayModel): ...
class Grid(px.DataArrayModel):
    class Config:
        dims = ("lat", "lon")

def f(a: ptx.Dataset[Empty], b: ptx.Dataset[Weather]) -> None: ...
def g(a: ptx.DataArray[Nothing], b: ptx.DataArray[Grid]) -> None: ...
"""
    assert codes(repo, source) == ["empty-schema"] * 2


def test_object_where_python_itself_needs_it(repo):
    source = """\
class A:
    def __eq__(self, other: object) -> bool: ...
    def __ne__(self, other: object) -> bool: ...
    def __contains__(self, item: object) -> bool: ...
    def __exit__(self, *error: object) -> None: ...
    async def __aexit__(self, *error: object) -> None: ...
    def __get__(self, instance: object, owner: type | None = None) -> int: ...
    def __deepcopy__(self, memo: dict[int, object]) -> "A": ...
    def __reduce__(self) -> tuple[object, ...]: ...
"""
    assert codes(repo, source) == []
    # Not in methods whose types the author chooses, for other types, or outside a class.
    source = """\
def __eq__(a: object) -> bool: ...
class A:
    def __init__(self, data: object) -> None: ...
    def __call__(self) -> object: ...
    def __eq__(self, other: Any) -> bool: ...
    def equals(self, other: object) -> bool: ...
"""
    assert codes(repo, source) == ["forbidden-type"] * 5


def test_parsed_arguments_in_a_local_variable(repo):
    source = "def main() -> None:\n    args: argparse.Namespace = argparse.ArgumentParser().parse_args()\n"
    assert codes(repo, source) == []


def test_no_default_text_recommends_a_type_on_the_list():
    texts = " ".join(DEFAULTS["types"]["forbidden"].values())
    assert "`object`" not in texts
    assert "typing.Any" not in texts


def test_geodataframe_with_a_crs(repo):
    source = """\
import geopandas as gpd, pandera.pandas as pa
from pandera.engines.geopandas_engine import Geometry
from pandera.typing.geopandas import GeoDataFrame, GeoSeries


class Parcels(pa.DataFrameModel):
    geometry: GeoSeries[Geometry] = pa.Field(dtype_kwargs={"crs": "EPSG:4326"})


def new(parcels: GeoDataFrame[Parcels]) -> None: ...
def old(parcels: gpd.GeoDataFrame) -> None: ...
"""
    write(repo, {"mod.py": source})
    [finding] = run(repo)
    assert "parameter `parcels` of `old`" in finding.message
    assert 'pa.Field(dtype_kwargs={"crs": "EPSG:4326"})' in finding.message
