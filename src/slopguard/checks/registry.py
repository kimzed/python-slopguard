"""Which checks run, given the config."""

from pathlib import Path

from slopguard.checks.base import Check, Context, Results, run_checks
from slopguard.checks.file_checks import file_checks
from slopguard.checks.pmd_cpd import PmdCpd
from slopguard.checks.pyscn_coupling import Coupling
from slopguard.checks.vulture_dead import VultureDead


def run_enabled_checks(
    project_dir: Path, config: dict, changed: list[str] | None, base: str
) -> Results:
    return run_checks(enabled_checks(config), Context(project_dir, config, changed, base))


def enabled_checks(config: dict) -> list[Check]:
    checks = file_checks(config)
    if config["dead_code"]["enabled"]:
        checks.append(VultureDead())
    if config["duplication"]["enabled"]:
        checks.append(PmdCpd())
    if config["coupling"]["enabled"]:
        checks.append(Coupling())
    return checks
