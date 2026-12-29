"""What to compare a checkout with, to see only what was made here: in a turn, or on a branch.

During a turn, commits also arrive by pull, merge, rebase or checkout. Git's reflog tells how each commit got
here. Commits that arrived are part of what we compare with.
"""

import re
import time
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple

from slopguard.vcs import empty_tree, git, git_output

# Reflog messages of a move to a commit that was there already, but not the steps of a rebase
# that write a commit. Any other message, like `commit (amend): ...`, is a commit made here.
ARRIVED = re.compile(
    r"$|(checkout|reset|merge|clone|branch|fetch|push|update by push|worktree|bisect)\b"
    r"|(pull|rebase(?!: ))\b(?!.*\((pick|reword|edit|squash|fixup|continue|merge)\))"
    r"|cherry-pick: fast-forward",
    re.IGNORECASE,
)
FETCH_ALL = (
    "In GitHub Actions, give actions/checkout the option `fetch-depth: 0`, so that it fetches all"
    " branches with their history."
)
IDENTITY = ("-c", "user.name=slopguard", "-c", "user.email=slopguard@localhost")


class CannotCompareError(Exception):
    """With what to do about it."""


class Snapshot(NamedTuple):
    """Where everything stood at one moment."""

    time: int
    branches: list[str]  # the commits of the local branches
    checkouts: dict[str, str]  # the commit of each worktree, by its path; "" before the first one


class Move(NamedTuple):
    """An entry of the reflog."""

    commit: str
    time: int
    message: str


def take_snapshot(project_dir: Path) -> Snapshot:
    now = int(time.time())
    branches = git_output(project_dir, "for-each-ref", "--format=%(objectname)", "refs/heads")
    checkouts = {}
    for entry in git_output(project_dir, "worktree", "list", "--porcelain").split("\n\n"):
        fields = dict(line.partition(" ")[::2] for line in entry.splitlines())
        if "HEAD" in fields:
            is_empty = not fields["HEAD"].strip("0")
            checkouts[fields["worktree"]] = "" if is_empty else fields["HEAD"]
    # In a submodule the list has another path for it.
    checkouts[_top(project_dir)] = _head(project_dir)
    return Snapshot(now, branches.split(), checkouts)


def compare_with(project_dir: Path, snapshot: Snapshot) -> str:
    """The commit, or tree, that differs from the checkout only by what was made here since."""
    head = _head(project_dir)
    noted = snapshot.checkouts.get(_top(project_dir))
    if not head:
        return empty_tree(project_dir)
    log = _moves(project_dir, "HEAD")
    is_new = noted is None and log and log[0].time >= snapshot.time
    # A worktree that was added since starts where its reflog does.
    start = log[0].commit if is_new else head if noted is None else noted
    if start == head and not is_new:
        return head
    since = [move.time >= snapshot.time for move in log]
    if not any(since) or log[-1].commit != head:
        # The reflog is off or was cleared: everything counts as made here.
        return start or empty_tree(project_dir)
    moves = log[since.index(True) :]
    line_start = _line_start(start, moves)
    known = [commit for commit in (*snapshot.checkouts.values(), *snapshot.branches) if commit]
    parents = _new_commits(project_dir, [head, line_start], known)
    recent = [move for move in _moves(project_dir, "--branches") if move.time >= snapshot.time]
    made = _with_descendants(
        {m.commit for m in moves + recent if not ARRIVED.match(m.message)}, parents
    )
    arrived = _newest_outside(head, made, parents)
    first = [line_start] if line_start and line_start not in made else []
    return _join(project_dir, [*first, *sorted(arrived - {line_start})])


def fork_point(project_dir: Path, ref: str) -> str:
    """The commit where the checked out branch left `ref`; raises CannotCompareError."""
    inside = git(project_dir, "rev-parse", "--is-inside-work-tree")
    if inside.stdout.strip() != "true":
        says = inside.stderr.strip() or "not inside a work tree"
        raise CannotCompareError(f"git does not work in {project_dir}. Git says: {says}")
    if not git_output(project_dir, "rev-parse", "--verify", "--quiet", "HEAD"):
        raise CannotCompareError("there is no commit yet.")
    options = ["--verify", "--quiet", "--end-of-options"]
    target = git_output(project_dir, "rev-parse", *options, f"{ref}^{{commit}}")
    if not target:
        raise CannotCompareError(
            f"there is no branch or commit `{ref}` here. {FETCH_ALL} Elsewhere, check the name,"
            " or run `git fetch`."
        )
    base = git_output(project_dir, "merge-base", target, "HEAD")
    is_shallow = git_output(project_dir, "rev-parse", "--is-shallow-repository") == "true"
    # With missing history git can find an older commit than the real one, but not if it is `ref`.
    if is_shallow and base != target:
        raise CannotCompareError(
            f"only a part of the history is here (a shallow clone), so slopguard cannot see where"
            f" this branch left `{ref}`. {FETCH_ALL} Elsewhere, run `git fetch --unshallow`."
        )
    if not base:
        raise CannotCompareError(f"this branch and `{ref}` have no commit in common.")
    return base


def _top(project_dir: Path) -> str:
    return git_output(project_dir, "rev-parse", "--show-toplevel")


def _head(project_dir: Path) -> str:
    return git_output(project_dir, "rev-parse", "--verify", "--quiet", "HEAD")


def _moves(project_dir: Path, which: str) -> list[Move]:
    """The reflog of HEAD or of the branches, the oldest first."""
    log = git_output(project_dir, "log", "-g", "--date=unix", "--format=%H %gd %gs", which, "--")
    found = [re.match(r"(\w+) \S*@\{(\d+)\} (.*)", line) for line in log.splitlines()]
    return [Move(m[1], int(m[2]), m[3]) for m in reversed(found) if m]


def _line_start(start: str, moves: list[Move]) -> str:
    """Where the line of work that is checked out now began.

    That is `start`, also after an amend or a rebase rewrote it. After a checkout of something
    else it is that commit, and going back to an earlier line goes back to its start.
    """
    starts = {start: start}
    current, previous = start, start
    for move in moves:
        if move.message.startswith("checkout:") and move.commit != previous:
            current = starts.get(move.commit, move.commit)
        if "(start)" not in move.message:  # a rebase passes over the commit it goes onto
            starts[move.commit] = current
        previous = move.commit
    return current


def _new_commits(project_dir: Path, tips: list[str], known: list[str]) -> dict[str, list[str]]:
    """The parents of each commit that is not in the history of a known one, parents first."""
    revisions = "\n".join([*filter(None, tips), "--not", *known]) + "\n"
    options = ["--topo-order", "--reverse", "--parents", "--ignore-missing", "--stdin"]
    lines = git(project_dir, "rev-list", *options, stdin=revisions).stdout.splitlines()
    return {commit: parents for commit, *parents in map(str.split, lines)}


def _with_descendants(made: set[str], parents: dict[str, list[str]]) -> set[str]:
    """Those commits, and all that build on them, such as merges."""
    found: set[str] = set()
    for commit, its_parents in parents.items():
        if commit in made or not found.isdisjoint(its_parents):
            found.add(commit)
    return found


def _newest_outside(head: str, made: set[str], parents: dict[str, list[str]]) -> set[str]:
    """The newest commits in the history of `head` that are not in `made`."""
    found, waiting, seen = set(), [head], {head}
    while waiting:
        commit = waiting.pop()
        if commit not in made:
            found.add(commit)
            continue
        new = [parent for parent in parents[commit] if parent not in seen]
        seen.update(new)
        waiting += new
    return found


def _join(project_dir: Path, commits: Iterable[str]) -> str:
    """One commit with the work of all of them."""
    ordered = list(commits)
    newest = git_output(project_dir, "merge-base", "--independent", *ordered).split()
    kept = [commit for commit in ordered if commit in newest]
    if not kept:
        return empty_tree(project_dir)
    joined = kept[0]
    for other in kept[1:]:
        joined = _merge(project_dir, joined, other)
    return joined


def _merge(project_dir: Path, ours: str, theirs: str) -> str:
    """A merge that no branch points to; git cleans it up later. `ours` if git is too old."""
    options = ["--write-tree", "--allow-unrelated-histories", "-X", "ours"]
    tree = git(project_dir, "merge-tree", *options, ours, theirs).stdout.split("\n")[0]
    commit = [*IDENTITY, "commit-tree", tree, "-p", ours, "-p", theirs, "-m", "slopguard"]
    return (git_output(project_dir, *commit) if tree else "") or ours
