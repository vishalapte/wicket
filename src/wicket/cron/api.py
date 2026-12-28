"""The cron api: the one place a request becomes a decision.

Every surface (this noun's cli, the crontab line, ``wicket init``) calls these functions or
the worker beneath them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``. No verb opens
an IMAP connection; ``run`` starts the job's steps as child processes.
"""

from __future__ import annotations

from collections.abc import Callable

from wicket.env import resolve_cronjobs_dir
from wicket.errors import ApiError, refusals

from .lib import crontab, jobs
from .lib import run as run_lib
from .lib.results import InstallCron, ListCron, RunCron


@refusals
def list_cron() -> ListCron:
    """Each job, on, off or unavailable and why, read from ~/.config/wicket/cronjobs/;
    the crontab is never read or written."""
    racecar = jobs.racecar_dir()
    planned = jobs.plan(resolve_cronjobs_dir(), racecar, crontab.command)
    return {
        "object": "list",
        "data": [p.row for p in planned],
        "has_more": False,
        "racecar": str(racecar) if racecar else None,
    }


@refusals
def install_cron(apply: bool = False) -> InstallCron:
    """Write wicket's one block of the user crontab from ~/.config/wicket/cronjobs/,
    replacing every earlier wicket block; written only with ``apply``."""
    return crontab.install(resolve_cronjobs_dir(), jobs.racecar_dir(), apply)


@refusals
def run_cron(job: str) -> RunCron:
    """Run one job now, as cron does, appending its output to cron.log. An unknown job,
    and snapshot or syncdata with no racecar folder, are refused."""
    owners = dict(jobs.JOBS)
    if job not in owners:
        raise ApiError(f"no job is named {job!r}", "unknown_job")
    racecar = jobs.racecar_dir()
    if owners[job] == "racecar" and racecar is None:
        raise ApiError(
            f"{job} is racecar's job, and its files are in no racecar folder",
            "job_unavailable",
        )
    return run_lib.run(job, racecar)


# CLI spelling -> the function it binds; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "list": list_cron,
    "install": install_cron,
    "run": run_cron,
}
