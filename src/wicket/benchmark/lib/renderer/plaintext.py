"""The benchmark views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no store and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them.
"""

from __future__ import annotations

import sys

from ..results import RunBenchmark


def print_run(result: RunBenchmark) -> None:
    """``benchmark run``: the run started, and where to read it as it goes."""
    how = "picked by this run, written when it starts" if result["picked"] else "reused"
    print(f"run: {result['id']} ({result['suite']}), pid {result['pid']}")
    print(f"results: {result['results']}")
    print(f"output: {result['output']}")
    print(f"queries: {result['queries']} ({how})")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty."""
    print(message, file=sys.stderr)
