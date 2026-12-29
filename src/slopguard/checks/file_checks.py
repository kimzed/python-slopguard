"""The checks that read the changed files one by one, given the config."""

from slopguard.checks.annotations import AnnotationComplexity
from slopguard.checks.base import Check
from slopguard.checks.file_length import FileLength
from slopguard.checks.hidden_types import HiddenTypes
from slopguard.checks.ruff_limits import RuffLimits


def file_checks(config: dict) -> list[Check]:
    checks: list[Check] = []
    if config["edit"]["enabled"]:
        checks += [RuffLimits(), FileLength(), AnnotationComplexity()]
    if config["types"]["enabled"]:
        checks.append(HiddenTypes())
    return checks
