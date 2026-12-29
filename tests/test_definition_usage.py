from pathlib import Path

import pytest

from slopguard.checks import definition_usage
from slopguard.checks.definition_usage import DefinitionId, Project
from slopguard.checks.module_lookup import Modules, SourceFile

LIBRARY = {
    "app/__init__.py": "",
    "app/a.py": "class Foo: ...\nclass Bar: ...\ndef helper(): ...\nLIMIT = 3\n",
    "app/sub/__init__.py": "",
    "app/sub/b.py": "class Baz: ...\ndef helper(): ...\n",
}


def project(tmp_path, files, root="src"):
    """A project whose modules are named from `root`, like pyscn does."""
    modules = {}
    for path, text in files.items():
        file = tmp_path / root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        name = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
        modules[name] = SourceFile(name, Path(root, path))
    return Project(Modules(tmp_path, modules))


def definition(tmp_path, source, path="app/main.py", **files):
    """The definition `unit` in `source`."""
    extra = {name.replace("__", "/") + ".py": text for name, text in files.items()}
    module = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
    found = project(tmp_path, {**LIBRARY, **extra, path: source}).definitions(module)
    return found[DefinitionId(module, "unit")]


def names(ids):
    return sorted(f"{key}.{name}" for key, name in ids)


def outside(tmp_path, source, path="app/main.py", **files):
    return names(definition(tmp_path, source, path, **files).outside)


@pytest.mark.parametrize(
    ("statement", "use", "expected"),
    [
        ("import app.a", "app.a.Foo()", "app.a.Foo"),
        ("import app.a, app.sub.b", "app.sub.b.Baz()", "app.sub.b.Baz"),
        ("import app.sub.b as c", "c.Baz()", "app.sub.b.Baz"),
        ("import src.app.a", "src.app.a.Foo()", "app.a.Foo"),
        ("import src.app.a as c", "c.Foo()", "app.a.Foo"),
        ("from app import a", "a.Foo.create().x", "app.a.Foo"),
        ("from app import sub", "sub.b.helper()", "app.sub.b.helper"),
        ("from app.a import Foo", "Foo", "app.a.Foo"),
        ("from app.a import helper as h", "h()", "app.a.helper"),
        ("from src.app.a import Foo", "Foo()", "app.a.Foo"),
        ("from . import a as c", "c.Foo()", "app.a.Foo"),
        ("from .a import Foo", "Foo()", "app.a.Foo"),
        ("from .sub.b import Baz", "Baz()", "app.sub.b.Baz"),
        ("from .sub import b", "b.Baz()", "app.sub.b.Baz"),
        ("from app.a import *", "Bar()", "app.a.Bar"),
        (
            "try:\n    from app.a import Foo\nexcept ImportError:\n    Foo = None",
            "Foo()",
            "app.a.Foo",
        ),
    ],
)
def test_import_forms_are_followed(tmp_path, statement, use, expected):
    assert outside(tmp_path, f"{statement}\n\ndef unit():\n    return {use}\n") == [expected]
    local = statement.replace("\n", "\n    ")
    if "*" not in statement:
        assert outside(tmp_path, f"def unit():\n    {local}\n    return {use}\n") == [expected]


def test_relative_import_from_a_parent_package(tmp_path):
    source = "from ..a import Foo\nfrom .. import a\n\ndef unit():\n    return Foo, a.helper\n"
    assert outside(tmp_path, source, "app/sub/main.py") == ["app.a.Foo", "app.a.helper"]


@pytest.mark.parametrize(
    "init",
    [
        "from .core import run, Engine as Motor\n",
        "from pkg.core import *\nfrom pkg.core import Engine as Motor\n",
        "from .api import run, Motor\n",
        "from . import core, api\nfrom .api import *\n",
    ],
)
def test_reexports_lead_to_the_definition(tmp_path, init):
    files = {
        "pkg____init__": init,
        "pkg__core": "class Engine: ...\ndef run(): ...\n",
        "pkg__api": "from pkg.core import run, Engine as Motor\n",
    }
    source = "import pkg\nfrom pkg import run\n\ndef unit():\n    return run(pkg.Motor)\n"
    found = project(tmp_path, {"main.py": source, **_paths(files)}).definitions("main")
    assert names(found[DefinitionId("main", "unit")].outside) == ["pkg.core.Engine", "pkg.core.run"]


def _paths(files):
    init = "pkg/__init__.py"
    return {
        init if "init" in name else name.replace("__", "/") + ".py": files[name] for name in files
    }


def test_function_named_like_its_module(tmp_path):
    files = {
        "pkg/__init__.py": "from .load import load\n",
        "pkg/load.py": "def load(): ...\ndef other(): ...\n",
    }
    source = "from pkg import load\nfrom pkg.load import other\n\ndef unit():\n    load(other)\n"
    found = project(tmp_path, {**files, "main.py": source}).definitions("main")
    assert names(found[DefinitionId("main", "unit")].outside) == ["pkg.load.load", "pkg.load.other"]


def test_variable_from_a_star_import_does_not_hide_a_definition(tmp_path):
    files = {
        "pkg/__init__.py": "from .a import *\nfrom .b import *\n",
        "pkg/a.py": "b = {}\nrun = None\n",
        "pkg/b.py": "def run(): ...\n",
    }
    source = "import pkg\n\ndef unit():\n    pkg.b.run()\n\ndef other():\n    pkg.run()\n"
    found = project(tmp_path, {**files, "main.py": source}).definitions("main")
    assert [names(definition.outside) for definition in found.values()] == [["pkg.b.run"]] * 2


def test_circular_reexports_end(tmp_path):
    files = {
        "x.py": "from y import *\nfrom y import f\n",
        "y.py": "from x import *\nfrom x import f\n",
    }
    source = "from x import f, g\n\ndef unit():\n    return f, g\n"
    found = project(tmp_path, {**files, "main.py": source}).definitions("main")
    assert found[DefinitionId("main", "unit")].outside == frozenset()


def test_libraries_builtins_and_variables_do_not_count(tmp_path):
    source = """
import json, torch.nn as nn
from collections import OrderedDict
from app.a import LIMIT, missing

class unit(nn.Module):
    def run(self):
        return json.loads("1"), OrderedDict(), len([LIMIT, missing]), nn.Linear(1, 2)
"""
    assert definition(tmp_path, source).outside == frozenset()


def test_library_named_like_a_module_of_the_package(tmp_path):
    source = "from celery import Celery\nimport celery\n\ndef unit():\n    return Celery, celery.Celery\n"
    assert outside(tmp_path, source, app__celery="class Celery: ...\n") == []
    init = "import celery\n\ndef unit():\n    return celery.Celery\n"
    assert outside(tmp_path, init, "app/__init__.py", app__celery="class Celery: ...\n") == []


def test_scripts_find_their_neighbours(tmp_path):
    files = {"tools/lib.py": "def f(): ...\n", "tools/queue.py": "class Queue: ...\n"}
    source = "from lib import f\nfrom queue import Queue\n\ndef unit():\n    return f, Queue\n"
    found = project(tmp_path, {**files, "tools/run.py": source}).definitions("tools.run")
    assert names(found[DefinitionId("tools.run", "unit")].outside) == ["tools.lib.f"]


def test_each_definition_counts_once_and_not_itself(tmp_path):
    source = """
from app.a import Foo, helper
import app.a as again

class unit(Foo):
    @helper
    def run(self, foo=Foo()):
        again.Foo(); helper(); unit(); again.helper()
"""
    assert outside(tmp_path, source) == ["app.a.Foo", "app.a.helper"]


def test_definitions_of_the_same_file_do_not_count(tmp_path):
    source = "from app.a import Foo\n\nclass Near: ...\ndef near(): ...\n\nclass unit(Near):\n    x = [Foo, near()]\n"
    assert outside(tmp_path, source) == ["app.a.Foo"]


@pytest.mark.parametrize(
    "body",
    [
        "def unit(helper): return helper()",
        "def unit(*, x, **helper): return helper",
        "def unit():\n    helper = 1\n    return helper",
        "def unit():\n    for helper in []: print(helper)",
        "def unit():\n    with open('f') as helper: print(helper)",
        "def unit():\n    try: ...\n    except OSError as helper: print(helper)",
        "def unit(x):\n    match x:\n        case {'k': 1, **helper}: print(helper)\n        case [*helper]: print(helper)",
        "def unit():\n    if (helper := 1): return helper",
        "def unit():\n    def helper(): ...\n    return lambda: helper()",
        "def unit(): return [helper for helper in []]",
        "def unit(): return lambda helper: helper",
        "class unit:\n    helper = 1\n    x = helper",
        "class unit:\n    def helper(self): ...\n    def run(self): return self.helper()",
    ],
)
def test_local_names_hide_imported_ones(tmp_path, body):
    assert outside(tmp_path, f"from app.a import helper\n\n{body}\n") == []


@pytest.mark.parametrize(
    "body",
    [
        "class unit:\n    helper = 1\n    def run(self): return helper()",
        "def unit():\n    global helper\n    helper = helper()",
        "def unit(): return dict(helper=1), helper",
        "def unit():\n    x = [helper for helper in []]\n    return helper()",
        "async def unit():\n    async def inner(): await helper()\n    return inner",
        "def unit(): return f'{helper()}'",
        "if True:\n    def unit(): return helper()",
    ],
)
def test_names_that_are_not_local_count(tmp_path, body):
    assert outside(tmp_path, f"from app.a import helper\n\n{body}\n") == ["app.a.helper"]


ANNOTATED = """
from typing import TYPE_CHECKING, Annotated, Literal
from app.sub.b import helper as check

if TYPE_CHECKING:
    from app.a import Foo, Bar
    from app.sub.b import Baz

class unit:
    field: "list[Foo]"

    def run(self, bar: Bar | None, kind: Literal["Foo", "check"]) -> Annotated["Baz", check(), "Bar"]:
        text: str = "check"
"""


def test_names_in_annotations_can_be_switched_off(tmp_path, monkeypatch):
    in_annotations = ["app.a.Bar", "app.a.Foo", "app.sub.b.Baz", "app.sub.b.helper"]
    assert outside(tmp_path, ANNOTATED) == in_annotations
    plain = "from app.a import Foo\n\ndef unit(kind: 'Literal[\"Foo\"]' = 'Foo'): ...\n"
    assert outside(tmp_path, plain) == []
    monkeypatch.setattr(definition_usage, "COUNT_ANNOTATIONS", False)
    assert outside(tmp_path, ANNOTATED) == []
    both = "from app.a import Foo, Bar\n\ndef unit(foo: Foo) -> Bar:\n    return Bar()\n"
    assert outside(tmp_path, both) == ["app.a.Bar"]


def test_overloads_are_one_definition(tmp_path):
    source = "from app.a import Foo, Bar\n\ndef unit(x: Foo): ...\ndef unit(x: Bar): ...\n"
    found = definition(tmp_path, source)
    assert (names(found.outside), found.line) == (["app.a.Bar", "app.a.Foo"], 3)


@pytest.mark.filterwarnings("error")
def test_unusual_files_do_not_fail(tmp_path):
    source = (
        "from app.a import helper\nfrom broken import x\n\ndef unit():\n    x('\\d')\n    return "
    )
    long_sum = " + ".join(["helper()"] * 900)
    assert outside(tmp_path, source + long_sum, broken="def (\n") == ["app.a.helper"]


def test_file_the_parser_gives_up_on_is_skipped(tmp_path, monkeypatch):
    def give_up(source):
        raise RecursionError

    monkeypatch.setattr(definition_usage.ast, "parse", give_up)
    assert project(tmp_path, LIBRARY).definitions("app.a") == {}
