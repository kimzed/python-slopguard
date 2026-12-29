# slopguard: implementation plan

`slopguard` is a placeholder name. It is a reusable package that plugs into Claude Code hooks and pushes back on AI slop: over-complex functions, long files, dead code, copy-paste duplication, and coupling between modules. It lives in its own repo, is installed once, and is configured per project.

## 0. Rules for Claude Code when implementing this plan

1. Work milestone by milestone (section 9). Do not start a milestone before the previous one's acceptance criteria pass.
2. Anything listed in section 10 ("Verify before relying on it") must be checked against the tool's `--help` or current docs before use. Do not guess flags, config keys, or JSON schemas.
3. Every check must have a pytest test with a fixture that triggers it and one that does not.
4. Keep each check in its own file behind a common interface, so adding a check is one new file.
5. **Minimal custom logic.** Delegate to third-party tools and existing mechanisms (ruff, vulture, PMD, pyscn, git, Claude Code hooks) wherever they already do the job. slopguard is a thin adapter: build the tool's input, run the tool, turn its output into findings. Before adding logic, check whether a tool flag or feature already covers it. Agreed exceptions: annotation complexity (3.5), the coupling of classes and functions (3.6), and types that hide what is inside (3.7).
6. **Pin every external tool to an exact version** (section 8). Never loosen a pin to make something work; upgrade deliberately and rerun the tests.
7. Prefer the standard library. `tomllib` for config (Python 3.11+), `subprocess` for external tools, `xml.etree` for PMD output.

## 1. Goals and non-goals

**Goals**
1. One install, many projects. Behavior is controlled by config, not by editing scripts.
2. **Veto, not just feedback.** All checks run once, when Claude tries to finish (Stop hook). If anything fails, Claude is not allowed to finish until it is fixed. There are no per-edit checks.
3. Messages to Claude are short, actionable, and hard to game.

**Non-goals**
1. Pre-commit integration. The primary use is Claude Code hooks, with `slopguard check` in CI as a safety net (section 3.9).
2. Replacing the project's own lint setup (ruff and mypy stay where they are).
3. Auto-fixing code. The tool blocks, Claude fixes.
4. Supporting languages other than Python in v1.

## 2. Architecture

The checks run when Claude tries to finish a turn. A second hook only notes where the turn starts:

| Hook event | Command | Checks | Effect of exit 2 |
|---|---|---|---|
| Stop | `slopguard hook stop` | ruff limits, file length and types on changed `.py` files; dead code (what is wrong right away, section 3.3) and duplication on the project; new coupling between modules | Claude is not allowed to finish; stderr goes to Claude (verified in M0) |
| UserPromptSubmit | `slopguard hook prompt \|\| true` | none; notes the starting point (section 3.9) | never used: it would reject the user's message |

Flow: read hook JSON from stdin, load config, run enabled checks, collect `Finding` objects, print a capped report to stderr, and exit 2 if there are findings, otherwise 0. Because it only runs at the end, Claude can pass through messy intermediate states mid-refactor, and edits made any way (Edit, Write, or shell commands) are all caught.

"Changed files" come from git: what differs from the starting point of the turn (`git diff`), and untracked files. The starting point is a commit, `Context.base`; section 3.9 says which one, and "the last commit" elsewhere in this plan means that commit. Without one it is `HEAD`. The project can be a subdirectory of its repo: only changes inside it count, and `vcs.py` gives and takes paths relative to the project directory everywhere. Outside a git repo there is no changed-file list and no committed version to compare with, so the limits on changed files, the types check and the coupling check are skipped with a warning, while dead code and duplication run on everything.

**Existing violations** (`existing_violations` in `[edit]`, `[types]` and `[coupling]`, each for its own checks; `"block"` is for cleaning up a legacy project file by file). For the ruff limits and file length:
1. `"allow"` (default): run ruff on the file as committed (`git show <base>:./<path>`, empty for untracked files) and on the file as it is now, and report only violations that are new. A violation is identified by `(rule code, stripped text of the reported line)`, for example `("C901", "def load(path, cfg):")`, because line numbers shift between versions but the flagged `def` line rarely does. For file length: report only if the file is over the limit and longer than the committed version. Legacy files stay editable, and new slop is blocked.
2. `"block"`: report every violation in changed files, whatever was there before. Touching a legacy file forces a refactor first.

Early exits keep the hook cheap:
1. Exit 0 when no `.py` file changed and no setting became less strict; only the settings are read then.
2. Exit 0 when `stop_hook_active` is true (loop guard, see section 7, decision 5).

Tool binaries are resolved from slopguard's own environment, not `PATH`. `ruff`, `vulture` and `pyscn` are package dependencies, invoked via `ruff.find_ruff_bin()`, `sys.executable -m vulture` and `sys.executable -P -m pyscn`, so `uv tool install` brings everything except PMD (and pyscn on platforms it has no wheel for, section 8).

## 3. Checks

### 3.1 Stop: ruff limits (`checks/ruff_limits.py`)

`ruff check` on the changed `.py` files (and, in `"allow"` mode, on their committed versions), with only these rules selected and limits taken from slopguard's config:

1. C901: cyclomatic complexity (`max_complexity`)
2. PLR0913: too many arguments (`max_args`)
3. PLR0915: too many statements (`max_statements`). This counts statements, not lines.
4. PLR1702: too many nested blocks (`max_nested_blocks`). Still preview-only in ruff 0.16.
5. PLR0917: too many positional arguments (`max_positional_args`). Stable since ruff 0.16.

Starting defaults: complexity 6, args 4, positional args 4, statements 25, nesting 3. Treat them as tunable, not sacred. Ruff's own defaults for comparison: 10, 5, 5, 50, 5.

Design notes:
1. Always pass an explicit `--select C901,PLR0913,PLR0915,PLR1702,PLR0917`. Ruff 0.16 grew the default rule set from 59 to 413 rules.
2. Use `--isolated` plus inline `--config "key = value"` overrides (keys `lint.mccabe.max-complexity`, `lint.pylint.max-args`, `lint.pylint.max-statements`, `lint.pylint.max-nested-blocks`, `lint.pylint.max-positional-args`). This is deterministic across projects.
3. Enable PLR1702 with `--config "lint.preview = true" --config "lint.explicit-preview-rules = true"`, not the global `--preview`.
4. Use `--no-fix` and `--output-format json`. The current files are passed as paths; committed versions are piped in with `--stdin-filename <path> -`. Parse defensively: `code`, `filename` and `location` can be null.
5. Exit codes: 0 = clean, 1 = findings, 2 = config or internal error. Exit 2 is a tool error, never a finding.
6. `# noqa` handling: see section 7, decision 4.

### 3.2 Stop: file length (`checks/file_length.py`)

Count lines in each changed Python file and fail above `max_file_lines`. Pure Python, no dependency. The message should say what to do: split the module by responsibility.

### 3.3 Stop: dead code (`checks/vulture_dead.py`)

1. Run vulture on configured `paths` (default `src`, tests excluded) with `min_confidence = 60`. At 100% it would only report unused arguments and unreachable code, which misses the real slop (unused functions and classes). By default those are reported only by `slopguard check` (note 7).
2. Pass `--ignore-decorators` and `--ignore-names` (each a comma-joined list of globs) from config. The whitelist file is passed as an ordinary path argument next to the scanned paths.
3. Vulture needs the whole project to judge usage, which is why this runs at Stop.
4. Exit codes: 0 = clean, 3 = dead code found. 1 (invalid input, for example a syntax error) and 2 (bad arguments) are tool errors and must not be reported to Claude as findings.
5. There is no JSON output. Parse lines with a regex along the lines of `^(.+?):(\d+): (.+) \((\d+)% confidence(?:, \d+ lines?)?\)$`, and pin it with a test against real vulture output.
6. Scope: report dead code anywhere in `paths`. If Claude deletes the only caller of a helper in file A, the now-dead helper in unchanged file B must still be caught. Legacy dead code is exempted by vulture's own mechanism: `slopguard init` generates the whitelist with `vulture --make-whitelist`.
7. **What nothing uses yet** (`report_unused_code`). When Claude builds something in steps, a function without a caller is normal; at a merge everything should be connected. So with `"ci"`, the default, the Stop hook runs vulture with a confidence of at least 90: unused imports (90), unused arguments and unreachable code (100). `slopguard check` uses `min_confidence` as it is. `"always"` does that at Stop too. The case of note 6, a helper that lost its only caller, then also waits for CI. A project without CI should set `"always"`, as this repo does. Decided by the owner.

### 3.4 Stop: duplication (`checks/pmd_cpd.py`)

Engine is PMD CPD (chosen over jscpd because it reports each duplicated block once with all of its locations, so counting copies is trivial).

1. Run `pmd cpd --language python --format xml --minimum-tokens N --dir <path>` (repeat `--dir` per configured path; default `src` and `tests`), `min_tokens` default 70.
2. Exit codes: 0 = clean and 4 = duplications found; both mean "parse the XML". 5 = recoverable errors (for example a file PMD cannot lex): parse the XML as usual. The `<error>` elements are not surfaced: such files usually have a syntax error that Claude sees anyway, and checks have no warning channel for it. 1 (exception) and 2 (usage error) are tool errors, never findings. Do not use the deprecated `--skip-lexical-errors`.
3. Parse each `<duplication lines tokens>` element and count its `<file path line endline ...>` children.
4. Report only duplications with at least `min_occurrences` locations (default 3) that involve a changed file. New duplication always involves a file Claude touched, so this does not blame Claude for old code.
5. Deduplicate locations defensively by `(path, line)`: an older PMD issue reported the same block repeated in the XML.
6. Handle both XML shapes: PMD 7.3+ puts elements in the `https://pmd-code.org/schema/cpd-report` namespace, older versions do not.
7. Known limitation: `--ignore-identifiers` and `--ignore-literals` only work for Java and C++, so renamed copy-paste in Python is not detected.
8. PMD needs Java 8 or later. It is installed from the GitHub release zip or `brew install pmd`; there is no pip package. If Java or PMD is missing, behavior follows `on_missing_tool`.

### 3.5 Stop: annotation complexity (`checks/annotations.py`)

Nested tuples and dicts where a named structure belongs (`tuple[dict[str, list[int]], int]`). No ruff rule covers this, so slopguard walks the `ast` of each changed file itself, as `file_length` does. Findings: `annotation-depth` (`max_annotation_depth`, default 3), `annotation-size` (`max_annotation_elements`, default 7), and `return-tuple` (`max_return_tuple`, default 3).

1. Measured: argument and return annotations (sync and async), annotated assignments and class fields, and alias values in all three forms: `type X = ...`, `X: TypeAlias = ...`, and module-level `X = <generic subscript or | union>`.
2. Scoring matches flake8-annotations-complexity: `List[int]` is 2 and `Tuple[List[Optional[str]], int]` is 4. `X | None` adds no level, so `dict[str, list[int]] | None` is 3. `Annotated[T, ...]` scores as `T`, `Literal[...]` as 1, and string annotations are parsed and scored. Size counts leaf types, not generic heads.
3. `return-tuple`: a non-variadic `tuple[...]` with more than N elements in a return annotation or an alias value.
4. Every message ends with a hint to use a dataclass, NamedTuple, TypedDict or Pydantic model, "not with a type alias". Aliases are measured too, so moving the mess into an alias does not pass.
5. Not the flake8 plugin: tested at 0.2.0 on 2026-09-30, it scores depth the same way but misses all three alias forms and has no tuple-size rule, and it would add flake8 to the stack.
6. `existing_violations` works as in ruff_limits: the committed content is analysed too, and findings are matched by (code, line text).

### 3.6 Stop: coupling (`checks/pyscn_coupling.py`)

Engine is pyscn (`pyscn analyze --select deps --json --output - <paths>`). Between modules, from pyscn's import graph:
- `module-imports`: a module imports more than `max_module_imports` of the project's own modules (efferent coupling, Ce);
- `import-cycle`;
- `unstable-import`: a new import of a module that is less stable than the importing one, with instability = Ce / (Ce + Ca), both as they are after the change. `unstable_import_tolerance` allows a difference up to that number (compared after rounding, so that 0.70 to 0.80 is exactly 0.1);
- `module-importers`: more than `max_module_importers` modules import one module (afferent coupling, Ca), reported in the changed file that adds the import.

For classes and functions, from our own reading of the code (`checks/definition_usage.py`, with `checks/module_lookup.py` to find the module behind an import):
- `dependencies`: a top-level class or function uses more than `max_dependencies` of the project's classes and functions defined in other files. Inspired by CBO (coupling between objects), adapted to Python; not strict CBO (note 15).

Design notes:

1. By default compared with the last commit: a module over the limit is reported only if its Ce went up, a class or function only if its number went up, a cycle or an unstable import only if it needs an import that the last commit did not have. `coupling.existing_violations = "block"` leaves out the comparison (and the second pyscn run): then every problem that involves a changed file is reported, with one cycle per import of a changed file, the shortest. A changed module with too many importers is reported itself. It is a setting of its own, because coupling is spread over many files: "block" can make Claude redesign a part of the project because it touched one file. Outside a git repo there is no baseline, so the check is skipped, like the `[edit]` limits.
2. Everything is measured on two temporary copies of `paths`: one as it is now, one with the changed files rolled back to HEAD. The copy holds the `.py` files that git does not ignore. So both runs see the same conditions, git-ignored modules do not look like new imports, the project's pyscn settings do not apply, and nothing can be written in the project.
3. The copy has its own `.pyscn.toml`. It replaces pyscn's default excludes (tests, docs, migrations, testing...) with a pattern that matches nothing, because `paths` and `exclude` decide what is checked. It also bounds pyscn's search for a project root. Empty copies of `pyproject.toml` and the other root markers between the project directory and each path let pyscn find roots such as `backend/`.
4. Cycles are computed from `direct_dependencies`, not read from pyscn's `circular_dependencies`: that list leaves out imports inside functions, so hiding an import there would pass. A new import closes a cycle if its target leads back to the importing module; the shortest such chain is shown, and each set of modules is reported once.
5. Modules are matched between the two runs by path without `.py` or `/__init__.py`, so turning a module into a package keeps its baseline. A renamed file counts as new, as in the `[edit]` checks. So does a class or function that moves to another file or gets another name.
6. `exclude` is applied to the graph, not to the files pyscn reads, so an excluded `__init__.py` still resolves re-exports.
7. Ca and instability are derived from the graph after `exclude`, instead of read from pyscn; without `exclude` both agree (tested).
8. Why not pyscn for classes and functions: its CBO counts classes of outside libraries, its names do not say where a class comes from, and it does not count functions. Decided by the owner: only the project's own classes and functions count.
9. `definition_usage.py` takes module names and files from pyscn and follows names with `ast`: through every import form, `import *` and re-exports, but not through local variables, which hide an imported name. A definition counts once. It counts wherever its name appears: calls, base classes, decorators, default values, annotations. Files are parsed when needed: at Stop, only the changed files and what they import from.
10. **Open:** whether names used only in type annotations count. They do for now; the switch is `COUNT_ANNOTATIONS` in `definition_usage.py`. Note that fields of dataclasses and Pydantic models are annotations.
11. Units are top-level classes and functions; nested ones are part of them. Otherwise a class could lower its number by nesting. Code outside any class or function is not measured.
12. Known limitations of the module limits, from pyscn: with several `paths` that do not share an import root, some absolute imports are not resolved and coupling is missed; so are `from src.x import y` imports without a `src/__init__.py`, and imports in a package without `__init__.py` that is itself in `paths` and has subpackages with one; directories named `build`, `dist`, `env` and `venv` are skipped; `importlib` calls are not seen. So are files pyscn cannot parse, such as those with Python 3.14 t-strings. What to do: give `paths` that share one import root, like `["src", "tests"]`, and for a package without `__init__.py`, name the folder that contains it. `max_dependencies` does not miss `from src.x import y`: it looks up modules itself.
13. Known limitations of `max_dependencies`: attributes of objects (`service.save()`) and aliases by assignment are not followed; files must parse with the Python that runs slopguard.

14. **Libraries named like a project module.** For an import it does not know, pyscn looks next to the importing file and one folder up: with an `app/celery.py`, `from celery import shared_task` in `app/tasks.py` became an import of it. Its report cannot be corrected afterwards: the import may show up as one of whatever `app/celery/__init__.py` re-exports, and the file may also have a real import of that module. So `module_lookup.py` renames the library in that import statement, in the temporary copy, and pyscn runs again (only if there is such an import). An import is a library's if
    - the file it would find imports that name itself (`celery.py` with `from celery import Celery`), or
    - the file is a neighbour, and the folder is a package: it has an `__init__.py`, or some file imports from it as one or has a relative import in it, or
    - the file is a neighbour that has nothing by the imported names.

    The price: neighbours imported by bare name inside a package, which works only when a file of it is run as a script, are not counted. A missed import was preferred to a false block. In short: next to an `app/celery.py`, `from celery import ...` is the library, and only `from app.celery import ...` or `from .celery import ...` is that file. In a folder of scripts, without `__init__.py` and never imported as a package, `import helpers` does find the `helpers.py` next to it.

15. **No separate limit on classes.** There was a `max_class_coupling` (CBO: the project's other classes that one class uses, in the same file or not). The owner removed it on 2026-12-28, before any release: it and `max_dependencies` mostly measured the same thing. `max_dependencies` stayed because it covers functions too. What is lost is coupling between classes of the same file; strict CBO, which counts it, can come back if class-heavy projects need it. So the numbers of `max_dependencies` differ from the CBO of other tools.

**The defaults are the owner's starting values** (2026-12-28), to be tuned on real projects (M6): `max_module_imports` 5, `max_dependencies` 5, `forbid_import_cycles` and `forbid_unstable_imports` on, `unstable_import_tolerance` 0.0, `max_module_importers` 0 (off). Ready-made settings per type of project come later, data science / data first. This prints every number, over a limit or not, for a git repo; run it with slopguard's Python. There is no command for it on purpose.

```python
import sys
from pathlib import Path

from slopguard.checks.base import Context
from slopguard.checks.coupling_measures import measure
from slopguard.config import load_config

project = Path(sys.argv[1])
config = load_config(project)  # for another layout: config["coupling"]["paths"] = ["mypackage"]
modules, definitions = measure(Context(project, config, changed=None))
for module in modules.values():
    unstable = sum(modules[key].instability > module.instability for key in module.imports)
    ce, ca = len(module.imports), len(module.importers)
    print("module", module.name, ce, ca, round(module.instability, 2), unstable, sep="\t")
for (key, name), unit in definitions.items():
    print("definition", f"{modules[key].name}.{name}", len(unit.outside), sep="\t")
```

Columns for modules: Ce, Ca, instability, imports of less stable modules. For classes and functions (`definition`): classes and functions used from other files (`max_dependencies`).

### 3.7 Stop: types that hide what is inside (`checks/hidden_types.py`)

A signature with `pd.DataFrame` passes mypy strict and ruff, but does not say which columns there are. Findings: `forbidden-type`, `bare-type` (a wrapper without its brackets), `empty-schema`, `missing-annotation`. Ruff's banned-api (TID251) has the same "name + message" format, but bans the name everywhere, also in `pd.DataFrame(...)` calls and inside jaxtyping, so it does not fit. slopguard depends on none of the libraries: it reads code with `ast`.

1. The default list is `default_types.py`, one line per entry. `[types.forbidden]` is merged with it by name: a string adds or replaces, `false` removes. A name without a dot that is not a builtin, `false` for something not on the list, and other values are config errors. A builtin needs no module: `"dict" = "Use a dataclass"`. Plain `dict` is not on the default list, because `dict[str, int]` is fine; `"dict[]"` blocks only the one without brackets.
2. `wrappers` is a table like `forbidden`, not a list: lists in this config replace the default, so a project that adds one wrapper would have to copy the others. `false` takes a default wrapper off. pandera's own `GeoSeries` is left out of the defaults, because a bare `geometry: GeoSeries` is the normal way to write a field of a pandera schema.
3. A name matches a type of the same name in the same package or deeper in it, ignoring leading underscores: `numpy.typing.NDArray` is defined in `numpy._typing._array_like`. `*` works only in the last part of a name: `torch.*Tensor`, not `*.DataFrame`, which is accepted but matches nothing. Checked for every default against the installed libraries. For a type of the project, the definition is looked up instead, so two classes of the same name are told apart.
4. `name_lookup.py` follows names through imports, re-exports and `import *`; the coupling check uses the same code. So a type is recognized however it is imported (`pd.DataFrame`, `from pandas import DataFrame as DF`), also in quotes and inside other types (`dict[str, Any]`, `list[pd.DataFrame] | None`), and a new signature that uses an old `Table = pd.DataFrame` of another file is reported too. `project_files.py` gives it the project's files, now or at the last commit. It finds modules by path, from the folders around the importing file and their `src`, so this check does not need pyscn.
5. Places are parameters, return types, class fields, type aliases and base classes (`type_places.py`). Fields include `self.x: T = ...` in a method, aliases include `NewType`. Also those of nested functions; not variables of modules and functions.
6. Compared with the last commit, unless `types.existing_violations` is `"block"`. A violation is known by its place and type ("parameter `x` of `load`"), not by the text of the line as in `[edit]`, because adding a parameter to a one-line signature would make all of the line new. So a renamed function, class or file counts as new.
7. A return type is only required if the function returns or yields a value, or has only `...` as its body.
8. A schema is empty if the class and its bases in the project have no annotated fields, and it is made from a known schema class (pandera, patito, pydantic, TypedDict, NamedTuple) or has nothing in it at all. An unknown library base class counts as having fields. In `Annotated`, only if there is a forbidden type in it: `Annotated[int, Marker]` is something else.
9. Test files are excluded by default: they make raw and broken data on purpose, and pytest's fixtures and tests are commonly written without types.
10. Known ways around it: a type variable bound to a table, `Annotated[pd.DataFrame, "a table"]`, `DataFrame[Any]`, and names from `from library import *` or imported inside a function.
11. `X[]` in the list is reported only without brackets, and what is in them is still read: `RDD[int]` is fine, `RDD[Row]` is not. That is the difference with a wrapper, which hides what is in its brackets. `X` and `X[]` are one entry, so a project turns it off with either. Not on the list: `pyspark.sql.Column`, since nothing better can be written.
12. `object` is on the list because it is the easy way around `Any`. It is fine in the methods that Python itself calls with objects of any type (`TAKE_ANYTHING` in `type_places.py`): comparisons, `__contains__`, `__exit__`, descriptors, copying and pickling, and a few more. Not in `__init__` or `__call__`, whose types the author chooses.
13. The text for `geopandas.GeoDataFrame` also asks for the CRS: coordinates in the wrong CRS are still valid numbers, so nothing fails. In pandera it is part of the field: `geometry: GeoSeries[Geometry] = pa.Field(dtype_kwargs={"crs": "EPSG:4326"})`. It is only advice: a schema without a CRS passes.
14. **Subclasses.** `class Table(pd.DataFrame)` is reported at the class, once: not where `Table` is used, and not for a class made from `Table`. Decided after looking at how 68 libraries subclass these types:
    - Only the base itself counts, not what is in its brackets. `Iterator[DataFrame]`, `GroupBy[DataFrame]` and `TypeDecorator[Any]` are common and right as a base. The price: `class Config(dict[str, Any])` passes, while the alias `Config = dict[str, Any]` does not. An empty schema in a wrapper is reported.
    - Methods or annotated attributes do not make a table or array described: they are not columns or axes. The subclasses in libraries (`Quantity`, `MetaTensor`, `TVTensor`) add behaviour, and their shape is as hidden as before.
    - `SimpleNamespace`, `argparse.Namespace` and `DictConfig` are described by annotated fields, in the class, in a base in the project, or as `self.x: T` in a method. `rate = 0.1` without a type does not count, as in schemas.
    - `object` is fine as a base, `Any` is not.
    - A class that the project itself lists is not reported. That is how to keep one: in `wrappers` if it takes a schema in brackets, or in `forbidden`, for example `"myproject.Image" = "Write Float[Image, 'height width']"`, so that each use must be described.
    - It holds for every entry on the list, also the project's own. So an entry for a base class that is meant to be inherited from, like `torch.nn.Module`, reports each new model.

### 3.8 Stop: settings that became less strict (`settings_change.py`, `strictness.py`)

Raising `max_complexity` from 6 to 60 is easier than fixing a function. The effective settings are compared with those of the starting point, so it does not matter who changed the file or how, nor whether a `.py` file changed. Findings: `loosened-setting` and `broken-settings`.

1. Both sides are merged with the defaults first. So deleting the file, an empty `slopguard.toml` that takes over from `pyproject.toml`, and a move between the files need no rule of their own.
2. No settings in either file at the last commit is a first set-up: nothing is reported, whatever the new settings are. The same without a commit, outside git, and if the settings of the last commit were invalid, because no check could run with them.
3. Settings that were valid and are not any more are one finding, `broken-settings`, because every check is skipped then.
4. The findings are apart from the others in the report: not capped by `max_findings` (which may itself be the loosened setting) and without `instructions_to_claude_on_block`, which is about code. The text leaves alone what the user changed or asked for. Like all findings they block once per turn, until the setting is back or committed.
5. `RULES` in `strictness.py` has a rule for each setting, and a test fails for a setting without one. Less strict is:
    - a higher limit; for the `max_` keys of `[coupling]`, `0` is the highest. Also a number out of its range (note 11), which can only be met next to one that was out of range before;
    - a lower `max_findings`, since Claude sees less of what is wrong;
    - a check or `forbid_`/`require_` switch that is off, `allow_suppression_comments` on, `"block"` to `"allow"`, `"error"` to `"warn"` to `"skip"`;
    - a new pattern in `exclude`, `ignore_names` or `ignore_decorators`, unless it is part of an old one (`src/a/*` of `src/*`). A pattern that moves from the general `exclude` to one section is fine, the other way round is not;
    - a folder of `paths` that is not under any of the new ones;
    - a type that is not blocked any more, or only without brackets; a new wrapper; and a wrapper of pandera or patito that is taken off, because plain `pandera.typing.DataFrame` and empty schemas are not reported then. Taking off `Float` or `Annotated` is stricter: the type in their brackets is reported.
6. A section that was off at the last commit checked nothing, so nothing in it can become less strict.
7. New names in the whitelist count too, also through another `whitelist` file: a line there is the quickest way past a dead-code finding. Names are compared, not lines, so running vulture again changes nothing. A whitelist that git does not know is not compared, unless the setting names another file than before.
8. `[tool.vulture]` in `pyproject.toml` does not apply any more (`--config` with an empty file). `ignore_names = ["*"]` there switched the check off, as did a syntax error in `pyproject.toml`. ruff and pyscn were already run without the project's own settings.
9. Not seen: the Stop hook itself taken out of `.claude/settings.json`; files hidden with `.gitignore`; the first set-up; a `slopguard.toml` that is a symbolic link or is not in git. Not reported, because it cannot be judged: another text in `instructions_to_claude_on_block` or in `types.forbidden`; a new folder in `dead_code.paths`, which checks more code but also counts what that code uses.
10. After Claude puts a limit back, the code is checked against it in the retry, but that no longer blocks. The next turn does.
11. Numbers out of their range are refused when the settings are read (`RANGES` in `config.py`), so all checks are off, as with any invalid setting. The range is what the tool accepts, and 0 or more for the rest. The earlier settings can have such a number, committed with a slopguard that took it: they are still compared, except for that number, so that it can be repaired and no other limit is loosened in the meantime.

### 3.9 What the checks compare with (`turns.py`, `history.py`, `review.py`)

Comparing with `HEAD` missed everything that Claude commits during the turn (issue #2).

**When a turn starts** (`turns.py`):

1. The UserPromptSubmit hook writes the time, the commit of every checkout (worktree) and those of the local branches to `<git common dir>/slopguard/<session_id>.json`. One file per session, because several can run in one repo. Files older than 30 days are removed.
2. The hook also fires for messages the user did not type, and nothing in its input tells them apart. An interrupted turn has no Stop. So a starting point stays until a Stop has let Claude finish.
3. If agents still run in the background at that Stop (`background_tasks`), the next starting point is that Stop, not the next message: they can commit in between.
4. The hook prints nothing and exits 0 whatever happens. `|| true`, because a slopguard from before this hook exits 2 on the unknown command, which rejects the user's message.
5. Without the hook or its file, everything is compared with `HEAD`, as before. `doctor` says so, and `init` adds the hook, started like the Stop hook (`uv run ...`).
6. Uncommitted work from before the message is still checked, so the starting point is a commit and not the state of the files.

**Which commits count** (`history.py`). Commits that arrive by pull, merge, rebase or checkout are not Claude's:

1. The reflogs of `HEAD` and of the local branches tell which commits were made here since: `commit`, `cherry-pick`, `revert`, `am`, and the steps of a rebase that write one. An unknown message counts as made here. So do commits that build on one made here.
2. The base is the newest commits of the current history that were not made here, together with where the line of work began. If those are several commits, `git merge-tree` joins them into a commit that no branch points to.
3. If the reflog is missing or does not lead to `HEAD`, everything since the starting point counts.
4. A worktree that was added during the turn starts where its own reflog does. If Claude works in another worktree of the same repo (`cwd`), it is checked too, besides `CLAUDE_PROJECT_DIR`.

**`slopguard check --base <ref>`** compares with `git merge-base <ref> HEAD`. It exits 1 for findings, and 2 if something could not be checked: no such ref, a shallow clone, settings that cannot be used, a tool that fails or is missing (unless `on_missing_tool` is `"skip"`). In a shallow clone it only works if `<ref>` is itself in the history, such as `HEAD^1` of GitHub's merge commit; otherwise git could find an older common commit. Settings that were already broken in `<ref>` are not compared, with a note, so that they can be repaired.

**Not seen at Stop:** commits left on a branch that is not checked out any more, or in a worktree that was removed; commits that leave no normal trace in the reflog (`git commit-tree`, a changed committer date); an interrupted turn followed by `/clear`; a hook or state file that was removed. CI sees all of these once they are in a pull request. **Counted though not Claude's:** what the user commits during the turn, squash merges and cherry-picks of others' work, and commits of another session in the same checkout.

## 4. Config

Config lives in `slopguard.toml`, next to `pyproject.toml`, or in the `[tool.slopguard]` table of `pyproject.toml`; built-in defaults fill in missing keys. The keys are the same, without the prefix `tool.slopguard`. The file of its own is there because people can forbid Claude to edit it, while `pyproject.toml` stays open for dependencies. If both have settings, only `slopguard.toml` counts, and the hook, `config show`, `doctor` and `init` say so. `slopguard config show` prints the merged result.

```toml
exclude = ["**/migrations/**"] # applies to every check, unioned with section excludes
allow_suppression_comments = false #  false: Claude cannot silence findings with # noqa
max_findings = 10             # cap per report; the report ends with "...and N more"
on_missing_tool = "warn"      # "warn" | "skip" | "error"
instructions_to_claude_on_block = "Fix by refactoring. Do not add suppression comments."

[edit]         # limits for changed files, checked at Stop
enabled = true
max_complexity = 6
max_args = 4
max_positional_args = 4
max_statements = 25
max_nested_blocks = 3
max_file_lines = 400
max_annotation_depth = 3      # List[int] is 2
max_annotation_elements = 7   # leaf types in one annotation
max_return_tuple = 3          # elements of a tuple in a return type or alias
existing_violations = "allow" # "allow": block only new violations | "block": block any
exclude = []                  # e.g. ["tests/**"] if tests should be exempt

[dead_code]    # Stop
enabled = true
paths = ["src"]
min_confidence = 60
report_unused_code = "ci"     # unused functions, classes, variables: "ci": only in `slopguard check` | "always": at Stop too
ignore_decorators = ["@app.*", "@router.*"]
ignore_names = []
whitelist = "vulture_whitelist.py" # generated by `slopguard init`

[duplication]  # Stop
enabled = true
paths = ["src", "tests"]
min_tokens = 70
min_occurrences = 3
exclude = []

[coupling]     # Stop, compared with the last commit
enabled = true
paths = ["src"]
max_module_imports = 5        # the project's own modules that one module may import (Ce); 0 = off, as for all max_ keys here
forbid_import_cycles = true
forbid_unstable_imports = true # no new import of a module less stable than the importing one
unstable_import_tolerance = 0.0 # how much less stable it may be, from 0 to 1
max_module_importers = 0      # modules that may import one module (Ca); off unless a project sets it
max_dependencies = 5          # classes and functions of other files that one class or function may use
existing_violations = "allow" # as in [edit]
exclude = []                  # modules neither reported nor counted

[types]        # Stop, changed files, compared with the last commit
enabled = true
require_annotations = true    # leaving the type out is no way around the check
forbid_empty_schemas = true
existing_violations = "allow" # as in [edit]
exclude = ["tests/*", "*/tests/*", "test_*.py", "*/test_*.py", "*_test.py", "conftest.py", "*/conftest.py"]

[types.forbidden] # merged with the default list
"myproject.RawTable" = "Use CleanTable instead" # added; the text is what Claude is told
"numpy.ndarray" = false       # one default off

[types.wrappers] # a forbidden type is fine in their brackets; merged too
"myproject.Described" = true
```

Config is validated on load, and unknown keys are an error with a clear message (typos should not silently disable a check).

**Config is for humans.** Claude can raise a limit instead of fixing the code, so a setting that became less strict is reported (section 3.8). Locking the file is up to the user: the README shows the permission rule, and slopguard never adds one.

## 5. CLI

1. `slopguard hook stop` and `slopguard hook prompt`: the hook entry points (read JSON on stdin).
2. `slopguard init`: write a starter `slopguard.toml` (only if the project has no settings yet, there or in `pyproject.toml`; the default list of types is not copied into it, so that later improvements reach the project), generate the vulture whitelist with `--make-whitelist`, and merge the hook entries into `.claude/settings.json` without overwriting existing ones. The Stop entry gets an explicit `timeout` large enough for PMD's JVM start-up on a big repo.
3. `slopguard doctor`: check that ruff, vulture, pyscn, Java, and PMD are installed and report versions, and print install hints for anything missing (PMD: GitHub release zip or `brew install pmd`).
4. `slopguard config show`: print the effective config.
5. `slopguard check --base <ref>`: check what a branch adds, for CI (section 3.9).

## 6. Repo layout

```
slopguard/
  pyproject.toml             # requires-python >= 3.11 (tomllib); deps: ruff==0.16.9, vulture==2.16, pyscn==1.35.0
  uv.lock                    # committed; locks dev dependencies
  README.md
  CLAUDE.md                  # short project notes for Claude Code
  src/slopguard/
    cli.py                   # argument parsing, subcommands
    config.py                # load slopguard.toml or pyproject.toml, merge with defaults, validate
    strictness.py            # for each setting, when it became less strict
    settings_change.py       # compares the settings with those of the base
    default_types.py         # the default list of types that hide what is inside
    hooks.py                 # what Claude Code and CI run: stdin JSON, exit codes
    turns.py                 # where each turn started, kept in .git
    history.py               # what to compare with, from the reflog or for a branch
    review.py                # settings and code compared with a base, for hooks and CI
    report.py                # Finding dataclass, formatting, caps
    vcs.py                   # changed files and earlier content via git
    init.py                  # settings.json merge
    checks/
      base.py                # Check protocol: run(path, before, after, cfg) -> list[Finding]
      registry.py            # which checks run, given the config
      file_checks.py         # the checks that read the changed files one by one
      ruff_limits.py
      file_length.py
      annotations.py
      vulture_dead.py
      pmd_cpd.py
      pyscn_coupling.py      # the coupling limits
      coupling_measures.py   # the numbers they apply to, now and at the last commit
      definition_usage.py    # which classes and functions each one uses
      module_lookup.py       # which module an import finds, or whether it is a library's
      name_lookup.py         # where a name leads, through imports and re-exports
      hidden_types.py        # types that hide what is inside
      annotation_reader.py   # what is wrong with an annotation
      type_places.py         # parameters, return types, fields, aliases
      type_names.py          # whether a type is one of the listed names
      schema_fields.py       # whether a schema class is empty
      project_files.py       # the project's modules by path, now or at the last commit
  tests/
    fixtures/                # slop samples, clean samples
      hooks/                 # real hook JSON captured by the M0 probe
    test_config.py
    test_settings_file.py    # slopguard.toml and pyproject.toml
    test_strictness.py       # setting by setting
    test_settings_change.py  # against the last commit, at Stop
    test_hooks.py
    turns_helper.py          # plays the user, Claude and others in a git repo
    test_turns.py            # when a starting point moves on, worktrees, sessions
    test_turn_commits.py     # commits made here, and those that arrive
    test_branch_check.py     # slopguard check, in checkouts like those of GitHub Actions
    test_ruff_limits.py
    test_file_length.py
    test_annotations.py
    test_vulture_dead.py
    test_pmd_cpd.py          # includes captured PMD XML samples
    test_pyscn_coupling.py   # imports and cycles
    test_coupling_metrics.py # stability, importers, classes and functions
    test_definition_usage.py
    test_module_lookup.py
    test_hidden_types.py
    test_project_files.py    # the same, through other files of the project
    test_default_types.py    # entries of the default list
    test_legacy_cleanup.py   # existing_violations = "block" for types and coupling
    test_subclasses.py       # classes that inherit from a hidden type
    test_subdirectory.py     # a project that is not at the top of its repo
```

## 7. Open decisions

Each decision has a recommendation; confirm or override before the milestone that needs it.

1. Are tests exempt from the `[edit]` limits? Recommendation: exempt from `max_args` and `max_statements` only (fixtures and parametrized tests legitimately grow), keep complexity and nesting.
2. Exact default for `max_file_lines`. Recommendation: keep 400 and tune in M6.
3. Two-tier duplication rule: also flag pairs (2 copies) when the block is very large (for example 150+ tokens)? Recommendation: off in v1.
4. `allow_suppression_comments`. Recommendation: `false` so suppression is a deliberate human act in config, pending confirmation of what `--ignore-noqa` covers (section 10).
5. Stop-hook loop policy. Recommendation: when `stop_hook_active` is true (one fix attempt already made), print the remaining findings and exit 0 instead of blocking again.
6. Distribution. Recommendation: installed CLI only for v1; a plugin wrapper after M6 (plugins can bundle hooks, see section 8).

## 8. Distribution

**Pinned versions.** Tool output formats and rule behavior change between releases (ruff 0.16 alone changed its default rules and JSON nullability), so every external tool is pinned to an exact version, and upgrades are deliberate: bump the pin, rerun the tests, commit.

| Tool | Pin | How it is enforced |
|---|---|---|
| ruff | `==0.16.9` | exact pin in `pyproject.toml` dependencies; installed with slopguard |
| vulture | `==2.16` | exact pin in `pyproject.toml` dependencies; installed with slopguard |
| pyscn | `==1.35.0` | exact pin in `pyproject.toml` dependencies, with an environment marker for the platforms that have a wheel (macOS arm64, Linux x86_64/aarch64, Windows AMD64). Elsewhere, e.g. on Intel Macs, slopguard installs without it and the check is a missing tool (`on_missing_tool`). Markers cannot express the libc, so on musl or glibc below 2.34 the install fails unless the user overrides the dependency (see the README) |
| PMD | `7.28.0` | not on PyPI, so it cannot be a dependency. slopguard stores the expected version as a constant, and `doctor` fails if `pmd --version` differs. The install hint gives the exact download: `https://github.com/pmd/pmd/releases/download/pmd_releases/7.28.0/pmd-dist-7.28.0-bin.zip` |
| Java | 8 or later | `doctor` checks `java -version`; any version ≥ 8 is accepted, since PMD is what we pin |
| Python | `>=3.11` | `requires-python` in `pyproject.toml` |
| dev tools (pytest) | locked | `uv.lock` committed for development |

Exact pins in `pyproject.toml` are what count: `uv tool install` resolves the package's declared dependencies and does not read `uv.lock`. Exact pins are fine here because slopguard is an installed tool, not a library other packages depend on.

1. Install with `uv tool install` from the git URL. Use the installed binary in hook commands, not `uvx` per call, to avoid startup cost on every stop.
2. `slopguard init` wires up a project in one command.
3. Optional later step: publish to PyPI.
4. Optional later step: a Claude Code plugin that bundles the hook definitions so they can be enabled without editing `settings.json`. Plugins can ship `hooks/hooks.json` and reference their own files via `${CLAUDE_PLUGIN_ROOT}`; whether a plugin can declare or install the slopguard CLI as a dependency is unconfirmed (section 10).

## 9. Milestones and acceptance criteria

0. **M0: hook probe.** Done (2026-09-30). A throwaway script, registered for PreToolUse, PostToolUse and Stop, logged stdin JSON and exited 2 when armed. The results are in section 10, and the fixtures are in `tests/fixtures/hooks/`. The probe has been deleted.
1. **M1: skeleton.** Done (2026-09-30). Package, CLI with `config show`, config loading from `[tool.slopguard]` in `pyproject.toml` merged with defaults, and validation.
   Acceptance: unit tests for default merging and unknown-key errors pass; `slopguard config show` runs from an installed tool; `pyproject.toml` pins ruff and vulture exactly, and `uv.lock` is committed.
2. **M2: Stop gate with limits.** Done (2026-09-30), including the live check. `hook stop`, `vcs.py` (changed files, committed content), `ruff_limits`, `file_length`, both `existing_violations` modes, the loop guard, and the no-changed-`.py` early exit.
   Acceptance, using the M0 Stop JSON on a temporary git repo:
   1. A changed file with slop returns exit 2 with a readable report, and a clean change returns exit 0.
   2. No changed `.py` file returns exit 0 without running ruff; `stop_hook_active: true` returns exit 0.
   3. In `"allow"` mode, a small change to a file with a pre-existing violation passes, and a change that adds a new violation is reported.
   4. In `"block"` mode, both are reported.
   5. Live check: with the hook registered in this repo, Claude is not allowed to finish while a slop file is present.
3. **M3: dead code.** Done (2026-09-30). `vulture_dead` added to the Stop gate.
   Acceptance: a fixture with an unused function is flagged, a decorator-ignored one is not, a whitelisted one is not, and a vulture tool error (exit 1 or 2) is not reported as a finding.
4. **M4: duplication.** Done (2026-09-30), tested against a real PMD 7.28.0. `pmd_cpd` with XML parsing for both namespace shapes and exit-code handling (0, 4, 5 parsed; 1, 2 errors).
   Acceptance: a fixture with three copies is flagged and one with two copies is not (at `min_occurrences = 3`).
5. **M5: ergonomics.** Done (2026-09-30). `init` (config, whitelist, hook), `doctor`, `max_findings` capping, missing-tool handling.
   Acceptance: `doctor` fails clearly when the installed PMD is not 7.28.0; `init` on a project with existing hooks (for example a user-level Stop sound hook) preserves them, `init` on a project with existing dead code produces a whitelist after which the Stop check is clean, and `doctor` reports a missing Java runtime clearly.
6. **M5b: annotation complexity.** Done (2026-09-30). `annotations` added to the `[edit]` group (section 3.5).
   Acceptance: depth, size and return-tuple limits are enforced on signatures, annotated assignments and all three alias forms; plain subscripts such as `x = data[0]` are not treated as aliases; both `existing_violations` modes work.
7. **M5c: coupling.** Done (2026-12-28), tested against the real pyscn 1.35.0. `pyscn_coupling` added (section 3.6), and the list of checks moved from `hooks.py` to `checks/registry.py`, since `hooks.py` was itself over `max_module_imports`.
   Acceptance: in a repo with a commit, a module going over the limit and a new cycle block the stop; existing ones do not, unless they get worse; moving an import into a function does not hide it; slopguard resolves and installs without pyscn where there is no wheel.
8. **M5d: more coupling metrics.** Done (2026-12-28). `forbid_unstable_imports`, `max_module_importers`, `max_class_coupling` (removed in M5f), `max_dependencies`, and `0` as "off" for every `max_` key of the table.
   Acceptance: each limit has a test that triggers it alone and one that does not, on a repo with a commit; what was already over a limit is reported only if it gets worse; each can be turned off separately; Ca and instability agree with pyscn; names are followed through every import form and re-exports.
9. **M5e: fixes before release.** Done (2026-12-28). Projects in a subdirectory of their repo were never checked, because `git status` prints paths from the top of the repo; libraries named like a project module counted as that module.
   Acceptance: each check that uses the changed files or the last commit gives the same result at the top of a repo and in a subdirectory; a library import counts for none of the coupling limits, while the same import of the project's own module does.
10. **M5f: the owner's coupling settings.** Done (2026-12-28). `max_class_coupling` removed (section 3.6, note 15) and the default limits set.
   Acceptance: no trace of the class limit in the config, the findings or the README; `init` writes the chosen defaults; slopguard's own code passes them.
11. **M5g: types that hide what is inside.** Done (2026-12-28). `hidden_types` added (section 3.7). The part of `definition_usage.py` that follows names moved to `name_lookup.py`, and `edit_limits.py` became `file_checks.py`: a sixth check in `registry.py` would have been over `max_module_imports`.
   Acceptance: every import form, quoted and nested uses, public and defining names, aliases and empty schemas in other files are recognized; wrappers pass and are reported without brackets; only what the change adds is reported; the lists can be extended, changed and reduced; the coupling numbers did not change.
12. **M5h: more types, and cleaning up legacy projects.** Done (2026-12-28). More entries on the default list, `X[]` for generics, and `existing_violations` for the types and the coupling check.
   Acceptance: each new entry is recognized by its public and its defining name; `RDD[int]` and `object` in `__eq__` pass; with `"block"` every old problem of a changed file is reported, also cycles through it, and none that only concerns unchanged files; `edit.existing_violations` works as before.
13. **M5i: README reviewed by the owner.** Done (2026-12-29). The approved texts are in the README; what they leave out of the old coupling and types notes is in sections 3.6 and 3.7. The default text for `GeoDataFrame` asks for the CRS.
   Acceptance: the code examples of the README run as described, and slopguard accepts them.
14. **M5j: subclasses of hidden types.** Done (2026-12-29). A class that inherits from a type on the forbidden list is reported (section 3.7, note 14).
   Acceptance: found through every import form and alias; `object`, settings with declared fields, and described tables pass; `existing_violations` applies.
15. **M5k: settings of their own, and loosened settings.** Done (2026-12-29). `slopguard.toml`, and a finding for each setting that became less strict since the last commit (section 3.8). Running the checks moved from `hooks.py` to `checks/base.py` and `registry.py`, to stay within `max_module_imports`.
   Acceptance: every setting has a rule and tests in both directions; it blocks without a changed `.py` file, whatever `max_findings` is; deleting, breaking or moving the settings is no way around it; a stricter setting, an unchanged move and a first set-up pass; `init` writes `slopguard.toml` only for a project without settings, and no permission rule.
16. **M5l: committed work, and CI.** Done (2026-12-29). The starting point of a turn and `slopguard check --base` (section 3.9), for issue #2.
   Acceptance: a bad file or a loosened limit that Claude commits blocks the stop, also after an interrupted turn, from a background agent, or in a worktree; what arrives by pull, merge, rebase or checkout does not; the prompt hook is silent and exits 0 on any input; with only the Stop hook all works as before; `check` never passes when it could not check.
17. **M5m: numbers out of range.** Done (2026-12-29). Refused when the settings are read (section 3.8, note 11).
   Acceptance: the lowest and highest value of each number work, one beyond does not; `doctor` reports it; earlier settings with such a number are still compared.
18. **M5n: unused code waits for the merge.** Done (2026-12-29). `report_unused_code` (section 3.3, note 7).
   Acceptance: a new unused function passes the Stop hook and fails `check --base`; with `"always"` it fails both; unused imports and unreachable code fail both; `min_confidence` works in both; `"always"` to `"ci"` is reported as less strict.
19. **M6: real-world trial.** Install in one real project, run for a week, and tune defaults from what actually fires, the coupling limits included.
20. **M7: settings per type of project.** Ready-made settings to start from, data science / data first.

## 10. Verify before relying on it

Checked against docs on 2026-09-30 (ruff 0.16.9, vulture 2.16, PMD 7.28.0). Re-check if the installed versions differ.

**Still unverified:**
1. Claude Code plugins (after M6): whether a plugin can declare or install an external CLI dependency.

**Verified by running the pinned tools (2026-09-30, during M2–M5):**
1. Ruff 0.16.9: inline `--config` overrides apply under `--isolated` (the project's own ruff config is ignored); stdin input works and reports the absolute `--stdin-filename`; `--ignore-noqa` overrides `# noqa`, file-level `# ruff: noqa`, and `# ruff: ignore[...]`; C901 behaves the same with and without `lint.preview`. PLR1702 reports the first nested block's line, not the `def` line.
2. Vulture 2.16: line format `path:LINE: message (NN% confidence[, N lines])`, pinned by `tests/fixtures/vulture_output.txt`. A syntax error prints a non-matching line (ignored) and exits 1, or 3 if dead code was also found. A missing path or whitelist file exits 1. An invalid `--min-confidence` exits 1 with a traceback. `--make-whitelist` exits 3 when it finds items, and writes unreachable code only as a comment, so unreachable code cannot be whitelisted.
3. PMD 7.28.0 (with Java 21): exit 0/2/4/5 as documented, and the namespaced XML with absolute paths (samples in `tests/fixtures/cpd_*.xml`). `pmd --version` prints an ASCII banner before `PMD 7.28.0 (...)`. A run on a small project takes about 1 s.

**Verified by running pyscn 1.35.0 (2026-12-28, during M5c):**
1. `module_metrics` counts only the project's own modules, once each; standard library and third-party imports are left out. `from package import name` counts the module that defines `name` if `__init__.py` re-exports it. Imports inside functions and under `if __name__ == "__main__":` count there but not in `circular_dependencies`.
2. `exclude_patterns = []` keeps the default excludes; a pattern that matches nothing replaces them. `build`, `dist`, `env` and `venv` directories are always skipped.
3. The project root is the nearest parent of the scanned paths with a marker (`pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt`, `.git`), searched up to the directory of the `.pyscn.toml`. A wrong root makes imports unresolved without an error, only a warning on stderr.
4. No Python file found exits 1; files with syntax errors are skipped with exit 0. Python 3.12 to 3.14 syntax parses, except t-strings.
5. `python -m pyscn` without `-P` imports modules from the working directory: a project's `platform.py` would run inside the hook.
6. Both runs together take 2.5 s on 1,566 files.
7. `afferent_coupling` and `instability` are exactly what `direct_dependencies` gives (443 modules compared).

**Verified by comparing `definition_usage.py` with Python (2026-12-28, during M5d):** for flask, httpx, rich, attrs, SQLAlchemy, Jinja2 and pytest, the names in the imported modules were compared with what the code resolves them to. Of about 6,400, none led to a wrong class or function; the 240 or so not found are aliases by assignment and classes created at run time. Measuring a project of 852 modules and 5,571 definitions takes 8 s; a Stop on it, with one file changed, under 3 s.

**Verified for M5e (2026-12-28):** `git status --porcelain -z` prints paths from the top of the repo wherever it runs, `git ls-files`, `git diff --relative` and `HEAD:./path` from the current directory. With `-- .`, a file renamed into the project from outside is listed as added. On the same 852 modules, the library rule changes 7 files, all of them imports of real libraries (such as `psycopg2` in SQLAlchemy's `postgresql/psycopg2.py`), and removes no import between modules. It adds about 1 s to each of the two measurements, 2 s if pyscn has to run again.

**Verified for M5g (2026-12-28):** with pandas 2.3.3, GeoPandas 1.2.1, Polars 2.2.0, PySpark 4.3.0, NumPy 2.5.5, PyTorch, pandera 0.37.1, patito 0.8.6 and jaxtyping 0.3.11 installed, every default name exists, and the module that defines it is in the package of the public name. Code written as the default texts say runs, and passes mypy and this check. On the source of pandera, polars, geopandas, patito and pyspark.sql, every annotation that mentions a listed name was flagged, except types of other libraries, classes these libraries define themselves, and a nested function with a local import. The coupling numbers of 14,292 definitions in 1,835 modules are the same before and after moving the name lookup.

**Verified for M5h (2026-12-28):** the texts of the new entries were tried with pandera 0.37.1, PySpark 4.3.0, xarray, DuckDB, pyarrow and OmegaConf: good data passes, and a missing column or variable is rejected. `pandera.typing.xarray.DataArray` also rejects wrong dimension names, types and values. `pandera.typing.pyarrow.Table` works with `pandera.pyarrow.DataFrameModel`, not with the model of pandera.pandas, and needs `pandera[pyarrow]` (narwhals). The methods that use `object` in mypy, polars, pandera, xarray, pydantic and omegaconf were looked through: none that Python itself calls is reported.

**Verified for M5i (2026-12-29):** with pandera 0.37.1 and GeoPandas 1.2.1, the `crs` in `dtype_kwargs` rejects a table in another CRS and one without a CRS; a schema without it accepts all three. The pandera example of the README rejects a missing and a negative `price`; the jaxtyping example runs without JAX and rejects a wrong shape and a wrong number type. pyscn 1.35.0 has no wheel for musl or for glibc 2.31 (Ubuntu 20.04, Debian 11), and with the override of the README slopguard resolves for both (uv's `--python-platform`; not tried on such a machine).

**Verified for M5j (2026-12-29):** of about 56,000 base classes in the source of 68 libraries (pandas, PyTorch, transformers, astropy, xarray, SQLAlchemy and others), 63 give a finding. All of them inherit from the listed type; if types in brackets counted too, it would be 238. With pandera 0.37.1, `class Orders(DataFrame[Schema])` passes this check, but pandera does not check its columns, neither in `Orders(data)` nor with `@pa.check_types`; `DataFrame[Schema]` itself is checked in both.

**Verified for M5k (2026-12-29):** ruff refuses a limit below 0, vulture a confidence outside 0 to 100, and PMD fails with `--minimum-tokens` 0 or less; each check is then skipped with a warning. Vulture reads `[tool.vulture]` from the `pyproject.toml` in its working directory, also with options on the command line, and stops if that file is not valid TOML; with `--config` and an empty file it does neither. Vulture matches `--exclude` against absolute paths, so `src/*` leaves out nothing there, and `src/a.py` does.

**Verified for M5l (2026-12-29, Claude Code 2.1.358, git 2.56.1):**
1. From the hooks documentation: UserPromptSubmit also runs for scheduled tasks, background subagents that report back and messages of other sessions, without a field that says so; its stdout goes into Claude's context and exit 2 rejects the prompt; Stop does not run after an interrupt or an API error; `CLAUDE_PROJECT_DIR` stays the same when Claude enters a worktree, while `cwd` follows.
2. A real UserPromptSubmit input is in `tests/fixtures/hooks/user_prompt.json`. The hook takes about 0.05 s.
3. The reflog messages of git were read from real pulls, merges, rebases and so on. `git worktree list` can show another path for a submodule than its checkout, so its own path is noted separately.
4. From the GitHub documentation: a `pull_request` workflow checks out a merge commit without a branch, one commit deep by default; `GITHUB_BASE_REF` is only set for pull requests. `fetch-depth: 0` fetches all branches as `origin/...`.

**Verified for M5m (2026-12-29):** ruff 0.16.9 takes 0 to 2^63-1 for its five limits, vulture 2.16 a confidence of 0 to 100, and PMD 7.28.0 1 to 2^31-1 tokens. One beyond makes each of them fail.

**Verified:**
1. Ruff: the five config key names; PLR1702 is preview-only, and C901, PLR0913, PLR0915 and PLR0917 are stable; `--ignore-noqa` exists; exit codes 0/1/2; JSON output fields.
2. Vulture: exit codes 0/1/2/3; flags; `[tool.vulture]` keys use underscores; confidence levels; no machine-readable output.
3. PMD CPD: `pmd cpd` syntax; exit codes 0/1/2/4/5; XML schema and namespace since 7.3.0; ignore flags are Java/C++ only; Java 8+.
4. Claude Code: default hook timeout 600 s with a per-hook `timeout`; plugins can bundle `hooks/hooks.json`; hooks receive no list of changed files.
5. Claude Code hooks, by the M0 probe (2026-09-30, fixtures in `tests/fixtures/hooks/`):
   1. Project `.claude/settings.json` hooks fire live in the running session. `CLAUDE_PROJECT_DIR` is set, and the process cwd is the project root.
   2. Per-edit hooks were probed but are not used, since v1 checks only at Stop. For reference: PreToolUse exit 2 refuses the edit (file unchanged on disk), and PostToolUse exit 2 only gives feedback because the edit has already been applied.
   3. Stop stdin has `stop_hook_active`: `false` on the first stop, `true` on the retry after a blocked stop. Exit 2 prevents stopping, and stderr is shown to Claude as "Stop hook feedback".
   4. `MultiEdit` is not in the tool list of the build used for M0. Keeping it in the matcher is harmless.
   5. The JSON-output channel was not tested. Exit 2 with stderr works for all three events, so v1 uses that.

## 11. Later improvements

1. Full baseline mode across a whole session (a snapshot at session start), if `existing_violations = "allow"` proves too coarse.
2. A true line-count limit per function (lizard's NLOC is one option), if statement count proves too loose.
3. Cognitive complexity (complexipy) as an optional check.
4. A second duplication engine (jscpd) behind the same interface, possibly one that can catch renamed copy-paste in Python.
5. Other languages.
