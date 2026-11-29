#!/usr/bin/env python3
"""Commit-msg gate: only a release commit may move the version home.

Enforces shared/COMMITS.md "Releases" at the `commit-msg` stage, where the message is
available. It fails a commit that moves the version home between HEAD and the index
unless the subject is `chore(release): X.Y.Z` and X.Y.Z is the version the index holds.
`bump_version.py --release X.Y.Z` writes such a commit's tree; the owner picks the number.

The version home is resolved per COMMITS.md "Version home": the library pyproject's
`[project].version` where a `[project]` table exists, else a root `VERSION` file.

A commit that leaves the version home alone passes, whatever its type. So does a message
that is not a conventional commit (a merge commit, a revert summary git wrote), and a first
commit, or one that introduces the version home.

Usage (invoked by pre-commit at the commit-msg stage):
    python scripts/check_version_bump.py <commit-msg-file>

Exit 0 when the rule holds (or does not apply), 1 on a violation.

Complexity: O(n), n = lines in the commit message
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from lib.shared import _commits


def _git_show(root: Path, spec: str) -> str | None:
    """Return `git show <spec>` content, or None when the object does not exist.

    Bounded: a timeout reads as an absent object, which this gate passes.
    """
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "show", spec],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except subprocess.TimeoutExpired as exc:
        print(
            f"check_version_bump: warning: git show {spec} timed out after 10s ({exc}); "
            "treating it as absent",
            file=sys.stderr,
        )
        return None
    return result.stdout if not result.returncode else None


def moved(root: Path, home_path: str) -> tuple[str, str] | None:
    """`(old, new)` when this commit moves the version home, else None.

    `old` is HEAD's value and `new` the index's (the working tree's when the index has no
    entry). No HEAD, or a version home HEAD does not hold, is not a move: a first commit
    cannot be said to move a version that did not exist.
    """
    old = _commits.version_from(_git_show(root, f"HEAD:{home_path}"), home_path)
    if old is None:
        return None
    new = _commits.version_from(_git_show(root, f":{home_path}"), home_path)
    if new is None:
        path = root / home_path
        new = _commits.version_from(
            path.read_text(encoding="utf-8") if path.is_file() else None, home_path
        )
    if new is None or new == old:
        return None
    return old, new


def main(argv: list[str]) -> int:
    """Gate a commit message against the release-only version rule; return an exit code."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("commit_msg_file", type=Path)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    message = "\n".join(
        _commits.strip_noise(args.commit_msg_file.read_text(encoding="utf-8"))
    )
    subject = next((line for line in message.splitlines() if line.strip()), "")
    if subject.lower().startswith(_commits.SKIP_PREFIXES):
        return 0  # a merge or a revert git wrote: not a commit this rule grades

    home = _commits.version_home(args.root)
    if home is None:
        return 0  # no version home, so nothing can move it
    home_path, _ = home
    move = moved(args.root, home_path)
    if move is None:
        return 0
    old, new = move
    named = _commits.release_of(message)
    if named == new:
        return 0
    if named is not None:
        why = f"the subject names {named}, but the index puts {home_path} at {new}"
    else:
        why = "only a release commit may move it"
    print(
        f"check_version_bump: {home_path} moves {old} -> {new}, and {why}. A version "
        f"moves only in a release commit, subject 'chore(release): X.Y.Z', which "
        f"'bump_version.py --release X.Y.Z' prepares at the number the owner picks. "
        f"Put {home_path} back to {old} for this commit. See shared/COMMITS.md 'Releases'.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
