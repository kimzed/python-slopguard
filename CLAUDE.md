# slopguard: notes for Claude Code

- The design and milestones are in `slopguard-plan.md`. Section 0 has the working rules.
- **Minimal custom logic:** delegate to ruff, vulture, PMD, pyscn, git, and Claude Code hooks; slopguard only builds commands, runs them, and turns output into findings. Agreed exceptions: `annotations.py`, and `definition_usage.py` for the class and function coupling, which pyscn does not measure as wanted, with `module_lookup.py`, which also keeps pyscn from taking a library for a project module of the same name; and `hidden_types.py` with its helpers (`annotation_reader.py`, `type_places.py`, `type_names.py`, `schema_fields.py`, `project_files.py`), because ruff's banned-api bans a name everywhere. `name_lookup.py` follows names through imports for both.
- **Checks run only in the Stop hook** (and in CI, with `slopguard check --base <ref>`). Do not add per-edit (PreToolUse/PostToolUse) hooks. The UserPromptSubmit hook only notes where the turn starts (`turns.py`): it must stay silent, fast, and exit 0 whatever happens.
- `history.py` decides what to compare with. A check never uses `HEAD` itself, but `Context.base`.
- **Tools are pinned exactly** (ruff 0.16.9, vulture 2.16, pyscn 1.35.0 in `pyproject.toml`; PMD 7.28.0 in `checks/pmd_cpd.py`). Upgrade deliberately and rerun the tests.
- Adding a check is one new file in `src/slopguard/checks/` implementing `Check` from `checks/base.py`, plus a line in `checks/registry.py` (or in `checks/file_checks.py` if it reads the changed files one by one).
- Settings live in `slopguard.toml` or `[tool.slopguard]` in `pyproject.toml` (`config.py`). A new setting also needs a rule in `strictness.py` that says when it became less strict; a test fails without one.
- A type that hides what is inside is one line in `src/slopguard/default_types.py`.
- Tests: `uv run pytest`. The real-PMD tests are skipped unless `pmd` is on `PATH`, the real-pyscn tests only where pyscn has no wheel.
- `tests/fixtures/hooks/` holds real hook JSON captured from Claude Code; `tests/fixtures/*.py` are deliberately bad code, excluded from lint and from slopguard's own checks.
