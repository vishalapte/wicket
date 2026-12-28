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
from .lib.results import InstallCron, ListCron, RunCron, SetCron, SwitchCron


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
    owners = {j.name: j.owner for j in jobs.JOBS}
    if job not in owners:
        raise ApiError(f"no job is named {job!r}", "unknown_job")
    racecar = jobs.racecar_dir()
    if owners[job] == "racecar" and racecar is None:
        raise ApiError(
            f"{job} is racecar's job, and its files are in no racecar folder",
            "job_unavailable",
        )
    return run_lib.run(job, racecar)


@refusals
def set_cron(
    job: str,
    switch: str | None = None,
    schedule: str | None = None,
    apply: bool = False,
) -> SetCron:
    """Set one job's switch, schedule or both in ~/.config/wicket/cronjobs/<job>: only the
    line each key's value is read from changes, or the line is added; a job with no file
    starts from the file ``wicket init`` writes. Written only with ``apply``; the crontab is
    never touched (``install`` writes it)."""
    return _set(job, switch, schedule, apply)


@refusals
def switch_cron(job: str, switch: str, apply: bool = False) -> SwitchCron:
    """Turn one job on or off and write the crontab: ``set`` with the switch, then
    ``install``, each refusing as it does alone; a refused set installs nothing. Written
    only with ``apply``; a dry run's crontab block is planned from the file as ``set``
    would write it."""
    done = _set(job, switch, None, apply)
    pending = None if apply else {job: done["text"]}
    installed = crontab.install(
        resolve_cronjobs_dir(), jobs.racecar_dir(), apply, pending
    )
    return {
        "object": "cron_switch",
        "set": done,
        "install": installed,
        "dry_run": not apply,
    }


def _set(job: str, switch: str | None, schedule: str | None, apply: bool) -> SetCron:
    """`set_cron`'s work, for it and `switch_cron`."""
    if job not in jobs.NAMES:
        raise ApiError(f"no job is named {job!r}", "unknown_job")
    if switch is None and schedule is None:
        raise ApiError("cron set needs --switch, --schedule or both")
    if switch is not None and switch not in ("on", "off"):
        raise ApiError(f"the switch {switch!r} is neither on nor off", "bad_switch")
    if schedule is not None and not jobs.is_schedule(schedule):
        raise ApiError(
            f"the schedule {schedule!r} is not five crontab fields", "bad_schedule"
        )
    file = resolve_cronjobs_dir() / job
    if file.exists() and not file.is_file():
        raise ApiError(f"{file} is not a file")
    before = file.read_bytes().decode("utf-8") if file.is_file() else None
    changes = {
        key: value
        for key, value in (("switch", switch), ("schedule", schedule))
        if value is not None
    }
    text = jobs.set_keys(jobs.DEFAULTS[job] if before is None else before, changes)
    missing = jobs.missing_needs(job, text)
    if jobs.parse_settings(text).get("switch", [""])[-1] == "on" and missing:
        raise ApiError(
            f"{job} cannot be switched on: its file names no {', '.join(missing)}",
            "needs_setting",
            lines=", ".join(missing),
            file=file,
        )
    if apply:
        jobs.write_job(file, text)
    return {
        "object": "cron_set",
        "job": job,
        "file": str(file),
        "text": text,
        "changed": text != before,
        "dry_run": not apply,
    }


# CLI spelling -> the function it binds; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "list": list_cron,
    "install": install_cron,
    "run": run_cron,
    "set": set_cron,
    "switch": switch_cron,
}
