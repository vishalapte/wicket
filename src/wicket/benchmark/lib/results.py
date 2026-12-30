"""The shapes the benchmark api returns, and the shape of a run's results file.

The one home of every benchmark shape. The api returns `RunBenchmark`, the renderer reads
it, and ``output()`` publishes it as JSON Schema; the run writes `RunFile`. A result holds
JSON types only. None of them holds a real value of the mail: an account is ``acct_NN``
(its place among the sorted accounts), a query is its label and its shape; the real values
are in the query file alone.
"""

from __future__ import annotations

from typing import Literal, TypedDict

Status = Literal["running", "done", "failed"]
Kind = Literal["first", "warmup", "measured"]  # a round's


class RunBenchmark(TypedDict):
    """What ``benchmark run`` returns once the run has started: where to read it."""

    object: Literal["benchmark_run"]
    id: str  # the UTC time the run started, YYYYMMDDTHHMMSSZ
    suite: str
    pid: int  # the detached run's process
    results: str  # the results file the run writes as it goes
    output: str  # the run's stdout and stderr
    queries: str  # the query file: the one given, or the one this run picks and writes
    picked: bool  # whether the run picks the queries and writes that file


class Stats(TypedDict):
    """Wall time in milliseconds over the measured runs."""

    n: int
    min: float
    median: float
    mean: float
    p95: float
    max: float
    stdev: float


class ModeResult(TypedDict):
    """One query timed one way, or one baseline."""

    first_ms: float | None  # the first run, before any warm-up
    samples_ms: list[float]  # the measured runs, in round order
    stats: Stats | None
    cpu_ms_median: float | None  # user + system
    maxrss_kib: int | None  # a CLI child's peak resident size, the largest seen
    rows: int | None  # rows the in-process call returned (``api`` only)
    set_hash: str | None  # the in-process result set's hash (``api`` only)
    refused: str | None  # the refusal's code (``api``), or ``exit <n>`` (a CLI mode)


class CheckResult(TypedDict):
    """One query's result set, found three ways after the timing."""

    status: Literal["agree", "disagree", "corpus changed", "refused"]
    independent: int
    api: int | None
    cli: int | None


class QueryResult(TypedDict):
    """One query of the suite: its label's shape, its scope, its timings, its check."""

    shape: str
    scope: str | None  # acct_NN, or None for every account
    modes: dict[str, ModeResult]
    check: CheckResult | None


class Round(TypedDict):
    """One round: every pair once, in a seeded shuffled order."""

    round: int
    kind: Kind
    load1: float
    signature: str  # the manifests' sha256 (names, sizes, mtimes), 16 hex digits
    changed: bool  # whether it differs from the run's first


class Host(TypedDict):
    """What ran the run, so a later run can tell whether it is comparable."""

    version: str | None
    commit: str | None
    python: str
    platform: str
    cpus: int | None
    load1: float  # at the start; recorded, never acted on


class Settings(TypedDict):
    """What the run was asked to do, written by ``run`` before the run starts."""

    runs: int
    warmups: int
    seed: int
    queries: str
    picked: bool


class RunFile(TypedDict):
    """A run's results file, ``<state>/wicket/benchmark/<id>.json``, ``0600``."""

    object: Literal["benchmark_results"]
    id: str
    suite: str
    status: Status
    started: str
    ended: str | None
    pid: int | None
    exit_code: int | None
    error: str | None  # the exception's type, on failure
    disagreements: int | None
    refused: int | None
    corpus_changed: bool | None
    settings: Settings
    host: Host
    queries_sha256: str | None
    missing: list[str]  # labels the pick left out: the archive held no value for them
    rounds: list[Round]
    queries: dict[str, QueryResult]
    baselines: dict[str, ModeResult]
