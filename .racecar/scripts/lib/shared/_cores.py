"""The core budget: how many processes one gate run may keep busy at once.

The one home of the formula. `racecar.mk` asks `cores()` once per run, when `RC_CORES` is
unset, and exports the answer as `RC_CORES`, so every process the run starts reads the same
budget: pylint's `-j`, pytest-xdist's `-n`, and the thread pools of the CLI audit and of
`surface`. A gate never takes every core: a quarter of them, at most four, at least one.

An explicit `RC_CORES` is the caller's choice and is kept when it is a positive integer.
Any other explicit value (empty, `0`, negative, not a number) is 1: a typo never reads as
"every core". `racecar.mk` applies the same rule to a value it receives, and a test holds
the two in step.

Runs on the system `python3` as well as the venv's, because make may ask before a venv
exists.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping

#: The variable that carries the budget between processes.
ENV = "RC_CORES"
#: A gate takes at most this many cores, however many the machine has.
CAP = 4
#: A gate takes one core in this many.
SHARE = 4

_COUNT = re.compile(r"[0-9]+")


def budget(cpus: int) -> int:
    """`max(1, min(cpus // SHARE, CAP))`: the budget on a machine with `cpus` cores."""
    return max(1, min(cpus // SHARE, CAP))


def cores(environ: Mapping[str, str] | None = None) -> int:
    """The budget: an explicit positive-integer `RC_CORES`, 1 for any other explicit value,
    else `budget()` of this machine's core count."""
    env = os.environ if environ is None else environ
    raw = env.get(ENV)
    if raw is None:
        return budget(os.cpu_count() or 1)
    if _COUNT.fullmatch(raw) and int(raw) > 0:
        return int(raw)
    return 1
