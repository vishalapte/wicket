"""The health api: the one place a request becomes a decision.

Every surface (this noun's cli, the admin page) calls ``check_health`` and nothing below it,
so each gets the same verdict from the same evidence. It reads what wicket already writes
and writes nothing: ``wicket.log`` once (the lines `lib.evidence` and
`wicket.mailjobs.lib.failures` read), ``cron.log``'s start lines, each account's
``summary.txt``, the HALTs and the cron job files. No verb opens an IMAP connection.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from wicket.auth import list_halts
from wicket.cron.lib import crontab, jobs, schedule
from wicket.cron.lib.results import CronJob
from wicket.cron.lib.run import FETCH_LAST, RESUME_AFTER_MIN
from wicket.env import (
    ACCOUNTS_DIRNAME,
    account_dirs,
    account_folders,
    require_mail_root,
    resolve_cron_log_path,
    resolve_cronjobs_dir,
    resolve_log_path,
    resolve_summary_path,
    resolve_wicket_log_path,
)
from wicket.errors import refusals, refusing
from wicket.halt.lib import SET_BY_HAND
from wicket.log import caught
from wicket.mailjobs.lib.failures import failures
from wicket.provider import last_start
from wicket.root.lib import report as report_lib

from .lib import assess, evidence
from .lib.results import CheckHealth

#: How long after a fetch job's scheduled time its check may start before it is late.
GRACE_MIN = 30
#: The window of handler failures the verdict counts: since 00:00 UTC yesterday.
FAILURES_LAST = "1d"
#: The cron jobs that fetch, and the args their fetch steps log (`cron.lib.run`).
FETCH_ARGS = {"fetch_last2d": f"--last {FETCH_LAST}", "fetch_full": ""}
#: How each other job's own step reads in its ``exit N: <command>`` line in cron.log
#: (`cron.lib.run`): the module it runs, or racecar's script.
COMMANDS = {
    "summary": re.compile(r" -m wicket\.summary refresh$"),
    "mailjobs": re.compile(r" -m wicket\.mailjobs run "),
    "snapshot": re.compile(r"/snapshot\.py --config "),
    "syncdata": re.compile(r"/syncdata\.py --config "),
}


def _alive(pid: int) -> bool:
    """Whether a process ``pid`` exists (a signal 0 probe, which sends nothing)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _summary(account: str) -> dict[str, object] | None:
    """An account's summary.txt values (`report_lib.read_summary`) and its not downloaded
    count (`report_lib.not_downloaded`); None when it has none."""
    found = report_lib.read_summary(resolve_summary_path(account))
    if found is None:
        return None
    return {**found, "not_downloaded": report_lib.not_downloaded(found)}


def _accounts() -> list[assess.Account]:
    """Every account, as `account list` counts them: a config folder or a data folder;
    a mailbox when it has an imap.json (`env.account_dirs`). The mailboxes come first,
    then the buckets, each by name."""
    root = require_mail_root() / ACCOUNTS_DIRNAME
    mailboxes = {p.name for p in account_dirs()}
    names = {p.name for p in account_folders()} | {
        p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(".")
    }
    halts = {info.account: info.halted for info in list_halts()}
    return [
        assess.Account(
            name,
            name in mailboxes,
            _summary(name),
            halts.get(name),
        )
        for name in sorted(names, key=lambda name: (name not in mailboxes, name))
    ]


def _owed_since(name: str, plan_row: CronJob, now: datetime) -> datetime | None:
    """When a job that is on was switched on (its file's modified time: `cron set` and
    `wicket init` write it, and no log records a switch), if its first scheduled time
    after that, and one interval more, have passed by ``now`` less the grace: a run was
    owed by then. None when not yet, for a custom time, or with no file."""
    if plan_row["state"] != "on":
        return None
    latest = schedule.last_fire(
        plan_row["schedule"], now - timedelta(minutes=GRACE_MIN)
    )
    if latest is None:
        return None
    try:
        switched = datetime.fromtimestamp(
            (resolve_cronjobs_dir() / name).stat().st_mtime, now.tzinfo
        )
    except OSError as exc:
        caught(exc, read="job file")
        return None
    before = schedule.last_fire(plan_row["schedule"], latest - timedelta(seconds=1))
    return switched if before is not None and before > switched else None


def _jobs(now: datetime) -> tuple[list[assess.Job], datetime | None, list[str], bool]:
    """Each cron job, the time a scheduled check was due by, the on fetch jobs whose time
    is not a plain one, and whether any fetch job is on."""
    planned = jobs.plan(resolve_cronjobs_dir(), jobs.racecar_dir(), crontab.command)
    found: list[assess.Job] = []
    due: datetime | None = None
    custom: list[str] = []
    fetch_on = False
    for p in planned:
        row = p.row
        name = row["job"]
        found.append(
            assess.Job(
                name,
                row["state"],
                row["cause"],
                row["schedule"],
                "fetch" if name in FETCH_ARGS else "line",
                FETCH_ARGS.get(name, ""),
                _owed_since(name, row, now),
            )
        )
        if name in FETCH_ARGS and row["state"] == "on":
            fetch_on = True
            fired = schedule.last_fire(
                row["schedule"], now - timedelta(minutes=GRACE_MIN)
            )
            if fired is None:
                custom.append(name)
            elif due is None or fired > due:
                due = fired
    return found, due, custom, fetch_on


def _halt_lines(accounts: list[assess.Account]) -> list[str]:
    """The lines of each halted account's own log that name an event `evidence` reads:
    ``halt.set`` is written there first (durably), and to wicket.log only best effort.
    """
    lines: list[str] = []
    for account in accounts:
        if account.halted is None:
            continue
        try:
            lines += evidence.read_lines(resolve_log_path(account.name)) or []
        except OSError as exc:
            caught(exc, read="account log")
    return lines


@refusals
def check_health() -> CheckHealth:
    """Whether wicket ran and what needs you: each account's state (its latest scheduled
    check, its last successful one, its HALT, its counts), each cron job's last result,
    every problem and every gap, and one verdict. Read-only; refuses when the mail root is
    absent (a locked vault)."""
    now = datetime.now(timezone.utc).astimezone()
    unreadable = False
    lines: list[str] | None
    try:
        lines = evidence.read_lines(resolve_wicket_log_path())
    except OSError as exc:
        caught(exc, read="wicket.log")
        lines, unreadable = None, True
    runs: dict[str, list[evidence.JobRun]] | None
    cron_unreadable = False
    try:
        runs = evidence.job_runs(resolve_cron_log_path(), jobs.NAMES, COMMANDS)
    except OSError as exc:
        caught(exc, read="cron.log")
        runs, cron_unreadable = None, True
    first = last_start(FAILURES_LAST, now.astimezone(timezone.utc).date()).isoformat()
    with refusing(ValueError):
        accounts = _accounts()
        planned, due, custom, fetch_on = _jobs(now)
        failed = failures(lines or [], first)
    found = None
    if lines is not None:
        found = evidence.read(lines)
        found.halts = sorted(
            found.halts + evidence.read(_halt_lines(accounts)).halts,
            key=lambda mark: mark.at,
        )
    return assess.assess(
        assess.Inputs(
            now=now,
            accounts=accounts,
            jobs=planned,
            evidence=found,
            log_unreadable=unreadable,
            cron_log_unreadable=cron_unreadable,
            runs=runs,
            due=due,
            fetch_on=fetch_on,
            custom=custom,
            owner_cause=SET_BY_HAND,
            resume_after_min=RESUME_AFTER_MIN,
            grace_min=GRACE_MIN,
            failures=[dict(f) for f in failed],
            failures_since=first,
            alive=_alive,
        )
    )


# CLI spelling -> the function it binds; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "check": check_health,
}
