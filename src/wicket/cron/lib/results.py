"""The shapes the cron api returns: one TypedDict per verb.

The one home of every cron result shape. The api returns them, the renderers read them,
and ``output()`` publishes them as JSON Schema; nothing restates them. A result holds JSON
types only.
"""

from __future__ import annotations

from typing import Literal, TypedDict

CronOwner = Literal["wicket", "racecar"]
CronState = Literal["on", "off", "unavailable"]
#: Why a job is not on, as a code: its file is missing, names no switch, switches it off,
#: names no schedule, or (a racecar job) racecar's files are not installed.
CronCause = Literal["no_file", "no_switch", "switched_off", "no_schedule", "no_racecar"]


class CronJob(TypedDict):
    """One job as ``~/.config/wicket/cronjobs/<job>`` says: whose code it runs (``owner``,
    wicket or racecar), ``on``, ``off`` or ``unavailable`` (a racecar job whose files are in
    no racecar folder), its ``schedule`` when the file names one, and why it is not on:
    ``reason`` in words, ``cause`` as a code (None when it is on)."""

    object: Literal["cron_job"]
    job: str
    owner: CronOwner
    state: CronState
    schedule: str | None
    reason: str | None
    cause: CronCause | None


class ListCron(TypedDict):
    """What ``cron list`` returns: every job, in listing order, and the racecar folder its
    snapshot and syncdata jobs run from (None when no folder holds racecar's job files).
    """

    object: Literal["list"]
    data: list[CronJob]
    has_more: bool
    racecar: str | None


class InstallCron(TypedDict):
    """What ``cron install`` returns: every job, the block written between
    ``# BEGIN wicket jobs`` and ``# END wicket`` (every earlier wicket block replaced), and
    whether the crontab changed. With ``dry_run`` (no ``--apply``) nothing was written, and
    ``changed`` says whether it would change."""

    object: Literal["cron_install"]
    data: list[CronJob]
    block: str
    changed: bool
    dry_run: bool


class CronStep(TypedDict):
    """One command a job's run ran, as the shell would show it, and its exit code."""

    object: Literal["cron_step"]
    command: str
    code: int


class RunCron(TypedDict):
    """What ``cron run`` returns: the job, each step it ran, and its exit code (0 when
    every step exited 0, else 1, as the job's old script did)."""

    object: Literal["cron_run"]
    job: str
    steps: list[CronStep]
    code: int


class SetCron(TypedDict):
    """What ``cron set`` returns: the job, its file, the file's text after the change, and
    whether that text differs from the file's (an absent file always differs). With
    ``dry_run`` (no ``--apply``) nothing was written. The crontab is never touched:
    ``cron install`` writes it."""

    object: Literal["cron_set"]
    job: str
    file: str
    text: str
    changed: bool
    dry_run: bool


class SwitchCron(TypedDict):
    """What ``cron switch`` returns: the job's ``set`` (its file after the switch) and the
    ``install`` that followed it. With ``dry_run`` (no ``--apply``) nothing was written, and
    the install's block is the one the switched file would give."""

    object: Literal["cron_switch"]
    set: SetCron
    install: InstallCron
    dry_run: bool
