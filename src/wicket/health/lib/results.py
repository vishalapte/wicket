"""The shapes the health api returns: one TypedDict per verb, and its rows.

The one home of every health result shape. The api returns them, the renderers read them,
and ``output()`` publishes them as JSON Schema; nothing restates them. A result holds JSON
types only: a time is an ISO string.
"""

from __future__ import annotations

from typing import Literal, TypedDict

#: An account's state, first match wins in this order (`assess.account_state`):
#: ``bucket`` (no imap.json: nothing is fetched), ``paused`` (a HALT set by hand, or one
#: whose cause is not recorded), ``stopped`` (a HALT wicket set: a failure), ``running``,
#: ``interrupted``, ``skipped`` (the step refused as halted or busy), ``fetch_failed``,
#: ``filing_failed`` (the fetch ran, the staged ingest after it failed), ``late``,
#: ``checked``; ``not_scheduled`` and ``unknown`` where no fetch step is recorded.
AccountState = Literal[
    "bucket",
    "paused",
    "stopped",
    "running",
    "interrupted",
    "skipped",
    "fetch_failed",
    "filing_failed",
    "late",
    "checked",
    "not_scheduled",
    "unknown",
]

#: What needs the owner: each a failure the evidence records.
ProblemKind = Literal[
    "stopped",
    "interrupted",
    "fetch_failed",
    "filing_failed",
    "late",
    "job_failed",
    "job_cannot_run",
    "refresh_failed",
    "handler_failed",
    "log_unreadable",
    "cron_log_unreadable",
    "job_never_ran",
]

#: What the verdict needs and cannot read: none is a failure, each blocks "healthy".
GapKind = Literal[
    "no_log",
    "no_record",
    "running",
    "skipped",
    "not_scheduled",
    "pause_cause",
    "custom_schedule",
    "no_cron_log",
    "job_not_set_up",
]

#: ``attention`` (a problem), ``healthy`` (positive evidence for every mailbox due), or
#: ``no_failures`` (no problem, but a gap).
Verdict = Literal["attention", "healthy", "no_failures"]

#: A job's last result: ``ok``, ``failed``, ``running``, ``interrupted``, ``never`` (no
#: start in cron.log), or ``not_recorded`` (started, and nothing records how it ended).
JobOutcome = Literal["ok", "failed", "running", "interrupted", "never", "not_recorded"]

Step = Literal["fetch", "ingest"]


class HealthAccount(TypedDict):
    """One account: its kind and state; the step and recorded reason behind the state;
    when its latest scheduled check started and its latest successful one; the time a
    check was due by; its HALT (when, by whom, and the time after which a scheduled fetch
    resumes it); and its counts as summary.txt holds them, with when they were counted.
    """

    object: Literal["health_account"]
    account: str
    kind: Literal["mailbox", "bucket"]
    state: AccountState
    step: Step | None
    reason: str | None
    last_check: str | None
    last_success: str | None
    due: str | None
    paused_at: str | None
    paused_by: Literal["owner", "wicket"] | None
    resumes_after: str | None
    last_downloaded: str | None
    counted_at: str | None
    cataloged: int | None
    downloaded: int | None
    not_downloaded: int | None
    excluded: int | None
    deleted_on_server: int | None


class HealthRun(TypedDict):
    """One run of a cron job: when it started (cron.log), how it ended, when and after how
    many seconds where the log holds an end time, and, for a failure, the step and
    account that failed (a fetch job's) and the recorded reason: a refusal code, or
    ``exit N``."""

    object: Literal["health_run"]
    start: str
    outcome: JobOutcome
    ended: str | None
    seconds: int | None
    step: str | None
    account: str | None
    reason: str | None


class HealthJob(TypedDict):
    """One cron job: on, off or unavailable and its cause code; its schedule; its last
    run's start, outcome, end and reason; and its last five runs, newest first."""

    object: Literal["health_job"]
    job: str
    state: str
    cause: str | None
    schedule: str | None
    last_start: str | None
    outcome: JobOutcome
    ended: str | None
    reason: str | None
    runs: list[HealthRun]


class HealthProblem(TypedDict):
    """One thing that needs the owner: its kind, what it is about (an account, a job or a
    mailjobs package and row), when, and the recorded reason."""

    object: Literal["health_problem"]
    kind: ProblemKind
    account: str | None
    job: str | None
    app: str | None
    row_index: int | None
    at: str | None
    reason: str | None


class HealthGap(TypedDict):
    """One thing the verdict cannot read: its kind, and the account or job it is about."""

    object: Literal["health_gap"]
    kind: GapKind
    account: str | None
    job: str | None


class CheckHealth(TypedDict):
    """What ``health check`` returns: the verdict, when it was assessed, the grace a
    scheduled check gets, the minutes after which a scheduled fetch resumes a HALT, the
    day the handler-failure window starts (UTC), each account and job, every problem and
    every gap."""

    object: Literal["health"]
    verdict: Verdict
    checked_at: str
    grace_minutes: int
    resume_after_minutes: int
    failures_since: str
    accounts: list[HealthAccount]
    jobs: list[HealthJob]
    problems: list[HealthProblem]
    gaps: list[HealthGap]
