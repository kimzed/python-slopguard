"""The defaults of `[tool.slopguard.types]`: add an entry with one line.

A name also matches what is defined deeper in the package under the same name, so
`pandas.DataFrame` covers `pandas.core.frame.DataFrame`. `*` in the last part matches anything.
`[]` at the end: only without brackets, so `pyspark.RDD[]` leaves `RDD[int]` alone.
"""

_PANDERA = "Name its columns: `{0}[Schema]`, where Schema is a pandera DataFrameModel."
_COLUMN = "Say what it holds, e.g. `{0}[float]`, or pass the table it belongs to, with a schema."
_LABELLED = "Name what is in it: `pandera.typing.xarray.{0}[Schema]`, where Schema is a"
_ARRAY = "Say its data type and what its axes are, e.g. `jaxtyping.Float[{0}]`."
_REAL_TYPE = (
    "Name the real type: a class, a TypedDict, a union, a Protocol with the methods that are"
    " used, or a type variable."
)

# Types that hide what is inside, each with what Claude is told to do instead.
FORBIDDEN_TYPES = {
    "pandas.DataFrame": _PANDERA.format("pandera.typing.DataFrame"),
    "pandas.Series": _COLUMN.format("pandera.typing.Series"),
    "geopandas.GeoDataFrame": "Name its columns and its CRS:"
    " `pandera.typing.geopandas.GeoDataFrame[Schema]`, where Schema is a pandera DataFrameModel"
    ' with `geometry: GeoSeries[Geometry] = pa.Field(dtype_kwargs={"crs": "EPSG:4326"})`, or the'
    " CRS that the data has. `Geometry` is in `pandera.engines.geopandas_engine`.",
    "geopandas.GeoSeries": "Pass the table it belongs to, with a schema.",
    "polars.DataFrame": _PANDERA.format("pandera.typing.polars.DataFrame"),
    "polars.LazyFrame": _PANDERA.format("pandera.typing.polars.LazyFrame"),
    "polars.Series": "Pass the table it belongs to, with a schema.",
    "pyspark.sql.DataFrame": _PANDERA.format("pandera.typing.pyspark_sql.DataFrame"),
    "pyspark.sql.Row": "Turn it into a NamedTuple or dataclass: `Order(**row.asDict())`.",
    "pyspark.sql.GroupedData": "Pass the table before grouping, or the aggregated one, with a"
    " schema.",
    "pyspark.RDD[]": "Say what an element is: `RDD[Order]`, where Order is a NamedTuple or"
    " dataclass.",
    "pyspark.pandas.DataFrame": _PANDERA.format("pandera.typing.pyspark.DataFrame"),
    "pyspark.pandas.Series": _COLUMN.format("pandera.typing.pyspark.Series"),
    "duckdb.DuckDBPyRelation": "Turn it into a table with a schema, e.g."
    " `pandera.typing.polars.DataFrame[Schema](relation.pl())`.",
    "pyarrow.Table": "Name its columns: `pandera.typing.pyarrow.Table[Schema]`, where Schema is a"
    " `pandera.pyarrow.DataFrameModel` (that of pandera.pandas does not work).",
    "xarray.Dataset": f"{_LABELLED.format('Dataset')} `pandera.xarray.DatasetModel`.",
    "xarray.DataArray": f"{_LABELLED.format('DataArray')} `pandera.xarray.DataArrayModel`.",
    "numpy.ndarray": _ARRAY.format('np.ndarray, "rows features"'),
    "numpy.typing.NDArray": _ARRAY.format('np.ndarray, "rows features"'),
    "torch.Tensor": _ARRAY.format('torch.Tensor, "batch channels"'),
    "types.SimpleNamespace": "Use a dataclass with the same fields.",
    "argparse.Namespace": "Turn it into a dataclass: `Settings(**vars(parser.parse_args()))`.",
    "omegaconf.DictConfig": "Turn it into a dataclass:"
    " `OmegaConf.to_object(OmegaConf.merge(Settings, config))`.",
    "typing.Any": _REAL_TYPE,
    "object": _REAL_TYPE,
}

# Types that say in their brackets what is inside: a forbidden type is fine there, and without
# brackets they are as empty as the forbidden ones.
DESCRIBING_TYPES = (
    "typing.Annotated",
    "pandera.typing.DataFrame",  # also those of pandera.typing.polars, .pyspark_sql, ...
    "pandera.typing.LazyFrame",
    "pandera.typing.Series",
    "pandera.typing.GeoDataFrame",
    "pandera.typing.Table",  # of pandera.typing.pyarrow
    "pandera.typing.Dataset",  # of pandera.typing.xarray
    "pandera.typing.DataArray",
    "patito.DataFrame",
    "patito.LazyFrame",
    "jaxtyping.Shaped",
    "jaxtyping.Num",
    "jaxtyping.Real",
    "jaxtyping.Inexact",
    "jaxtyping.Float*",
    "jaxtyping.BFloat16",
    "jaxtyping.Complex*",
    "jaxtyping.Int*",
    "jaxtyping.UInt*",
    "jaxtyping.Bool",
    "jaxtyping.Key",
)
