#!/usr/bin/env python3
"""Commit each folder named in the owner's snapshot settings, one commit per UTC day.

The settings are the job's own file, ``~/.config/<repo>/cronjobs/snapshot``, one
``key = value`` per line (``lib/shared/_job_settings.py`` reads it)::

    switch = on                   (make cron's: the job is off without it)
    schedule = 0 * * * *          (make cron's: when it runs the snapshot job)
    location = ~/.data/<repo>     (a folder to snapshot; one line per folder)
    location = ~/.data/entity/*   (a glob: every matching folder that holds .git)

Each location must be the top of its own git repository. One that is absent, or sits inside
another repository rather than at its top (a locked vault leaves an empty mount point), fails
alone, and the others still run; the run then exits 1. A folder is never created. A
location holding ``*``, ``?`` or ``[`` is a glob: each folder it matches that holds ``.git`` is
snapshotted, and each that does not is skipped and named, so adding one is ``git init`` in it.
A glob that matches no folder fails.

For each location, a run stages every change (the repository's ignore rules, its
``.gitignore`` and ``.git/info/exclude``, keep files out) and commits it. When the branch's
newest commit is this job's own commit for today, the run replaces it (an amend), so a day
ends as one commit holding its last state; otherwise it starts a new commit on top, or the
first commit of a repository that has none. The job's commit is ``data: records as of
YYYY-MM-DD UTC`` with the trailer ``Snapshot: hourly``: the trailer, not the subject, marks it,
so the owner's own commit with the same subject is never rewritten, and neither is a commit
a remote branch already holds. A commit is unsigned and dated at the run. Nothing changed:
no commit. A day's edits all undone: its commit is dropped. HEAD moved by someone else
during the run: that location fails and nothing is written there. A merge, rebase,
cherry-pick or revert in progress, or a detached HEAD: that location refuses without staging,
because staging then would mark conflicts as resolved. After a write, ``git gc --auto``
prunes what the day's amends left.

Delivered by racecar with ``.racecar/scripts/cron/snapshot.sh``, a copy of
``templates/classic/cron/job.sh``, which runs it under ``make cron``.

Usage:
    .venv/bin/python .racecar/scripts/snapshot.py --repo NAME [--apply] [--today YYYY-MM-DD]
    .venv/bin/python .racecar/scripts/snapshot.py --config PATH [--apply] [--today YYYY-MM-DD]

Without ``--apply`` it prints what it would do and changes nothing, the index included.

Complexity: O(n) in the files changed per location.
"""

from __future__ import annotations

import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from lib.shared._job_settings import read_settings

SUBJECT = "data: records as of {day} UTC"
TRAILER_KEY = "Snapshot"
TRAILER_VALUE = "hourly"
# The files git leaves in its directory while an operation is half done.
IN_PROGRESS = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-merge",
    "rebase-apply",
)
VERBS = {
    "first": "make the first commit",
    "commit": "start a new commit",
    "amend": "amend today's commit",
    "drop": "drop today's commit (its edits were undone)",
}


class Refused(Exception):
    """A location this run will not snapshot, with the reason."""


@dataclass(frozen=True)
class Step:
    """What one run does to HEAD: its action, the commit it starts from, and the new tree."""

    action: str  # "first", "commit", "amend", "drop" or "none"
    head: str  # "" when the repository has no commit
    base: str  # the new commit's parent ("" for none); for "drop", where HEAD moves
    tree: str
    subject: str
    changes: int


def settings(path: Path) -> list[Path]:
    """Every ``location`` in the settings file at ``path``."""
    if not path.is_file():
        raise Refused(f"no settings file {path}")
    found = read_settings(path)
    locations = [Path(os.path.expanduser(v)) for v in found.get("location", [])]
    if not locations:
        raise Refused(f"{path} names no location")
    return locations


def expand(location: Path) -> tuple[list[Path], list[Path]]:
    """The folders a location names, and those a glob matched that hold no ``.git``."""
    text = str(location)
    if not any(char in text for char in "*?["):
        return [location], []
    matches = sorted(Path(m) for m in glob.glob(text) if Path(m).is_dir())
    if not matches:
        raise Refused(f"{location} matches no folder")
    return [m for m in matches if (m / ".git").exists()], [
        m for m in matches if not (m / ".git").exists()
    ]


def git(
    root: Path, *args: str, env: dict[str, str] | None = None, stdin: str = ""
) -> str:
    """Run git in ``root`` and return its output; a failure raises CalledProcessError."""
    run = subprocess.run(
        ["git", "-C", str(root), *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return run.stdout.strip()


def ensure_safe(root: Path) -> None:
    """Refuse a folder that is not its own repository's top, or a repository mid-operation."""
    if not root.is_dir():
        raise Refused(f"{root} does not exist; it is never created")
    try:
        top = git(root, "rev-parse", "--show-toplevel")
    except subprocess.CalledProcessError as exc:
        raise Refused(f"{root} is not inside a git repository") from exc
    if Path(top).resolve() != root.resolve():
        raise Refused(f"{root} is not the top of its own repository (that is {top})")
    git_dir = Path(git(root, "rev-parse", "--absolute-git-dir"))
    busy = [name for name in IN_PROGRESS if (git_dir / name).exists()]
    if busy:
        raise Refused(
            f"a git operation is in progress ({', '.join(busy)}); finish it first"
        )
    try:
        git(root, "symbolic-ref", "-q", "HEAD")
    except subprocess.CalledProcessError as exc:
        raise Refused("HEAD is detached; check out a branch first") from exc


def staged_tree(root: Path, apply: bool) -> str:
    """Stage every change and return the tree it makes; a dry run stages into a copy."""
    if apply:
        git(root, "add", "-A")
        return git(root, "write-tree")
    index = Path(git(root, "rev-parse", "--git-path", "index"))
    if not index.is_absolute():
        index = root / index
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / "index"
        if index.exists():
            shutil.copyfile(index, copy)
        env = {**os.environ, "GIT_INDEX_FILE": str(copy)}
        git(root, "add", "-A", env=env)
        return git(root, "write-tree", env=env)


def own_commit(root: Path, head: str, subject: str) -> bool:
    """Whether HEAD is this job's commit for today that no remote branch holds."""
    message = git(
        root, "log", "-1", f"--format=%s%n%(trailers:key={TRAILER_KEY},valueonly)", head
    ).splitlines()
    if not message or message[0] != subject:
        return False
    if TRAILER_VALUE not in [line.strip() for line in message[1:]]:
        return False
    return not git(root, "branch", "-r", "--contains", head)


def plan(root: Path, today: date, apply: bool) -> Step:
    """Stage (into a copy on a dry run) and decide what this run does to HEAD."""
    ensure_safe(root)
    subject = SUBJECT.format(day=today.isoformat())
    tree = staged_tree(root, apply)
    try:
        head = git(root, "rev-parse", "--verify", "-q", "HEAD")
    except subprocess.CalledProcessError:
        head = ""
    if not head:
        empty = tree == git(root, "mktree", stdin="")
        files = (
            0
            if empty
            else len(git(root, "ls-tree", "-r", "--name-only", tree).splitlines())
        )
        return Step("none" if empty else "first", "", "", tree, subject, files)
    head_tree = git(root, "rev-parse", f"{head}^{{tree}}")
    if tree == head_tree:
        return Step("none", head, head, tree, subject, 0)
    changes = len(
        git(root, "diff-tree", "-r", "--name-only", head_tree, tree).splitlines()
    )
    if not own_commit(root, head, subject):
        return Step("commit", head, head, tree, subject, changes)
    try:
        base = git(root, "rev-parse", "--verify", "-q", f"{head}^")
    except subprocess.CalledProcessError:
        return Step("amend", head, "", tree, subject, changes)
    if tree == git(root, "rev-parse", f"{base}^{{tree}}"):
        return Step("drop", head, base, tree, subject, changes)
    return Step("amend", head, base, tree, subject, changes)


def write(root: Path, step: Step) -> None:
    """Move HEAD for ``step``, only if HEAD is still where the run read it."""
    target = step.base
    if step.action in ("first", "commit", "amend"):
        parents = ["-p", step.base] if step.base else []
        target = git(
            root,
            "commit-tree",
            "--no-gpg-sign",
            step.tree,
            *parents,
            "-F",
            "-",
            stdin=f"{step.subject}\n\n{TRAILER_KEY}: {TRAILER_VALUE}\n",
        )
    old = step.head or "0" * 40
    git(root, "update-ref", "-m", f"snapshot: {step.action}", "HEAD", target, old)
    git(root, "gc", "--auto", "--quiet")


def snapshot(root: Path, today: date, apply: bool) -> str:
    """Snapshot one location and return the line that reports it."""
    step = plan(root, today, apply)
    if step.action == "none":
        return f"snapshot: nothing changed in {root}"
    summary = f"{VERBS[step.action]} for {today.isoformat()}, {step.changes} change(s)"
    if not apply:
        return f"snapshot: {root}: would {summary}"
    write(root, step)
    return f"snapshot: {root}: {summary}"


def main(argv: list[str] | None = None) -> int:
    """Snapshot every location in the settings; exit 1 when any of them failed."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument(
        "--repo", help="the repo's name: reads ~/.config/<repo>/cronjobs/snapshot"
    )
    where.add_argument("--config", type=Path, help="the settings file to read")
    parser.add_argument(
        "--apply", action="store_true", help="stage and commit (default: print)"
    )
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=None,
        help="the UTC date (for tests)",
    )
    args = parser.parse_args(argv)
    path = args.config or Path.home() / ".config" / args.repo / "cronjobs" / "snapshot"
    # UTC, not the machine's local date: a machine that changes time zone would
    # otherwise go back a day and start a second commit for a day it already has.
    today = args.today or datetime.now(timezone.utc).date()
    try:
        locations = settings(path)
    except Refused as exc:
        # The default file is new since cronjobs became a folder; make cron-list names
        # what moves into it.
        hint = "; run make cron-list" if args.repo and not path.is_file() else ""
        print(f"snapshot: {exc}{hint}")
        return 1
    status = 0
    for location in locations:
        try:
            roots, skipped = expand(location)
        except Refused as exc:
            print(f"snapshot: {exc}")
            status = 1
            continue
        for folder in skipped:
            print(f"snapshot: {folder}: skipped, no .git (git init it to snapshot it)")
        status = max(status, run_each(roots, today, args.apply))
    return status


def run_each(roots: list[Path], today: date, apply: bool) -> int:
    """Snapshot each folder; one that refuses or fails is reported, and the rest still run."""
    status = 0
    for root in roots:
        try:
            print(snapshot(root, today, apply))
        except Refused as exc:
            print(f"snapshot: {root}: {exc}")
            status = 1
        except subprocess.CalledProcessError as exc:
            print(
                f"snapshot: {root}: git {' '.join(exc.cmd[3:])} failed: {exc.stderr.strip()}"
            )
            status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
