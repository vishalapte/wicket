"""Where a run's files live, and how ``run`` starts the run detached.

Every file a run writes is under ``$XDG_STATE_HOME/wicket/benchmark/`` (owner-only),
each owner-read-write: ``<id>.json`` the results, ``<id>.out`` the run's output,
and, when the run picks, ``queries-<id>.json`` the query file. ``<id>`` is the UTC
second the run started.

The run is `RUNNER`, started with ``python -c`` in its own session, its stdin
``/dev/null``, its stdout and stderr the output file, never waited for, as ``mailjobs run``
starts its waiter. Its one argument is the results file, which already holds its
settings, so it has no command line of its own. Every child gets ``PYTHONPATH`` the
folder this wicket is imported from, so the run, and the ``wicket filter`` it times, run
this code and no other installed copy; and ``WICKET_DATA_DIR`` the mail root this
process reads.
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
import wicket.log as log  # pylint: disable=consider-using-from-import
from wicket.errors import ApiError

from .results import RunBenchmark, RunFile

RUNNER = (
    "import sys; from wicket.benchmark.runner import main; "
    "raise SystemExit(main(sys.argv[1:]))"
)

# The folder holding the ``wicket`` package this process runs.
IMPORT_ROOT = Path(__file__).resolve().parents[3]

# 2026-12-30's seed, so a run's order of pairs is the order that run used.
SEED = 20261230


def bench_dir() -> Path:
    """``$XDG_STATE_HOME/wicket/benchmark``, beside wicket's log folder."""
    return env.resolve_wicket_log_path().parents[1] / "benchmark"


def child_env(**extra: str) -> dict[str, str]:
    """This process's environment, with ``PYTHONPATH`` and ``WICKET_DATA_DIR`` set."""
    out = dict(os.environ)
    rest = out.get("PYTHONPATH")
    out["PYTHONPATH"] = str(IMPORT_ROOT) + (os.pathsep + rest if rest else "")
    out["WICKET_DATA_DIR"] = str(env.MAIL_ROOT)
    out.update(extra)
    return out


def now_utc() -> str:
    """The time now, in UTC, to the second."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write(path: Path, data: RunFile) -> None:
    """Replace the results file at ``path`` with ``data``, whole (``0600``)."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def read(path: Path) -> RunFile:
    """The results file at ``path``."""
    data: RunFile = json.loads(path.read_text(encoding="utf-8"))
    return data


def _commit() -> str | None:
    """The commit of the checkout this wicket runs from, or None when it is no checkout."""
    try:
        out = subprocess.run(
            ["git", "-C", str(IMPORT_ROOT), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        log.caught(exc)
        return None
    return out.stdout.strip() or None


def _new(path: Path) -> int:
    """Create ``path``, ``0600``; raise `ApiError` when a run already took its name."""
    try:
        return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ApiError(
            f"benchmark run: a run named {path.stem} exists; start again in a second"
        ) from exc


def start(suite: str, queries: Path | None, runs: int, warmups: int) -> RunBenchmark:
    """Write a new run's results file with its settings, start the run, and return.

    The results file reads ``status: running`` from here on; the run itself records its
    pid, its rounds and its outcome. When the run cannot be started, its two files are
    removed and the ``OSError`` raised, so a start that failed leaves nothing.
    """
    folder = bench_dir()
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)  # mkdir's mode is umask-masked
    started = datetime.now(timezone.utc)
    run_id = started.strftime("%Y%m%dT%H%M%SZ")
    results = folder / f"{run_id}.json"
    output = folder / f"{run_id}.out"
    picked = queries is None
    query_file = (
        queries.resolve() if queries is not None else folder / f"queries-{run_id}.json"
    )
    data: RunFile = {
        "object": "benchmark_results",
        "id": run_id,
        "suite": suite,
        "status": "running",
        "started": started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ended": None,
        "pid": None,
        "exit_code": None,
        "error": None,
        "disagreements": None,
        "refused": None,
        "corpus_changed": None,
        "settings": {
            "runs": runs,
            "warmups": warmups,
            "seed": SEED,
            "queries": str(query_file),
            "picked": picked,
        },
        "host": {
            "version": log.running_version(),
            "commit": _commit(),
            "python": platform.python_version(),
            "platform": platform.platform(),
            "cpus": os.cpu_count(),
            "load1": os.getloadavg()[0],
        },
        "queries_sha256": None,
        "missing": [],
        "rounds": [],
        "queries": {},
        "baselines": {},
    }
    os.close(_new(results))
    write(results, data)
    out_fd = _new(output)
    try:
        pid = spawn([sys.executable, "-c", RUNNER, str(results)], out_fd, folder)
    except OSError:
        results.unlink()
        output.unlink()
        raise
    finally:
        os.close(out_fd)
    return {
        "object": "benchmark_run",
        "id": run_id,
        "suite": suite,
        "pid": pid,
        "results": str(results),
        "output": str(output),
        "queries": str(query_file),
        "picked": picked,
    }


def spawn(argv: list[str], out_fd: int, cwd: Path) -> int:
    """Start ``argv`` in its own session, its output to ``out_fd``; return its pid."""
    # Never waited for: the run outlives this process, and records its own end.
    child = subprocess.Popen(  # pylint: disable=consider-using-with
        argv,
        stdin=subprocess.DEVNULL,
        stdout=out_fd,
        stderr=out_fd,
        cwd=cwd,
        env=child_env(),
        start_new_session=True,
        close_fds=True,
    )
    return child.pid
