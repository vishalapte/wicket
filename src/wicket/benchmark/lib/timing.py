"""One timed sample, and the statistics of many: the 2026-12-30 harness's measures.

A CLI sample is a child process, its stdout and stderr thrown away, reaped by ``wait4`` for
its CPU time and peak resident size. An in-process sample is a call after a ``gc.collect``,
its CPU time from ``getrusage``. Moved from the harness's ``bench_timing.py`` and
``benchlib.py``, with the same formulas, so a run here compares with that one.
"""

from __future__ import annotations

import gc
import hashlib
import os
import resource
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from wicket.env import ACCOUNTS_DIRNAME

from .results import Stats

# ru_maxrss is bytes on macOS and KiB on Linux.
_RSS_DIVISOR = 1024 if sys.platform == "darwin" else 1


@dataclass(frozen=True)
class Sample:
    """One run: wall and CPU milliseconds, the exit code (CLI), the peak size (CLI)."""

    wall_ms: float
    cpu_ms: float
    exit_code: int | None = None
    maxrss_kib: int | None = None


def cli(argv: list[str], cwd: Path, env: dict[str, str]) -> Sample:
    """Run ``argv`` in ``cwd`` with ``env``, its output thrown away, and time it."""
    start = time.perf_counter_ns()
    with subprocess.Popen(
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        env=env,
    ) as child:
        _pid, status, usage = os.wait4(child.pid, 0)
        wall = time.perf_counter_ns() - start
        child.returncode = os.waitstatus_to_exitcode(status)
    return Sample(
        wall_ms=wall / 1e6,
        cpu_ms=(usage.ru_utime + usage.ru_stime) * 1000,
        exit_code=child.returncode,
        maxrss_kib=usage.ru_maxrss // _RSS_DIVISOR,
    )


def inproc(fn: Callable[[], object]) -> tuple[Sample, object]:
    """Call ``fn`` and time it; return the sample and what it returned."""
    gc.collect()
    before = resource.getrusage(resource.RUSAGE_SELF)
    start = time.perf_counter_ns()
    result = fn()
    wall = time.perf_counter_ns() - start
    after = resource.getrusage(resource.RUSAGE_SELF)
    cpu = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
    return Sample(wall_ms=wall / 1e6, cpu_ms=cpu * 1000), result


def stats(xs: list[float]) -> Stats | None:
    """min, median, mean, p95, max and stdev of ``xs``; None when it is empty."""
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return {
        "n": n,
        "min": s[0],
        "median": statistics.median(s),
        "mean": statistics.fmean(s),
        "p95": s[min(n - 1, int(round(0.95 * (n - 1))))],
        "max": s[-1],
        "stdev": statistics.stdev(s) if n > 1 else 0.0,
    }


def set_hash(items: Iterable[str]) -> str:
    """The sha256 of the sorted items, one per line, 16 hex digits."""
    return hashlib.sha256("\n".join(sorted(items)).encode("utf-8")).hexdigest()[:16]


def signature(mail_root: Path, accounts: list[str]) -> str:
    """The manifests as they stand: each shard's account, name, size and mtime, hashed."""
    parts: list[str] = []
    for account in accounts:
        folder = mail_root / ACCOUNTS_DIRNAME / account / "manifest"
        for shard in sorted(folder.glob("*.jsonl")):
            st = shard.stat()
            parts.append(
                f"{account}\x00{shard.name}\x00{st.st_size}\x00{st.st_mtime_ns}"
            )
    return set_hash(parts)
