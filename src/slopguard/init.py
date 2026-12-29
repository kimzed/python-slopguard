"""`slopguard init`: wire slopguard into a project without overwriting anything."""

import json
import subprocess
from pathlib import Path
from typing import Any

from slopguard.checks.vulture_dead import VULTURE
from slopguard.config import DEFAULTS, SETTINGS_FILE, TABLE, load_config, load_settings

HOOK_COMMAND = "slopguard hook stop"
# `|| true`: an older slopguard does not know this command and would exit with 2, and for this
# event that rejects the user's message.
PROMPT_COMMAND = "slopguard hook prompt || true"
# PMD starts a JVM; leave room for large projects.
HOOK_TIMEOUT_SECONDS = 120
PROMPT_TIMEOUT_SECONDS = 10
# Not the default list itself: a copy of it would hide later improvements to the defaults.
TYPES_EXAMPLE = """
# Added to the default list, which `slopguard config show` prints. Full import names, in quotes.
[types.forbidden]
# "myproject.RawTable" = "Use CleanTable instead"  # what Claude is told
# "numpy.ndarray" = false                          # allows a type of the default list
"""


def init_project(project_dir: Path) -> list[str]:
    """Run every init step and return one line per action taken."""
    return [
        _add_config(project_dir),
        _generate_whitelist(project_dir),
        _add_hooks(project_dir / ".claude" / "settings.json"),
    ]


def _add_config(project_dir: Path) -> str:
    settings = load_settings(project_dir)
    if settings.file:
        kept = SETTINGS_FILE if settings.file == SETTINGS_FILE else TABLE
        return f"kept existing {kept}" + (f"; {settings.note}" if settings.note else "")
    (project_dir / SETTINGS_FILE).write_text(_starter_settings(), encoding="utf-8")
    return f"wrote {SETTINGS_FILE}"


def _starter_settings() -> str:
    sections = {key: value for key, value in DEFAULTS.items() if isinstance(value, dict)}
    lines = [f"{key} = {_toml(value)}" for key, value in DEFAULTS.items() if key not in sections]
    for name, section in sections.items():
        lines += ["", f"[{name}]"]
        settings = {key: value for key, value in section.items() if not isinstance(value, dict)}
        lines += [f"{key} = {_toml(value)}" for key, value in settings.items()]
    return "\n".join(lines) + "\n" + TYPES_EXAMPLE


def _toml(value: Any) -> str:
    # Config values are only bools, ints, strings, and lists of strings; for
    # those, JSON spelling is valid TOML.
    return json.dumps(value)


def _generate_whitelist(project_dir: Path) -> str:
    cfg = load_config(project_dir)["dead_code"]
    whitelist = project_dir / cfg["whitelist"]
    if whitelist.exists():
        return f"kept existing {cfg['whitelist']}"
    paths = [path for path in cfg["paths"] if (project_dir / path).exists()]
    if not paths:
        return "no dead_code paths exist yet; whitelist not generated"
    result = subprocess.run(
        [
            *VULTURE,
            *paths,
            "--make-whitelist",
            "--min-confidence",
            str(cfg["min_confidence"]),
        ],
        cwd=project_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 3):
        error = (result.stderr or result.stdout).strip().splitlines() or [""]
        return f"whitelist not generated, vulture exited {result.returncode}: {error[-1]}"
    whitelist.write_text(result.stdout, encoding="utf-8")
    count = sum(1 for line in result.stdout.splitlines() if not line.startswith("#"))
    return f"wrote {cfg['whitelist']} exempting {count} existing dead-code item(s)"


def _add_hooks(settings_path: Path) -> str:
    settings = _read_json(settings_path)
    stop = _command(settings, "Stop", HOOK_COMMAND)
    added = []
    if not stop:
        _add_hook(settings, "Stop", HOOK_COMMAND, HOOK_TIMEOUT_SECONDS)
        added.append("Stop")
    if not _command(settings, "UserPromptSubmit", PROMPT_COMMAND):
        # Started in the same way as the other one, for example with `uv run`.
        prefix = stop.partition(HOOK_COMMAND)[0]
        _add_hook(settings, "UserPromptSubmit", prefix + PROMPT_COMMAND, PROMPT_TIMEOUT_SECONDS)
        added.append("UserPromptSubmit")
    if not added:
        return f"kept existing slopguard hooks in {settings_path}"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    return f"added slopguard hooks ({', '.join(added)}) to {settings_path}"


def lacks_prompt_hook(project_dir: Path) -> bool:
    """Whether the project was set up when there was only a Stop hook."""
    settings = _read_json(project_dir / ".claude" / "settings.json")
    return bool(_command(settings, "Stop", HOOK_COMMAND)) and not _command(
        settings, "UserPromptSubmit", PROMPT_COMMAND
    )


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _command(settings: dict, event: str, command: str) -> str:
    """The command of the slopguard hook for an event, if there is one."""
    part = command.removesuffix(" || true")
    groups = settings.get("hooks", {}).get(event, [])
    commands = [hook.get("command", "") for group in groups for hook in group.get("hooks", [])]
    return next((found for found in commands if part in found), "")


def _add_hook(settings: dict, event: str, command: str, timeout: int) -> None:
    hook = {"type": "command", "command": command, "timeout": timeout}
    settings.setdefault("hooks", {}).setdefault(event, []).append({"hooks": [hook]})
