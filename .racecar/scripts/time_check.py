#!/usr/bin/env python3
"""Time `make check` and `make check-full`, each on the core budget and on one core.

Four runs, one at a time, in this order: `make check` on the core budget, `make check` on one
core, `make check-full` on the core budget, `make check-full` on one core. The core budget is
the gate as it runs by default (`lib/shared/_cores.py`, the number racecar.mk passes to
pytest's workers and pylint's `-j`); one core is the same gate with `RC_CORES=1`. No run
starts before the one before it has ended, and each records when it started and ended.

The report is one table: a row per gate, a column per core count, each run's seconds in its
cell. The times are reported as they are, against no target.

With `--diagnostics` it then times each leg alone, on the core budget, the component
analysis. A leg is a target a gate runs. `check`'s legs are the leaves under `check` in
make's own database, so a Makefile that adds a target to `_check` adds a leg here too.
`check-full`'s legs are the leaves under each target `CHECK_FULL_LEGS` names. A target with
prerequisites and no recipe only groups them, so it is replaced by its prerequisites; so is
a public gate that names its private body (`check: _check`), whatever its own recipe does.
Each distinct leg runs once, alone; the legs' sum is what a gate costs leg by leg.

The one-minute load average is taken before each run, because a timing taken on a busy
machine measures the machine.

Each run's output goes to its own log under `--logs` (a new temporary folder by default),
and the report names the folder. Each log line starts with the seconds since its run
started, so a leg's parts are timed by the same run that timed the leg.

Usage:
    .venv/bin/python .racecar/scripts/time_check.py
    .venv/bin/python .racecar/scripts/time_check.py --diagnostics
    .venv/bin/python .racecar/scripts/time_check.py --json

Exit codes: 0 every run passed, 1 a run failed (its time is still reported), 2 the gates
could not be read from make (`--diagnostics` only).

Complexity: four make runs; with --diagnostics, one more per distinct leg.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from lib.shared import _cores

GATES = ("check", "check-full")
# The variable racecar.mk names `check-full`'s legs in.
FULL_LEGS_VAR = "CHECK_FULL_LEGS"
_RULE = re.compile(r"^([A-Za-z0-9_.%/-]+):(?![:=])(.*)$")
_VAR = re.compile(rf"^{FULL_LEGS_VAR} :?= (.*)$", re.M)


class Unreadable(Exception):
    """The gates could not be read from make's database."""


@dataclass(frozen=True)
class Run:
    """One make run: its target and core count (None: the budget), wall seconds, exit
    status, the load before it, when it started and ended (seconds since the first run
    started), and its log."""

    target: str
    cores: int | None
    seconds: float
    exit: int
    load: float
    started: float
    ended: float
    log: str


def database(make: list[str], root: Path) -> str:
    """Make's printed database for the repo at `root`; `-q` runs no recipe."""
    return subprocess.run(
        [*make, "-pq", "--no-print-directory"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    ).stdout


def rules(db: str) -> dict[str, tuple[list[str], bool]]:
    """Each target's `(prerequisites, has a recipe)`, read from make's database."""
    lines = db.splitlines()
    found: dict[str, tuple[list[str], bool]] = {}
    for i, line in enumerate(lines):
        match = _RULE.match(line)
        if not match:
            continue
        recipe = False
        for later in lines[i + 1 :]:
            if not later:
                break
            if later.startswith("\t"):
                recipe = True
                break
        prereqs = [p for p in match.group(2).split() if p != "|"]
        found[match.group(1)] = (prereqs, recipe)
    return found


def leaves(table: dict[str, tuple[list[str], bool]], target: str) -> list[str]:
    """The targets that do the work under `target`, in order, each once.

    A public gate that names its private body (`check: _check`) is read through that body
    even when it carries a recipe of its own: the recipe tidies up after the run.
    """
    prereqs, recipe = table.get(target, ([], True))
    if not prereqs or (recipe and f"_{target}" not in prereqs):
        return [target]
    out: list[str] = []
    for prereq in prereqs:
        for leaf in leaves(table, prereq):
            if leaf not in out:
                out.append(leaf)
    return out


def gate_legs(db: str) -> dict[str, list[str]]:
    """Each gate's legs; raises `Unreadable` when make names no `check` or no full legs."""
    table = rules(db)
    if "check" not in table:
        raise Unreadable("make defines no `check` target here")
    named = _VAR.search(db)
    if not named:
        raise Unreadable(f"make defines no {FULL_LEGS_VAR}; sync racecar")
    full: list[str] = []
    for leg in named.group(1).split():
        for leaf in leaves(table, leg):
            if leaf not in full:
                full.append(leaf)
    return {"check": leaves(table, "check"), "check-full": full}


def run(
    make: list[str],
    root: Path,
    target: str,
    logs: Path,
    origin: float,
    *,
    cores: int | None = None,
) -> Run:
    """Run one target alone and time it; its output goes to its own log.

    `cores` sets `RC_CORES` on make's command line; None runs the gate as it runs by
    default. Each log line starts with the seconds since the run started, when the line
    arrived, so where a leg's time goes is read from its log and never measured by running
    it again. `origin` is the monotonic time the first run started.
    """
    name = target if cores is None else f"{target}-{cores}-core"
    log = logs / f"{name}.log"
    args = [*make, "--no-print-directory", target]
    if cores is not None:
        args.append(f"RC_CORES={cores}")
    load = round(os.getloadavg()[0], 1)
    start = time.monotonic()
    with log.open("w", encoding="utf-8") as out:
        with subprocess.Popen(
            args,
            cwd=root,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        ) as proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                out.write(f"{time.monotonic() - start:8.2f}  {line}")
    ended = time.monotonic()
    return Run(
        target,
        cores,
        round(ended - start, 1),
        proc.returncode,
        load,
        round(start - origin, 1),
        round(ended - origin, 1),
        str(log),
    )


def measure(
    make: list[str], root: Path, logs: Path, diagnostics: bool = False
) -> dict[str, object]:
    """The four gate runs, one after another; with `diagnostics`, then each leg alone."""
    legs = gate_legs(database(make, root)) if diagnostics else {}
    origin = time.monotonic()
    budget = _cores.cores()
    runs = []
    for gate in GATES:
        for cores in (None, 1):
            runs.append(run(make, root, gate, logs, origin, cores=cores))
    record: dict[str, object] = {
        "cpus": os.cpu_count(),
        "budget": budget,
        "runs": [asdict(r) for r in runs],
        "logs": str(logs),
    }
    if diagnostics:
        order: list[str] = []
        for gate in GATES:
            order += [leg for leg in legs[gate] if leg not in order]
        times = {leg: run(make, root, leg, logs, origin) for leg in order}
        record["legs"] = [asdict(times[leg]) for leg in order]
        record["leg_sums"] = {
            gate: round(sum(times[leg].seconds for leg in legs[gate]), 1)
            for gate in GATES
        }
    return record


def failed(record: dict[str, object]) -> bool:
    """Whether any gate run, or any leg run, exited non-zero."""
    runs = record["runs"]
    legs = record.get("legs", [])
    assert isinstance(runs, list) and isinstance(legs, list)
    return any(r["exit"] for r in runs + legs)


def _cell(r: dict[str, object]) -> str:
    """One run's seconds, and its exit when it failed."""
    text = f"{r['seconds']:.1f}s"
    return text if not r["exit"] else f"{text} (exit {r['exit']})"


def render(record: dict[str, object]) -> str:
    """The record as one table, gates by core count; then, with legs, each leg alone."""
    runs = record["runs"]
    legs = record.get("legs", [])
    assert isinstance(runs, list) and isinstance(legs, list)
    budget = record["budget"]
    many = f"{budget} cores" if budget != 1 else "1 core (budget)"
    cell = {(r["target"], r["cores"]): _cell(r) for r in runs}
    rows = [["", many, "1 core"]] + [
        [gate, cell[(gate, None)], cell[(gate, 1)]] for gate in GATES
    ]
    widths = [max(len(row[i]) for row in rows) for i in range(3)]
    lines = [
        f"time_check: {record['cpus']} CPUs; four runs, one at a time",
        *(
            "  " + "  ".join(c.ljust(w) for c, w in zip(row, widths)).rstrip()
            for row in rows
        ),
        "  load before each run: "
        + ", ".join(f"{r['target']} {r['cores'] or budget}: {r['load']}" for r in runs),
    ]
    if legs:
        width = max([len(leg["target"]) for leg in legs] + [10])
        lines.append(f"  each leg alone (--diagnostics), {many}:")
        for leg in sorted(legs, key=lambda r: -r["seconds"]):
            lines.append(
                f"    {leg['target']:<{width}}  {leg['seconds']:7.1f}  exit {leg['exit']}"
                f"  load {leg['load']}"
            )
        sums = record["leg_sums"]
        assert isinstance(sums, dict)
        for gate, seconds in sums.items():
            lines.append(f"  {gate}: {seconds:.1f}s, the sum of its legs alone")
    lines.append(f"  logs: {record['logs']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Time both gates; print the table, or the record as JSON."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the repo")
    parser.add_argument("--make", default="make", help="the make command")
    parser.add_argument("--logs", type=Path, default=None, help="where logs go")
    parser.add_argument("--json", action="store_true", help="print the record")
    parser.add_argument(
        "--diagnostics", action="store_true", help="also time each leg alone"
    )
    args = parser.parse_args(argv)
    logs = args.logs or Path(tempfile.mkdtemp(prefix="time-check-"))
    logs.mkdir(parents=True, exist_ok=True)
    try:
        record = measure(shlex.split(args.make), args.root, logs, args.diagnostics)
    except Unreadable as exc:
        print(f"time_check: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(record, indent=2) if args.json else render(record))
    return 1 if failed(record) else 0


if __name__ == "__main__":
    sys.exit(main())
