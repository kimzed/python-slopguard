"""The types check, with names that lead through other files of the project."""

import pytest
from conftest import commit_all
from test_hidden_types import run, write

SHARED = {
    "app/tables.py": "import pandas as pd\nimport pandera.pandas as pa\n\nTable = pd.DataFrame\n"
    "class RawTable: ...\nclass Empty(pa.DataFrameModel): ...\nclass Full(Empty):\n    a: int\n",
    "app/io.py": "from .tables import RawTable\n",
}


@pytest.mark.parametrize("root", ["", "src/", "backend/src/", ".hidden/v1.2/"])
@pytest.mark.parametrize("init", ["", "from app.tables import *\n", None])
def test_names_are_followed_through_the_project(repo, root, init):
    files = SHARED if init is None else {**SHARED, "app/__init__.py": init}
    write(repo, {root + path: text for path, text in files.items()})
    commit_all(repo)
    source = "import app.tables as t\nfrom pandera.typing import DataFrame\n"
    source += "{0}\n\ndef f(a: Table, b: t.RawTable, c: DataFrame[Empty], d: DataFrame[Full]) -> None: ...\n"
    settings = "require_annotations = false\n[tool.slopguard.types.forbidden]\n"
    settings += '"app.tables.RawTable" = "Use CleanTable instead"\n'
    imports = [
        "from app.tables import Empty, Full, Table",
        "from .tables import Empty, Full, Table",
    ]
    if init:
        imports.append("from app import Empty, Full, Table")
    for statement in imports:
        write(repo, {f"{root}app/new.py": source.format(statement)})
        findings = run(repo, settings)
        assert [finding.code for finding in findings] == [
            *("forbidden-type", "forbidden-type", "empty-schema"),
        ], statement
        assert findings[1].message.endswith("Use CleanTable instead")


@pytest.mark.parametrize("key", ["app.RawTable", "app.tables.RawTable", "app.io.RawTable"])
def test_own_entry_matches_every_name_of_the_type(repo, key):
    init = "from .tables import RawTable\n"
    other = "class RawTable: ...\n\ndef g(x: RawTable) -> None: ...\n"
    write(repo, {**SHARED, "app/__init__.py": init, "app/other.py": other})
    commit_all(repo)
    source = "from app import RawTable as A\nfrom app.io import RawTable as B\n"
    source += "from app.other import RawTable as C\n\ndef f(a: A, b: B, c: C) -> None: ...\n"
    write(repo, {"app/new.py": source})
    settings = f'require_annotations = false\n[tool.slopguard.types.forbidden]\n"{key}" = "No"\n'
    # Not the other class of the same name.
    assert [finding.message.split(" (")[0] for finding in run(repo, settings)] == [
        *("parameter `a` of `f`", "parameter `b` of `f`")
    ]


def test_project_file_named_like_the_library(repo):
    write(repo, {"app/pandas.py": "from pandas import DataFrame\n", "torch/notes.txt": ""})
    source = "from torch import Tensor\nfrom pandas import DataFrame\n\n"
    write(repo, {"app/a.py": f"{source}def f(x: DataFrame) -> Tensor: ...\n"})
    assert [finding.code for finding in run(repo)] == ["forbidden-type"] * 2


def test_a_schema_that_the_change_empties(repo):
    write(repo, {"app/__init__.py": "", "app/s.py": "class S:\n    a: int\n"})
    use = "from pandera.typing import DataFrame\nfrom app.s import S\n\ndef f(x: DataFrame[S]) -> None: ...\n"
    write(repo, {"app/a.py": use})
    commit_all(repo)
    write(repo, {"app/s.py": "class S: ...\n", "app/a.py": use + "\n"})
    assert [finding.code for finding in run(repo)] == ["empty-schema"]
