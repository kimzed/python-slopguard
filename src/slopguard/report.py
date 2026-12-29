"""Findings and the capped report shown to Claude."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    code: str
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: {self.code} {self.message}"


FOR_CLAUDE = (
    "If you changed this and the user did not ask for it, put it back, also if it is committed,"
    " and fix the code instead. If the user changed it or asked for it, leave it as it is and tell"
    " them that it is reported until they commit it. If you do not know who changed it, leave it"
    " and ask the user. Do not commit it on your own."
)
FOR_A_BRANCH = (
    "If this is not wanted, put it back and fix the code instead. If it is wanted, a person has to"
    " decide that, and merge although this check fails."
)


def format_settings(findings: list[Finding], branch: str = "") -> str:
    """All of them, and apart from the rest: the user may have wanted these changes."""
    earlier = f"in {branch}" if branch else "in the last commit before the user's message"
    lines = [f"slopguard: the settings are less strict than {earlier}:"]
    lines += [finding.render() for finding in findings]
    return "\n".join([*lines, FOR_A_BRANCH if branch else FOR_CLAUDE])


def format_report(findings: list[Finding], config: dict[str, Any], before: str = "") -> str:
    """`before` is what the problems stand in the way of, if it is not the end of a turn."""
    cap = config["max_findings"]
    goal = f"the {before}" if before else "you finish"
    lines = [f"slopguard: {len(findings)} problem(s) must be fixed before {goal}:"]
    lines += [finding.render() for finding in findings[:cap]]
    if len(findings) > cap:
        lines.append(f"...and {len(findings) - cap} more")
    lines.append(config["instructions_to_claude_on_block"])
    return "\n".join(lines)
