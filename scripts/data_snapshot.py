#!/usr/bin/env python3
"""Commit the mail root's changes, keeping one commit per local day (run hourly by snapshot.sh).

Ported from meridian's scripts/data_snapshot.py; the differences are the root and the
``git gc --auto`` after each commit. Each run stages every change in the mail root
(``$WICKET_DATA_DIR``, else ``~/.data/mail``; `wicket.env.require_mail_root`, so an
absent root, a locked vault, refuses) and commits it; the root's ``.gitignore`` keeps
every ``.eml`` out. When the branch's newest commit is this job's own
commit for today, the run replaces it (an amend), so a day ends as one commit holding its
last state; otherwise the run starts a new commit on top. The job's commit is
``data: records as of YYYY-MM-DD`` with the trailer ``Snapshot: hourly``: the trailer, not
the subject, marks it, so the owner's own commit with the same subject is never rewritten,
and neither is a commit a remote branch already holds. A commit is unsigned and dated at
the run. Nothing changed since the last run: no commit. A day's edits all undone: its
commit is dropped. HEAD moved by someone else during the run: the run fails and writes
nothing. A merge, rebase, cherry-pick or revert in progress, or a detached HEAD: the run
refuses without staging, because staging then would mark conflicts as resolved. After a
commit, an amend or a drop, ``git gc --auto`` prunes what the amends left: a manifest
shard is up to 10 MB, so a day's amends leave many unreachable blobs.

Usage:
    .venv/bin/python scripts/data_snapshot.py [--apply] [--today YYYY-MM-DD]

Without ``--apply`` it prints what it would do and changes nothing, the index included.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

from wicket.env import NoMailRoot, require_mail_root

SUBJECT = "data: records as of {day}"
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


class Refused(Exception):
    """A state in which staging everything would do harm."""


@dataclass(frozen=True)
class Step:
    """What one run does to HEAD: its action, the commit it starts from, and the new tree."""

    action: str  # "commit", "amend", "drop" or "none"
    head: str
    base: str  # the new commit's parent; for "drop", where HEAD moves
    tree: str
    subject: str
    changes: int


def git(
    root: Path, *args: str, env: Optional[dict[str, str]] = None, stdin: str = ""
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
    """Refuse a detached HEAD or a half-done merge, rebase, cherry-pick or revert."""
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
        root,
        "log",
        "-1",
        f"--format=%s%n%(trailers:key={TRAILER_KEY},valueonly)",
        head,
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
    head = git(root, "rev-parse", "HEAD")
    tree = staged_tree(root, apply)
    head_tree = git(root, "rev-parse", f"{head}^{{tree}}")
    if tree == head_tree:
        return Step("none", head, head, tree, subject, 0)
    changes = len(
        git(root, "diff-tree", "-r", "--name-only", head_tree, tree).splitlines()
    )
    if not own_commit(root, head, subject):
        return Step("commit", head, head, tree, subject, changes)
    base = git(root, "rev-parse", f"{head}^")
    if tree == git(root, "rev-parse", f"{base}^{{tree}}"):
        return Step("drop", head, base, tree, subject, changes)
    return Step("amend", head, base, tree, subject, changes)


def write(root: Path, step: Step) -> None:
    """Move HEAD for ``step``, only if HEAD is still where the run read it."""
    target = step.base
    if step.action in ("commit", "amend"):
        target = git(
            root,
            "commit-tree",
            "--no-gpg-sign",
            step.tree,
            "-p",
            step.base,
            "-F",
            "-",
            stdin=f"{step.subject}\n\n{TRAILER_KEY}: {TRAILER_VALUE}\n",
        )
    git(root, "update-ref", "-m", f"snapshot: {step.action}", "HEAD", target, step.head)
    git(root, "gc", "--auto", "--quiet")


VERBS = {
    "commit": "start a new commit",
    "amend": "amend today's commit",
    "drop": "drop today's commit (its edits were undone)",
}


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument(
        "--apply", action="store_true", help="stage and commit (default: print)"
    )
    parser.add_argument(
        "--today",
        type=date.fromisoformat,
        default=None,
        help="the local date (for tests)",
    )
    args = parser.parse_args(argv)
    today = args.today or date.today()
    try:
        root = require_mail_root()
        step = plan(root, today, args.apply)
        if step.action == "none":
            print(f"snapshot: nothing changed in {root}")
            return 0
        summary = (
            f"{VERBS[step.action]} for {today.isoformat()}, {step.changes} change(s)"
        )
        if not args.apply:
            print(f"snapshot: would {summary}")
            return 0
        write(root, step)
        print(f"snapshot: {summary}")
        return 0
    except (Refused, NoMailRoot) as exc:
        print(f"snapshot: {exc}")
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"snapshot: git {' '.join(exc.cmd[3:])} failed: {exc.stderr.strip()}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
