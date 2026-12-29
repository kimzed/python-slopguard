# slopguard

A Claude Code Stop hook that keeps Claude from finishing a turn while the code contains AI slop:

- **too complex:** complexity, argument count, statements, and nesting in changed files (ruff);
- **too long:** files over a line limit;
- **type slop:** deeply nested annotations and wide tuples in signatures and type aliases;
- **types that hide what is inside:** a plain `pd.DataFrame`, `np.ndarray` or `Any` in a signature, class field or type alias, or no type at all;
- **dead code:** unused imports and arguments, and unreachable code, anywhere in the configured paths (vulture). Unused functions and classes are reported [in CI](#check-pull-requests-in-ci), not at every turn;
- **copy-paste:** duplicated blocks that involve a changed file (PMD CPD);
- **coupling:** files that import too many of the project's other files, import cycles, and functions or classes that depend on too many others (pyscn).

When a check fails, the hook exits 2 and Claude gets a short list of what to fix. After one fix attempt it lets Claude stop, so it can never loop.

## Install

slopguard is not on PyPI; install it with uv straight from GitHub. The pinned ruff 0.16.9, vulture 2.16, and pyscn 1.35.0 come with it.

**As a global tool (recommended).** One install serves every project, and `slopguard` lands on `PATH`:

```sh
uv tool install git+https://github.com/kimzed/python-slopguard
uv tool install git+https://github.com/kimzed/python-slopguard@<commit-or-tag>   # pin a version
uv tool upgrade slopguard                                                        # later
```

**As a dev dependency of one project.** Everyone working on the repo gets the same version from the lock file:

```sh
uv add --dev git+https://github.com/kimzed/python-slopguard
uv run slopguard init
```

`slopguard` is then not on `PATH` outside `uv run`, so after `init`, put `uv run` in front of both hook commands in `.claude/settings.json`: `uv run slopguard hook stop` and `uv run slopguard hook prompt || true`.

**Without installing**, e.g. to try it: `uvx --from git+https://github.com/kimzed/python-slopguard slopguard doctor`.

### PMD (for the duplication check)

Duplication needs PMD 7.28.0 (pinned) and Java 8+ on `PATH`. PMD is not on PyPI: download
<https://github.com/pmd/pmd/releases/download/pmd_releases/7.28.0/pmd-dist-7.28.0-bin.zip>, unzip it, and put its `bin/` on `PATH`. Without PMD, the duplication check is skipped with a warning (see `on_missing_tool`).

### pyscn (for the coupling check)

pyscn is installed with slopguard, so on most computers there is nothing to do. Two exceptions:

- **Intel Macs, and other systems pyscn has no build for:** slopguard installs without it, and the coupling check is skipped with a warning (see `on_missing_tool`).
- **Alpine, and older Linux such as Ubuntu 20.04 or Debian 11 (glibc before 2.34):** the installation fails. Install slopguard without pyscn instead; the coupling check is then skipped in the same way:

  ```sh
  echo "pyscn ; sys_platform == 'never'" > no-pyscn.txt
  uv tool install --overrides no-pyscn.txt git+https://github.com/kimzed/python-slopguard
  ```

## Set up a project

```sh
cd your-project
slopguard init     # adds slopguard.toml, a vulture whitelist, and the hooks
slopguard doctor   # checks ruff, vulture, pyscn, Java, and PMD versions
slopguard config show
```

**Recommended:** also run slopguard on your pull requests. Claude gets one attempt to fix a problem, so some can remain. And by default, unused functions are reported only there. See [Check pull requests in CI](#check-pull-requests-in-ci).

`init` never overwrites anything: it keeps existing settings (`slopguard.toml`, or `[tool.slopguard]` in `pyproject.toml`), whitelist, and hooks.
The generated `vulture_whitelist.py` exempts dead code that already exists, so only new dead code is reported.

## Configure

All settings live in `slopguard.toml`, next to `pyproject.toml`. Every key is optional: a missing key takes its default. `slopguard config show` prints the settings in use.

A misspelled key or a wrong value turns all checks off until you fix it. Run `slopguard doctor` after a change to see if the settings are valid. If Claude breaks the file, slopguard tells Claude to put it back.

You can also keep the settings in `pyproject.toml`, under `[tool.slopguard]`: `[edit]` is then `[tool.slopguard.edit]`. If both files have settings, only `slopguard.toml` is used.

Changes to these settings are ordinary diffs; review them in PRs.

```toml
exclude = ["tests/fixtures/*"]

[edit]
max_args = 5
existing_violations = "block"

[duplication]
enabled = false
```

**Lock your limits.** Claude could raise a limit instead of fixing the code. slopguard reports it when that happens. To also stop Claude from editing the file, add this to `.claude/settings.json`:

```json
"permissions": { "deny": ["Edit(/slopguard.toml)"] }
```

To change a limit, edit the file yourself and commit it.

### When the checks run

The hook runs when Claude tries to finish a turn. "Changed files" are the files that changed since your message, even if Claude already committed them, plus everything you have not committed yet. If no `.py` file changed, slopguard only looks at its settings. Outside a git repo, only dead code and duplication run: the `edit` limits, the types check, and the coupling check need git to know what changed.

### Check pull requests in CI

To keep slop out of your main branch, let GitHub run the checks on every pull request. This also reports functions, classes and variables that nothing uses, which by default Claude is not told about (see [`report_unused_code`](#dead_code-vulture)). Save this as `.github/workflows/slopguard.yml`:

```yaml
name: slopguard
on: pull_request
permissions:
  contents: read

jobs:
  slopguard:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v7
        with:
          fetch-depth: 0 # the whole history, to see what the pull request adds
      - uses: astral-sh/setup-uv@v10.4.2
      - name: Install PMD
        run: |
          curl -fsSL -o "$RUNNER_TEMP/pmd.zip" https://github.com/pmd/pmd/releases/download/pmd_releases%2F7.28.0/pmd-dist-7.28.0-bin.zip
          unzip -q "$RUNNER_TEMP/pmd.zip" -d "$RUNNER_TEMP"
          echo "$RUNNER_TEMP/pmd-bin-7.28.0/bin" >> "$GITHUB_PATH"
      - name: Run slopguard
        run: uvx --from git+https://github.com/kimzed/python-slopguard slopguard check --base "origin/$GITHUB_BASE_REF"
```

The check fails if the pull request adds a problem or loosens a limit. To block the merge as well, make the `slopguard` check required in the settings of your GitHub repo. The check also fails when you raise a limit on purpose, because slopguard can't know who decided it. If you agree with the change, merge anyway.

To run the same check on your own computer: `slopguard check --base main`.

### General

| Key | Default | Meaning |
|---|---|---|
| `exclude` | `[]` | Glob patterns (fnmatch, relative to the project root, e.g. `"migrations/*"`) excluded from every check. |
| `allow_suppression_comments` | `false` | Whether a `# noqa` comment can silence a finding. A comment like `def f(a, b, c, d, e):  # noqa: PLR0913` normally tells ruff to skip that line, which gives Claude an easy way to dodge a limit instead of fixing the code. With `false`, slopguard ignores these comments and the finding is reported anyway. Set `true` to let them work. Applies to the ruff limits (`max_complexity`, `max_args`, `max_positional_args`, `max_statements`, `max_nested_blocks`); the other checks have no suppression comments. |
| `max_findings` | `10` | Maximum findings listed in the report shown to Claude; the rest are summarized as "...and N more". |
| `instructions_to_claude_on_block` | `"Fix by refactoring. Do not add suppression comments."` | A line of instructions added at the end of the message Claude gets when slopguard blocks it, after the list of problems. Use it to tell Claude how you want problems fixed, e.g. `"Split long functions into smaller ones; never add # noqa."` |
| `on_missing_tool` | `"warn"` | What happens when PMD (duplication check) or pyscn (coupling check) is not installed. `"warn"`: skip that check, print a warning, and run the others as usual. `"skip"`: the same, without the warning. `"error"`: block Claude with a `missing-tool` finding until the tool is installed; Claude cannot fix this itself, so use it only if every machine has both tools. If you don't want one of these checks at all, set `duplication.enabled = false` or `coupling.enabled = false` instead. |

### `[edit]`: limits on changed files

These apply only to changed `.py` files. The first five are passed to ruff as the settings of the rule shown.

| Key | Default | Rule | Meaning |
|---|---|---|---|
| `enabled` | `true` | | Turns off every check in this table. |
| `max_complexity` | `6` | `C901` | Maximum cyclomatic complexity of a function: how many decisions it makes, not how long it is. It starts at 1 and adds 1 for each `if`, `elif`, `for`, `while`, `except`, and `match` case (`and`/`or` do not count). A 6-line function full of `if`s can fail this limit, and a 40-line function with no branches passes it (length is `max_statements`). |
| `max_args` | `4` | `PLR0913` | Maximum parameters in a function definition, positional and keyword-only. `self`/`cls`, `*args`, `**kwargs`, and names starting with `_` are not counted. |
| `max_positional_args` | `4` | `PLR0917` | Maximum positional parameters (keyword-only parameters after `*` are not counted), same exclusions as `max_args`. Lower it below `max_args` to push callers toward keyword arguments. |
| `max_statements` | `25` | `PLR0915` | Maximum statements in a function body, counting nested statements. |
| `max_nested_blocks` | `3` | `PLR1702` | Maximum depth of nested `if`/`for`/`while`/`try`/`with` blocks inside a function. |
| `max_file_lines` | `400` | `file-length` | Maximum lines in a file. |
| `max_annotation_depth` | `3` | `annotation-depth` | Maximum nesting of a type annotation or type alias: `list[int]` is 2, `tuple[list[str \| None], int]` is 3. Unions (`X \| None`, `Optional`), `Annotated`, and `Callable` parameter lists add no level. |
| `max_annotation_elements` | `7` | `annotation-size` | Maximum leaf types in one annotation: `dict[str, tuple[int, float]]` has 3. |
| `max_return_tuple` | `3` | `return-tuple` | Maximum elements of a `tuple[...]` in a return type or type alias (parameters are not checked; `tuple[int, ...]` is fine). |
| `existing_violations` | `"allow"` | | `"allow"`: report only new violations, so touching a legacy file does not force a rewrite of it. `"block"`: report every violation in a changed file. |
| `exclude` | `[]` | | Glob patterns excluded from these limits only. |

The last three limits cover what ruff has no rule for; the annotation checks push Claude toward a dataclass, `NamedTuple`, `TypedDict`, or Pydantic model instead of nested tuples and dicts.

### `[types]`: types that hide what is inside

`def clean(orders: pd.DataFrame) -> pd.DataFrame` passes mypy, but nobody knows which columns go in or come out. This check blocks it and makes Claude describe the data.

The check looks at parameters, return types, class fields, type aliases, and classes that inherit from a blocked type. Variables inside a function are not checked, so code can still read a file into a plain table before describing it.

For example, with a [pandera](https://pandera.readthedocs.io) schema:

```python
import pandera.pandas as pa
from pandera.typing import DataFrame


class Orders(pa.DataFrameModel):
    price: float = pa.Field(ge=0)


@pa.check_types
def clean(orders: DataFrame[Orders]) -> DataFrame[Orders]:
    return orders
```

With `@pa.check_types`, a missing `price` column or a negative price raises an error as soon as `clean()` is called.

For arrays, [jaxtyping](https://docs.kidger.site/jaxtyping/) does the same. Despite its name, it works with NumPy and PyTorch, without JAX:

```python
import numpy as np
from beartype import beartype
from jaxtyping import Bool, Float, jaxtyped


@jaxtyped(typechecker=beartype)
def score(
    prediction: Float[np.ndarray, "height width"],
    mask: Bool[np.ndarray, "height width"],
) -> float:
    return float(prediction[mask].mean())
```

`Float[np.ndarray, "height width"]` means a NumPy array of decimals with two axes, the height and the width. An axis name used twice must have the same size, so here the mask must be as large as the prediction. With the `@jaxtyped` line, a wrong shape or number type raises an error as soon as `score()` is called.

By default, only what a change adds is reported. To clean up a legacy project step by step, set `existing_violations = "block"`.

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Turns the whole check off. |
| `require_annotations` | `true` | Blocks parameters and return values without a type. Otherwise, leaving the type out would be an easy way around this check. `self`, `cls`, and functions that return nothing don't need one. Reported as `missing-annotation`. |
| `forbid_empty_schemas` | `true` | Blocks a schema without fields. `DataFrame[Orders]` looks described, but if `Orders` is an empty class, it says nothing about the data. Reported as `empty-schema`. |
| `existing_violations` | `"allow"` | `"allow"` reports only new problems. `"block"` reports every problem in a changed file. A messy file can take several turns to clean, because Claude sees at most `max_findings` problems at a time and gets one fix attempt per turn. |
| `exclude` | test files | Glob patterns of files to leave out. By default, `tests` folders, `test_*.py`, `*_test.py`, and `conftest.py`, because tests often create raw or broken data on purpose. Your own list replaces this one, so add the test patterns again if you want to keep them. |

**`[types.forbidden]`** is the list of blocked types, each with what Claude should write instead. Your entries are added to the default list:

```toml
[types.forbidden]
"myproject.RawTable" = "Use CleanTable instead"       # block one of your own types
"pandas.DataFrame" = "Use a patito model"             # change the advice of a default
"numpy.ndarray" = false                               # allow a default
"dict[]" = "Say what it holds, e.g. dict[str, int]"   # block only a plain `dict`
```

Blocked by default:

- **Tables:** pandas, GeoPandas, Polars, PySpark, DuckDB, and PyArrow
- **Arrays:** NumPy, PyTorch, and xarray
- **Settings objects:** `SimpleNamespace`, `argparse.Namespace`, and OmegaConf's `DictConfig`
- **Anything goes:** `Any` and `object` (`object` is fine in methods like `__eq__`)

`slopguard config show` prints the exact names and the advice for each one.

In this list, write a type's full name: `"pandas.DataFrame"`, not `"pd.DataFrame"`. In the code, slopguard recognizes both.

**`[types.wrappers]`** lists the types that say what is inside, such as `Float` in `Float[np.ndarray, "height width"]`. A blocked type is fine inside them. pandera, patito, jaxtyping, and `typing.Annotated` are included. To add your own: `"myproject.Described" = true`.

### `[dead_code]`: vulture

Runs over the whole of `paths` (not only changed files), because code usually becomes dead when its last caller in *another* file is removed.

When Claude builds something in steps, a new function is often not used yet. That is normal during the work, but before a merge everything should be connected. So by default:

- **When Claude finishes a turn,** only what is wrong right away is reported: unused imports, unused arguments, and unreachable code.
- **In CI,** with `slopguard check --base <ref>`, unused functions, classes, methods, and variables are reported too.

**Without the CI check, nobody is told about unused functions by default.** If you don't [check pull requests in CI](#check-pull-requests-in-ci), set `report_unused_code = "always"`.

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Turns the check off. |
| `paths` | `["src"]` | Directories or files to scan; missing ones are ignored. |
| `min_confidence` | `60` | Vulture's minimum confidence (0–100). Vulture rates unused functions, classes, methods, and variables 60%, unused imports 90%, and unused arguments and unreachable code 100%, so the default includes all of them; raise it to report fewer, surer cases. It applies at the end of a turn and in CI. |
| `report_unused_code` | `"ci"` | When to report functions, classes, methods, and variables that nothing uses. `"ci"`: only in `slopguard check`. `"always"`: also each time Claude finishes a turn. |
| `ignore_decorators` | `[]` | Decorator patterns whose functions are never reported, e.g. `["@app.route", "@pytest.fixture"]`. |
| `ignore_names` | `[]` | Name patterns never reported, e.g. `["test_*", "visit_*"]`. |
| `whitelist` | `"vulture_whitelist.py"` | Path of a file listing dead code that vulture should ignore. Dead code is checked across the whole project, so without this file, adding slopguard to an existing project would report old dead code that Claude never wrote. `slopguard init` creates the file for you, listing all dead code that exists at that moment: old dead code is tolerated, and only dead code added afterwards is reported. Edit it by hand: delete a line once you have removed that old code (so it is checked again), or add a line when vulture is wrong, e.g. a function only called by a framework. If the file does not exist, nothing is ignored. |

### `[duplication]`: PMD CPD

PMD scans all of `paths`, but a duplicated block is reported only when at least one of its copies is in a changed file, so old duplication does not block unrelated work.

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Turns the check off. |
| `paths` | `["src", "tests"]` | Directories to scan; missing ones are ignored. |
| `min_tokens` | `70` | Minimum length of a duplicated block, in tokens. Lower finds smaller copies and more noise. |
| `min_occurrences` | `3` | Minimum number of copies before it is reported. The default tolerates one copy-paste and blocks the third; set `2` to block any duplication. |
| `exclude` | `[]` | Glob patterns whose copies are ignored (and not counted toward `min_occurrences`). |

### `[coupling]`: pyscn

Coupling is how much the parts of a project depend on each other. The more a file depends on others, the more often a change elsewhere can break it, and the harder it is to test or reuse on its own.

Only the project's own files, classes, and functions count, never the standard library or installed packages. To turn off a single limit, set its `max_...` key to `0` or its `forbid_...` key to `false`.

By default, only what a change adds or makes worse is reported, so existing coupling does not block Claude. To clean up a legacy project step by step, set `existing_violations = "block"`: every coupling problem in a changed file is then reported.

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `true` | Turns the whole check off. |
| `paths` | `["src"]` | Directories or files that hold the project's own code; missing ones are ignored, and imports of anything else are not counted. Without a `src` directory, set it to your package, e.g. `["mypackage"]`. |
| `max_module_imports` | `5` | How many of the project's other files one file may import. A file that needs many others usually does several jobs and should be split. This is efferent coupling (Ce). Reported as `module-imports`. |
| `forbid_import_cycles` | `true` | Blocks imports that go in a circle: `orders.py` imports `customers.py`, which imports `orders.py`. Neither file can then be understood, tested, or reused without the other. The usual fix is to move what both need into a third file. Reported as `import-cycle`. |
| `forbid_unstable_imports` | `true` | Blocks a new import when the imported file is less stable than the file importing it. A file is stable when many files import it and it imports few itself. Example: `settings.py` is imported by 4 files, and `report.py` imports 5. If `settings.py` starts importing `report.py`, a change in any of those 5 files can reach everything that uses `settings.py`. The usual fix is to move the part you need into a stable file, or pass it in as an argument. The score is called instability: files it imports / (files it imports + files that import it), from 0 (stable) to 1 (unstable). Reported as `unstable-import`. |
| `unstable_import_tolerance` | `0.0` | To allow small differences, raise it: with `0.1`, a file at 0.50 may import one at 0.60, but not one at 0.65. |
| `max_module_importers` | `0` (off) | How many of the project's files may import one file. This is afferent coupling (Ca). Off by default, because a small shared file that many others import is often good design. Set a limit to catch a `utils.py` that everything ends up depending on. Reported as `module-importers`, in the file that adds the import. |
| `max_dependencies` | `5` | How many classes and functions from the project's other files one function or class may use. For example, a `train()` that calls `load_images()`, `split()`, `build_model()`, `fit()`, `evaluate()`, and `save_report()`, all from other files, uses 6 and is reported. The usual fix is to group the steps that belong together behind one function or class. Helpers in the same file don't count, and methods of a class count for the class as a whole. Inspired by CBO (coupling between objects), but it counts functions too, because much Python code has no classes. Reported as `dependencies`. |
| `existing_violations` | `"allow"` | `"allow"` or `"block"`: see above. |
| `exclude` | `[]` | Glob patterns of files to leave out. They are not checked, and importing or using them doesn't count. Example: `["*/tests/*"]` if your tests live inside `src`. |

## Details

**Changed files:**

- If you commit something yourself while Claude is working, it is checked too.
- If you stop Claude with Esc, its work is checked at the end of the next turn.

**CI:**

- If PMD or pyscn is not installed, `slopguard check` fails. To allow it, set `on_missing_tool = "skip"`.
- If your project is in a subfolder, add `working-directory: your-folder` to the last step of the workflow.

**Coupling:**

- Imports inside functions count too, so moving an import into a function doesn't get around a limit. Imports under `if TYPE_CHECKING:` don't count as imports.
- For `max_dependencies`, a name counts once, wherever it appears: calls, base classes, decorators, type annotations. Methods called on an object (`service.save()`) are not seen.
- A renamed or moved file, class, or function counts as new.
- Some imports can be missed when one repo holds several packages (`["api/src", "worker/src"]`), or when code says `from src.package import ...` and there is no `src/__init__.py`.
- Folders named `build`, `dist`, `env`, or `venv` are never checked.

**Types:**

- In `types.forbidden`, `*` matches any name: `"torch.*Tensor"`. `[]` at the end means only without brackets: `"dict[]"` blocks `dict`, but not `dict[str, int]`.
- Some ways around the types check are not seen: a type variable, or `from library import *`.
