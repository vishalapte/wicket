"""The mailjobs views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from wicket.lib.apply import print_dry_run

from ..results import FailuresMailjobs, Job, ListMailjobs, RunMailjobs

logger = logging.getLogger(__name__)


def _where(job: Job) -> str:
    """``app``, then the row's file and index where they are known."""
    where = job["app"]
    if job["mailjobs_json"] is not None:
        where += f" {job['mailjobs_json']}"
    if job["row_index"] is not None:
        where += f"[{job['row_index']}]"
    return where


def _state(job: Job, ready: str) -> str:
    """``ready`` and the accounts the job reads, or ``skip`` and why."""
    if job["status"] == "skip":
        unknown = job["unknown_accounts"]
        return f"skip ({job['reason']}{': ' + ', '.join(unknown) if unknown else ''})"
    return f"{ready}, reads {', '.join(job['accounts'])}"


def _home(path: str) -> str:
    """``path`` with the home folder written as ``~``."""
    home = str(Path.home())
    if path == home or path.startswith(home + os.sep):
        return "~" + path[len(home) :]
    return path


def print_list(result: ListMailjobs) -> None:
    """``mailjobs list`` as text: one line per rows file, with its rows a run would start
    (Pass), would skip (Fail) and both (Total), ``-`` for none. An app switched off in its
    settings, an app whose handlers.json lists no file, and a rows file with no row, have
    no line; ``--json`` lists every job.
    """
    counts: dict[tuple[str, str | None], list[int]] = {}
    for job in result["data"]:
        if job["reason"] in ("mailjobs_off", "no_handlers_json"):
            continue
        tally = counts.setdefault((job["app"], job["mailjobs_json"]), [0, 0])
        tally[1 if job["status"] == "skip" else 0] += 1
    if not counts:
        print("no row listed")
        return
    width = max(len("App"), *(len(app) for app, _ in counts))
    print(f"{'App':<{width}}{'Pass':>8}{'Fail':>8}{'Total':>8}    Handlers")
    for (app, path), (ready, skipped) in counts.items():
        cells = "".join(f"{n or '-':>8}" for n in (ready, skipped, ready + skipped))
        print(f"{app:<{width}}{cells}    {_home(path) if path else '-'}")


def print_run(result: RunMailjobs) -> None:
    """``mailjobs run`` as text: one line per job, each matched id under it on a dry run,
    then the totals."""
    ready = "would start" if result["dry_run"] else "not started"
    for job in result["data"]:
        state = _state(job, "started" if job["started"] else ready)
        print(f"{_where(job)}: {len(job['matched'])} matched, {state}")
        if result["dry_run"]:
            for found in job["matched"]:
                print(f"  {found}")
    print(
        f"{result['messages']} message(s) tested; "
        f"{result['started']} started, {result['skipped']} skipped"
    )
    print_dry_run(result)


def print_failures(result: FailuresMailjobs) -> None:
    """``mailjobs failures`` as text: one line per row that failed, or a line saying none
    did."""
    for failure in result["data"]:
        print(
            f"{failure['app']} file {failure['file']}[{failure['row_index']}]: "
            f"{failure['failed']} failed, last code {failure['code']} at "
            f"{failure['start']}"
        )
    if not result["data"]:
        print(f"no handler failed since {result['since']}")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
