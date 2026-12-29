"""Command-line entry point."""

import argparse
import json
import sys
from pathlib import Path

from slopguard.config import ConfigError, load_settings
from slopguard.doctor import run_doctor
from slopguard.hooks import Outcome, check_branch, run_prompt, run_stop
from slopguard.init import init_project, lacks_prompt_hook


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="slopguard")
    commands = parser.add_subparsers(dest="command", required=True)
    config_parser = commands.add_parser("config", help="inspect configuration")
    config_commands = config_parser.add_subparsers(dest="config_command", required=True)
    config_commands.add_parser("show", help="print the effective config as JSON")
    hook_parser = commands.add_parser("hook", help="Claude Code hook entry points")
    hook_commands = hook_parser.add_subparsers(dest="hook_command", required=True)
    hook_commands.add_parser("stop", help="Stop hook: reads hook JSON on stdin")
    hook_commands.add_parser("prompt", help="UserPromptSubmit hook: reads hook JSON on stdin")
    check_parser = commands.add_parser("check", help="check what a branch adds, for CI")
    check_parser.add_argument(
        "--base", required=True, metavar="REF", help="the branch to merge into, e.g. origin/main"
    )
    commands.add_parser("init", help="set up slopguard in the current project")
    commands.add_parser("doctor", help="check that ruff, vulture, pyscn, Java, and PMD are ready")
    args = parser.parse_args(argv)

    if args.command == "config":
        return _config_show(Path.cwd())
    if args.command == "init":
        return _init()
    if args.command == "doctor":
        return _doctor()
    if args.command == "check":
        return _show(check_branch(Path.cwd(), args.base))
    if args.hook_command == "prompt":
        return _hook_prompt()
    return _show(run_stop(sys.stdin.read()))


def _init() -> int:
    try:
        actions = init_project(Path.cwd())
    except (ConfigError, ValueError) as exc:  # ValueError: invalid TOML or JSON
        print(f"slopguard: init failed, nothing further changed: {exc}", file=sys.stderr)
        return 1
    print("\n".join(actions))
    return 0


def _doctor() -> int:
    ok, lines = run_doctor()
    print("\n".join([*lines, *_settings_note(Path.cwd()), *_hooks_note(Path.cwd())]))
    return 0 if ok else 1


def _settings_note(project_dir: Path) -> list[str]:
    try:
        note = load_settings(project_dir).note
    except ConfigError as exc:
        note = f"config error: {exc}"
    return [f"note settings: {note}"] if note else []


def _hooks_note(project_dir: Path) -> list[str]:
    try:
        is_old = lacks_prompt_hook(project_dir)
    except ValueError as exc:  # invalid JSON
        return [f"note hooks: .claude/settings.json cannot be read: {exc}"]
    note = "this project only has the Stop hook, so work that Claude commits is not checked;"
    return [f"note hooks: {note} run `slopguard init` again"] if is_old else []


def _hook_prompt() -> int:
    run_prompt(sys.stdin.read())
    return 0


def _show(outcome: Outcome) -> int:
    if outcome.stdout:
        print(outcome.stdout)
    if outcome.stderr:
        print(outcome.stderr, file=sys.stderr)
    return outcome.exit_code


def _config_show(project_dir: Path) -> int:
    try:
        config, _, note = load_settings(project_dir)
    except ConfigError as exc:
        print(f"slopguard: config error: {exc}", file=sys.stderr)
        return 1
    if note:
        print(f"slopguard: {note}", file=sys.stderr)
    print(json.dumps(config, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
