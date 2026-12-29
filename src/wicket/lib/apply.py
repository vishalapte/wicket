"""``--apply``: the acting flag of a verb that writes the owner's maps or config.

alias, account routes, exclude and account write files the owner authored and no command can
rebuild, so each of their writing verbs plans by default and writes only with
``--apply``. ``--dry-run`` names the default; giving both is a usage error, exit 2,
nothing done. The one home of both flags and of the line a dry run ends with.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping


def add_flags(verb: argparse.ArgumentParser) -> None:
    """``--apply`` and ``--dry-run`` on ``verb``, mutually exclusive."""
    group = verb.add_mutually_exclusive_group()
    group.add_argument(
        "--apply",
        action="store_true",
        help="Write the change. Without it nothing is written.",
    )
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="Write nothing; show what would change (the default).",
    )


def print_dry_run(result: Mapping[str, object]) -> None:
    """After a dry run's text view, the line that says nothing was written."""
    if result.get("dry_run"):
        print("dry run: nothing written; pass --apply to write")
