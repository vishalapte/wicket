"""The cron views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from wicket.lib.apply import print_dry_run

from ..results import CronJob, InstallCron, ListCron, RunCron, SetCron, SwitchCron

logger = logging.getLogger(__name__)


def _jobs(rows: Sequence[CronJob]) -> None:
    """One line per job: its name, then on and its schedule, or off or unavailable and why."""
    for row in rows:
        if row["state"] == "on":
            print(f"  {row['job']:<14} on   {row['schedule']}")
        else:
            print(f"  {row['job']:<14} {row['state']}  ({row['reason']})")


def print_list(result: ListCron) -> None:
    """``cron list`` as text: each job, then where racecar's job files were found."""
    _jobs(result["data"])
    racecar = result["racecar"] or "not found; snapshot and syncdata are unavailable"
    print(f"racecar's job files: {racecar}")


def print_install(result: InstallCron) -> None:
    """``cron install`` as text: each job, the block, and whether the crontab changed."""
    _jobs(result["data"])
    print("managed block:")
    for line in result["block"].split("\n"):
        print(f"  {line}")
    if result["dry_run"]:
        print_dry_run(result)
    elif result["changed"]:
        print("installed. verify with: crontab -l")
    else:
        print("crontab already holds this block; nothing written")


def print_run(result: RunCron) -> None:
    """``cron run`` as text: each step and its exit code."""
    for step in result["steps"]:
        print(f"exit {step['code']}: {step['command']}")


def print_set(result: SetCron) -> None:
    """``cron set`` as text: the job's file as it is (or would be), then the next step."""
    print(f"{result['file']}:")
    for line in result["text"].splitlines():
        print(f"  {line}")
    if result["dry_run"]:
        print_dry_run(result)
    elif result["changed"]:
        print("written. put it in the crontab with: wicket cron install --apply")
    else:
        print("the file already says this; nothing written")


def print_switch(result: SwitchCron) -> None:
    """``cron switch`` as text: ``set``'s file, then ``install``'s block, each as alone."""
    print_set(result["set"])
    print_install(result["install"])


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
