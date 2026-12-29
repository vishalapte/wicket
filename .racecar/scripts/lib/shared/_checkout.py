"""The repo a command runs for: its main checkout, and the name every per-repo folder takes.

A repo's name keys its crontab block and its folders `~/.config/<repo>/` and
`~/.local/state/<repo>/`. It is the folder name of the repo's main checkout, the first
`worktree` entry of `git worktree list --porcelain`, even from a linked worktree. Named after a
worktree instead, a `make cron` there would read another cronjobs folder, write a second block
that the repo's own run never removes, and point it into a folder that is deleted with the
worktree. Asked of `git worktree list` and not of `--git-common-dir`, whose parent in a
submodule is `.git/modules/<name>`. A bare repo has no main checkout, and that is refused.

`install_cron.sh` and the delivered `cron/job.sh` are bash, so they ask `print_checkout` through
`python -c`, as `racecar.mk` asks `_cores.py`: install_cron.sh with the `python3` make puts first
on PATH, job.sh with the repo's venv Python or else `python3`. `edgecase.py` calls
`checkout_name`. Standard library only, so the system `python3` runs it too.

Complexity: O(w) in the repo's worktrees.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def main_checkout(where: Path | str) -> Path:
    """The main checkout of the repo `where` is in, even when `where` is a linked worktree.

    Raises RuntimeError when `where` is not in a git work tree, or the repo is bare.
    """
    try:
        done = subprocess.run(
            ["git", "-C", str(where), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:  # git is not installed
        raise RuntimeError(f"cannot run git: {exc}") from exc
    lines = done.stdout.splitlines()
    if done.returncode != 0 or not lines:
        raise RuntimeError(f"{where} is not inside a git work tree")
    top = Path(lines[0].removeprefix("worktree "))
    if len(lines) > 1 and lines[1] == "bare":
        raise RuntimeError(f"{top} is a bare repository; there is no main checkout")
    return top


def checkout_name(where: Path | str) -> str:
    """The name of the repo `where` is in: its main checkout's folder name."""
    return main_checkout(where).name


def print_checkout(prog: str, where: str) -> int:
    """For a bash caller: print the main checkout and the repo's name, one per line; 0.

    When there is none, print `<prog>: <why>` on stderr and return 1.
    """
    try:
        top = main_checkout(where)
    except RuntimeError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
    print(top)
    print(top.name)
    return 0
