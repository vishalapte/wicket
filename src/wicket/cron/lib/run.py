"""One cron job's run: the steps it takes, each a child process of the running Python.

wicket's four jobs are the steps their scripts in ``scripts/cron/`` took, kept as they were:

- ``fetch_last2d``: clear every HALT older than 720 minutes, then for each account in
  ``~/.config/wicket/accounts`` with an ``imap.json``, ``fetch --last 2d --non-interactive``
  then ``ingest --staged --no-index``, each logged as ``cron.run`` and ``cron.exit`` in
  ``wicket.log`` and its output dropped; then, once, ``wicket.index refresh`` (the search
  index, refreshed after the last account and never per account), then ``wicket.summary
  refresh``, each with its output in ``cron.log``. One step's failure does not stop the
  next. On macOS each fetch runs under ``caffeinate -i``.
- ``fetch_full``: the same, with no ``--last``.
- ``mailjobs``: ``wicket.mailjobs run --last 2d --apply``, its output dropped (it names the
  messages it matched) and its errors in ``cron.log``.
- ``summary``: ``wicket.summary refresh``, its output in ``cron.log``.

racecar's two run racecar's own script from the racecar folder (`jobs.racecar_dir`):
``snapshot.py`` or ``syncdata.py --config ~/.config/wicket/cronjobs/<job> --apply``, under the
running Python, its output in ``cron.log``. Each run starts with a ``<UTC time> <job>`` line
in ``cron.log``. A job exits 1 when any step failed, else 0.

`call` is the only code that starts a step.

Complexity: O(a) steps in the accounts.
"""

from __future__ import annotations

import logging
import os
import shlex
import subprocess
import sys
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

from wicket.env import account_dirs, resolve_cron_log_path, resolve_cronjobs_dir
from wicket.log import event

from .results import CronStep, RunCron

logger = logging.getLogger(__name__)

#: macOS's keep-awake, used where it exists.
CAFFEINATE = Path("/usr/bin/caffeinate")
#: The window the hourly fetch reads: ``--last 2d``.
FETCH_LAST = "2d"
#: The window the mailjobs job hands to its handlers: ``--last 2d``.
MAILJOBS_LAST = "2d"
#: The age in minutes past which a fetch job clears a HALT before it fetches.
RESUME_AFTER_MIN = 720
#: The folders a racecar job's PATH starts with, as racecar's cron wrappers set it.
_PATH_FIRST = ("~/.local/bin", "/opt/homebrew/bin", "/usr/local/bin")


def call(argv: Sequence[str], out: IO[str] | int, err: IO[str] | int, path: str) -> int:
    """Run ``argv`` with ``PATH`` as given, its output to ``out`` and ``err``; its exit code."""
    return subprocess.run(
        list(argv),
        stdout=out,
        stderr=err,
        check=False,
        env={**os.environ, "PATH": path},
    ).returncode


def _wicket(*args: str) -> list[str]:
    return [sys.executable, "-m", *args]


def _step(
    steps: list[CronStep], argv: Sequence[str], out: IO[str] | int, err: IO[str] | int
) -> int:
    code = call(argv, out, err, os.environ.get("PATH", ""))
    steps.append({"object": "cron_step", "command": shlex.join(argv), "code": code})
    return code


def _logged(
    steps: list[CronStep],
    account: str | None,
    verb: str,
    args: str,
    argv: Sequence[str],
) -> int:
    """A step whose output is dropped, logged as ``cron.run`` then ``cron.exit``."""
    logger.info("", extra=event("cron.run", account=account, verb=verb, args=args))
    code = _step(steps, argv, subprocess.DEVNULL, subprocess.DEVNULL)
    logger.info("", extra=event("cron.exit", account=account, verb=verb, code=code))
    return code


def _fetch(steps: list[CronStep], last: Sequence[str], cron_log: IO[str]) -> bool:
    """fetch_accounts.sh's steps, then the summaries; whether every step exited 0."""
    ok = (
        _logged(
            steps,
            None,
            "halt clear",
            f"--all --min {RESUME_AFTER_MIN}",
            _wicket("wicket.halt", "clear", "--all", "--min", str(RESUME_AFTER_MIN)),
        )
        == 0
    )
    awake = [str(CAFFEINATE), "-i"] if CAFFEINATE.exists() else []
    for folder in account_dirs():
        account = folder.name
        fetch = _wicket(
            "wicket", "fetch", "--mail-account", account, "--non-interactive", *last
        )
        if _logged(steps, account, "fetch", " ".join(last), awake + fetch) != 0:
            ok = False
        staged = _wicket(
            "wicket", "ingest", "--staged", "--mail-account", account, "--no-index"
        )
        if _logged(steps, account, "ingest --staged", "", staged) != 0:
            ok = False
    cron_log.flush()
    if _step(steps, _wicket("wicket.index", "refresh"), cron_log, cron_log) != 0:
        ok = False
    if _step(steps, _wicket("wicket.summary", "refresh"), cron_log, cron_log) != 0:
        ok = False
    return ok


def _racecar(steps: list[CronStep], job: str, racecar: Path, cron_log: IO[str]) -> bool:
    """racecar's ``<job>.py`` under the running Python, reading wicket's own job file."""
    settings = resolve_cronjobs_dir() / job
    argv = [
        sys.executable,
        str(racecar / f"{job}.py"),
        "--config",
        str(settings),
        "--apply",
    ]
    first = os.pathsep.join(str(Path(p).expanduser()) for p in _PATH_FIRST)
    path = os.pathsep.join(filter(None, [first, os.environ.get("PATH", "")]))
    code = call(argv, cron_log, cron_log, path)
    steps.append({"object": "cron_step", "command": shlex.join(argv), "code": code})
    return code == 0


def run(job: str, racecar: Path | None) -> RunCron:
    """Run ``job``'s steps, appending to ``cron.log``; ``racecar`` is the racecar folder,
    needed only by ``snapshot`` and ``syncdata``."""
    cron_log_path = resolve_cron_log_path()
    cron_log_path.parent.mkdir(parents=True, exist_ok=True)
    steps: list[CronStep] = []
    with cron_log_path.open("a", encoding="utf-8") as cron_log:
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        cron_log.write(f"{stamp} {job}\n")
        cron_log.flush()
        if job == "fetch_last2d":
            ok = _fetch(steps, ["--last", FETCH_LAST], cron_log)
        elif job == "fetch_full":
            ok = _fetch(steps, [], cron_log)
        elif job == "mailjobs":
            argv = _wicket("wicket.mailjobs", "run", "--last", MAILJOBS_LAST, "--apply")
            ok = _step(steps, argv, subprocess.DEVNULL, cron_log) == 0
        elif job == "summary":
            argv = _wicket("wicket.summary", "refresh")
            ok = _step(steps, argv, cron_log, cron_log) == 0
        else:
            assert racecar is not None, "the api refuses a racecar job with no folder"
            ok = _racecar(steps, job, racecar, cron_log)
    return {"object": "cron_run", "job": job, "steps": steps, "code": 0 if ok else 1}
