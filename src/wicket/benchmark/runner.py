"""The benchmark run: a process entry, not a command of the CLI.

``benchmark run`` starts this process detached, in its own session, as
``main([results_file])`` through `wicket.benchmark.lib.launch.RUNNER` (``python -c``), so
it has no ``__main__`` guard and no parser: the results file already holds the run's
settings. It prints the worker's progress lines (counts and round numbers only). It
passes the in-process filter, ``wicket.root.api.filter_root``, to the worker
(`wicket.benchmark.lib.rounds.execute`), which may not import an api itself; that is why
this entry sits in the faces layer, as ``mailjobs``'s waiter does.

It sets up no wicket logging: the filter's own lines name the account they read, so they
go nowhere, and a ``NullHandler`` keeps Python's last-resort handler from printing them
into the run's output file.
"""

from __future__ import annotations

import logging
from pathlib import Path

from wicket.benchmark.lib import rounds
from wicket.env import LOGGER_NAME
from wicket.root.api import filter_root


def _say(line: str) -> None:
    """A progress line, to the run's output file."""
    print(line, flush=True)


def main(argv: list[str]) -> int:
    """Run the run whose results file is ``argv[0]``; return its exit code."""
    logging.getLogger(LOGGER_NAME).addHandler(logging.NullHandler())
    return rounds.execute(Path(argv[0]), filter_root, _say)
