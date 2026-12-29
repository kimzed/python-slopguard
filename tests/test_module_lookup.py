import ast
from importlib.util import find_spec
from pathlib import Path

import pytest
from conftest import commit_all
from test_coupling_metrics import OFF
from test_pyscn_coupling import run, write

from slopguard.checks.module_lookup import Modules, SourceFile

CELERY = "from celery import Celery\n\napp = Celery()\n"


def modules(tmp_path, files, root="src"):
    """The modules of a project, named from `root`, like pyscn does."""
    found = {}
    for path, text in files.items():
        file = tmp_path / root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(text if isinstance(text, bytes) else text.encode())
        name = path.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
        found[name] = SourceFile(name, Path(root, path))
    return Modules(tmp_path, found)


@pytest.mark.parametrize(
    "files",
    [
        {"app/__init__.py": "", "app/celery.py": "class shared_task: ...\n"},  # a package
        {"app/celery.py": CELERY + "shared_task = 1\n"},  # it imports the library itself
        {"app/celery.py": "app = 1\n"},  # there is nothing called shared_task in it
        {"app/celery.py": "shared_task = 1\n", "main.py": "import app.tasks\n"},
        {"app/celery.py": "shared_task = 1\n", "main.py": "from app import tasks\n"},
        {"app/celery.py": "shared_task = 1\n", "main.py": "from src.app import tasks\n"},
        {"app/celery.py": "shared_task = 1\n", "app/x.py": "from . import tasks\n"},
        {"celery.py": CELERY + "shared_task = 1\n"},  # at the import root
    ],
)
def test_library_named_like_a_module_nearby(tmp_path, files):
    source = "from celery import shared_task\n"
    found = modules(tmp_path, {**files, "app/tasks.py": source})
    assert found.find("celery", "app.tasks", ["shared_task"]) is None
    assert found.hide_library_imports()
    assert (tmp_path / "src/app/tasks.py").read_text() == "from _library_ import shared_task\n"
    assert not modules_again(tmp_path, found).hide_library_imports()


def modules_again(tmp_path, found):
    return Modules(tmp_path, {file.key: file for file in found.files.values()})


@pytest.mark.parametrize(
    ("files", "name", "expected"),
    [
        ({"tools/lib.py": "def f(): ...\n"}, "lib", "tools.lib"),  # a folder of scripts
        ({"tools/lib.py": "from other import *\n"}, "lib", "tools.lib"),
        ({"tools/lib/f.py": ""}, "lib", "tools.lib"),
        ({"tools/__init__.py": "", "lib.py": "f = 1\n", "tools/lib.py": ""}, "lib", "lib"),
        ({"tools/__init__.py": "", "tools/lib.py": "f = 1\n"}, "tools.lib", "tools.lib"),
        ({"tools/__init__.py": "", "tools/lib.py": "f = 1\n"}, "src.tools.lib", "src.tools.lib"),
    ],
)
def test_project_modules_are_still_found(tmp_path, files, name, expected):
    found = modules(tmp_path, {**files, "tools/run.py": f"from {name} import f\n"})
    assert found.find(name, "tools.run", ["f"]) == expected
    assert not found.hide_library_imports()


def test_only_library_imports_are_hidden(tmp_path):
    source = b"""\xef\xbb\xbffrom celery import (shared_task,
    chain)
import os, celery, app.celery as own; import celery.app  # celery
from app.celery import app
from . import celery as mine
def f():
    from celery.result import AsyncResult; import celery as c, json
    text = "from celery import x"
"""
    files = {
        "app/__init__.py": "",
        "app/celery.py": CELERY,
        "app/tasks.py": source.replace(b"\n", b"\r\n"),
    }
    assert modules(tmp_path, files).hide_library_imports()
    text = (tmp_path / "src/app/tasks.py").read_bytes().decode()
    assert (
        text.replace("\r\n", "\n")
        == """from _library_ import (shared_task,
    chain)
import os, _library_ as celery, app.celery as own; import celery.app  # celery
from app.celery import app
from . import celery as mine
def f():
    from celery.result import AsyncResult; import _library_ as c, json
    text = "from celery import x"
"""
    )
    ast.parse(text)


ALL_ON = {**OFF, "max_module_imports": 1, "forbid_import_cycles": True}
ALL_ON |= {"forbid_unstable_imports": True, "max_module_importers": 1, "max_dependencies": 1}
APP = {
    "app/celery.py": "from celery import Celery as Base\nfrom app import tasks, m1, m2\n\n\n"
    "class Celery(Base): ...\n\n\ndef shared_task(): ...\n",
    "app/tasks.py": "from app.m1 import A\n\n\nclass Task:\n    a = A\n",
    "app/main.py": "from app import celery, tasks\n",
    "app/m1.py": "class A: ...\n",
    "app/m2.py": "X = 1\n",
    "app/api/__init__.py": "",
    "app/api/users.py": "from app.tasks import Task\n",
}


@pytest.mark.skipif(find_spec("pyscn") is None, reason="no pyscn on this platform")
@pytest.mark.parametrize("has_init", [True, False])
@pytest.mark.parametrize(("root", "path"), [("src", "src"), (".", "."), (".", "app")])
def test_library_import_counts_for_no_limit(repo, has_init, root, path):
    write(repo / root, {**APP, **({"app/__init__.py": ""} if has_init else {})})
    commit_all(repo)
    task = "import {0}\nfrom {0} import Celery, shared_task\nfrom app.m1 import A\n\n\n"
    task += "class Task(Celery):\n    a = A, shared_task\n"
    write(repo / root, {"app/tasks.py": task.format("celery")})
    assert run(repo, **ALL_ON, paths=[path]) == []
    if has_init or path != "app":  # else pyscn takes `app` for the import root
        # The same change with the project's own module breaks every limit.
        write(repo / root, {"app/tasks.py": task.format("app.celery")})
        assert {finding.code for finding in run(repo, **ALL_ON, paths=[path])} == {
            "module-imports",
            "import-cycle",
            "unstable-import",
            "module-importers",
            "dependencies",
        }
