"""The assessment: each account's state, each job's last result, the problems, the gaps, and
the verdict, from the evidence the api gathered. It reads no file and decides no default.

The verdict is positive only on positive evidence: ``healthy`` needs a recorded, successful,
on-time check for every mailbox that is not paused, no problem and no gap. A paused account
is no failure. A step that refused because its account was halted or busy is skipped, never
failed. A missing log or a mailbox with no record is a gap, never a pass.

Complexity: O(s * a) in the steps and accounts.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from .evidence import CronStep, Evidence, HaltMark, JobRun
from .results import (
    AccountState,
    CheckHealth,
    GapKind,
    HealthAccount,
    HealthGap,
    HealthJob,
    HealthProblem,
    HealthRun,
    JobOutcome,
    ProblemKind,
    Step,
)

#: The reasons a step refused without failing: its account was halted, or another process
#: held its lock.
SKIPPED = frozenset({"halted", "busy"})
#: The causes of a job switched on that cannot run (`cron.lib.jobs.plan`): no time, or
#: racecar's files not installed: problems.
CANNOT_RUN = frozenset({"no_schedule", "no_racecar"})
#: The causes of a job not set up: no file, or no switch line: gaps. A job its owner
#: switched off (``switched_off``) is neither.
NOT_SET_UP = frozenset({"no_file", "no_switch"})
#: The refreshes every fetch job ends with, by their request function: a failure of
#: either is a problem whoever ran it.
REFRESHES = ("refresh_index", "refresh_summary")
FETCH, INGEST = "fetch", "ingest --staged"
_COUNTS = ("cataloged", "downloaded", "not_downloaded", "excluded", "deleted_on_server")


@dataclass(frozen=True)
class Account:
    """One account: its name, whether it is a mailbox (it has an imap.json), its
    summary.txt values (None: no file), and when its HALT was set (None: none)."""

    name: str
    mailbox: bool
    summary: Mapping[str, Any] | None
    halted: datetime | None


@dataclass(frozen=True)
class Job:  # pylint: disable=too-many-instance-attributes
    """One cron job as the job files say, and how its runs are read: ``fetch`` (its steps
    in wicket.log, whose fetch carries ``args``) or ``line`` (its exit line in cron.log).
    ``owed_since`` is when it was switched on, once a run has been owed since (its first
    time after that, and one interval more, have passed); None otherwise."""

    name: str
    state: str
    cause: str | None
    schedule: str | None
    kind: Literal["fetch", "line"]
    args: str = ""
    owed_since: datetime | None = None


@dataclass(frozen=True)
class Inputs:  # pylint: disable=too-many-instance-attributes
    """What the api gathered. ``evidence`` is None when wicket.log is absent; ``due`` is
    the newest time an on fetch job fired that is older than the grace, None when none
    can say; ``custom`` names each on fetch job whose time is not a plain one; ``runs`` is
    each job's last runs in cron.log, None when cron.log is absent or cannot be read
    (``cron_log_unreadable``)."""

    now: datetime
    accounts: Sequence[Account]
    jobs: Sequence[Job]
    evidence: Evidence | None
    log_unreadable: bool
    cron_log_unreadable: bool
    runs: Mapping[str, Sequence[JobRun]] | None
    due: datetime | None
    fetch_on: bool
    custom: Sequence[str]
    owner_cause: str
    resume_after_min: int
    grace_min: int
    failures: Sequence[Mapping[str, Any]]
    failures_since: str
    alive: Callable[[int], bool]


@dataclass
class _Found:
    problems: list[HealthProblem] = field(default_factory=list)
    gaps: list[HealthGap] = field(default_factory=list)

    def problem(  # pylint: disable=too-many-arguments
        self,
        kind: ProblemKind,
        *,
        account: str | None = None,
        job: str | None = None,
        app: str | None = None,
        row_index: int | None = None,
        at: datetime | str | None = None,
        reason: str | None = None,
    ) -> None:
        """Add one problem of ``kind``, naming what it is about."""
        self.problems.append(
            {
                "object": "health_problem",
                "kind": kind,
                "account": account,
                "job": job,
                "app": app,
                "row_index": row_index,
                "at": _iso(at) if isinstance(at, datetime) else at,
                "reason": reason,
            }
        )

    def gap(
        self, kind: GapKind, *, account: str | None = None, job: str | None = None
    ) -> None:
        self.gaps.append(
            {"object": "health_gap", "kind": kind, "account": account, "job": job}
        )


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds") if moment else None


def _why(step: CronStep) -> str:
    return step.reason or f"exit {step.code}"


def _pause(
    account: Account, marks: Sequence[HaltMark], owner_cause: str
) -> Literal["owner", "wicket"] | None:
    """Who set the HALT in force: the cause of its ``halt.set`` after the last ``halt.clear``
    of the account; None when no such line is found."""
    cause: str | None = None
    for mark in marks:
        if mark.account != account.name:
            continue
        cause = None if mark.cleared else mark.cause
    if cause is None:
        return None
    return "owner" if cause == owner_cause else "wicket"


def _halt_cause(account: str, marks: Sequence[HaltMark]) -> str | None:
    found = [m for m in marks if m.account == account and not m.cleared]
    return found[-1].cause if found else None


def _halted_inside(step: CronStep, marks: Sequence[HaltMark], owner: str) -> str | None:
    """The cause of a HALT wicket set for the step's account while the step ran: the step
    stopped on a failure of its own, not on a pause set before it."""
    end = step.end or step.start
    for mark in marks:
        if (
            mark.account == step.account
            and not mark.cleared
            and mark.cause
            and mark.cause != owner
            and step.start <= mark.at <= end
        ):
            return mark.cause
    return None


def _unended(step: CronStep, later: bool, alive: Callable[[int], bool]) -> AccountState:
    return "running" if not later and alive(step.pid) else "interrupted"


# pylint: disable-next=too-many-return-statements,too-many-branches
def _state(
    account: Account, inputs: Inputs, found: _Found
) -> tuple[AccountState, Step | None, str | None]:
    """The account's state, the step behind it and its recorded reason, adding each
    problem and gap it shows (`results.AccountState` gives the order)."""
    name = account.name
    if not account.mailbox:
        return "bucket", None, None
    marks = inputs.evidence.halts if inputs.evidence else []
    if account.halted is not None:
        who = _pause(account, marks, inputs.owner_cause)
        if who == "wicket":
            cause = _halt_cause(name, marks)
            found.problem("stopped", account=name, at=account.halted, reason=cause)
            return "stopped", None, cause
        if who is None:
            found.gap("pause_cause", account=name)
        return "paused", None, None
    steps = inputs.evidence.steps if inputs.evidence else []
    fetches = [s for s in steps if s.account == name and s.verb == FETCH]
    if not fetches:
        if not inputs.fetch_on:
            found.gap("not_scheduled", account=name)
            return "not_scheduled", None, None
        if inputs.evidence is not None:
            found.gap("no_record", account=name)
        return "unknown", None, None
    latest = fetches[-1]
    if latest.end is None:
        state = _unended(latest, False, inputs.alive)
        if state == "running":
            found.gap("running", account=name)
        else:
            found.problem("interrupted", account=name, at=latest.start)
        return state, "fetch", None
    if latest.code != 0:
        inside = _halted_inside(latest, marks, inputs.owner_cause)
        if inside is not None:
            latest.reason = inside
        if latest.reason in SKIPPED:
            found.gap("skipped", account=name)
            return "skipped", "fetch", latest.reason
        found.problem(
            "fetch_failed", account=name, at=latest.start, reason=_why(latest)
        )
        return "fetch_failed", "fetch", _why(latest)
    ingest = next(
        (
            s
            for s in steps
            if s.account == name
            and s.verb == INGEST
            and s.pid == latest.pid
            and s.start >= latest.start
        ),
        None,
    )
    if ingest is None or ingest.end is None:
        state = _unended(latest, False, inputs.alive)
        if state == "running":
            found.gap("running", account=name)
        else:
            found.problem("interrupted", account=name, at=latest.start)
        return state, "ingest", None
    if ingest.code != 0:
        if ingest.reason in SKIPPED:
            found.gap("skipped", account=name)
            return "skipped", "ingest", ingest.reason
        found.problem(
            "filing_failed", account=name, at=ingest.start, reason=_why(ingest)
        )
        return "filing_failed", "ingest", _why(ingest)
    if inputs.due is not None and latest.start < inputs.due:
        found.problem("late", account=name, at=latest.start)
        return "late", "fetch", None
    return "checked", None, None


def _account(account: Account, inputs: Inputs, found: _Found) -> HealthAccount:
    state, step, reason = _state(account, inputs, found)
    steps = inputs.evidence.steps if inputs.evidence else []
    fetches = [s for s in steps if s.account == account.name and s.verb == FETCH]
    success = [s for s in fetches if s.code == 0]
    summary = account.summary or {}
    resumes = None
    if account.halted is not None and inputs.fetch_on:
        resumes = account.halted + timedelta(minutes=inputs.resume_after_min)
    marks = inputs.evidence.halts if inputs.evidence else []
    paused_by = (
        _pause(account, marks, inputs.owner_cause)
        if account.halted is not None
        else None
    )
    return {
        "object": "health_account",
        "account": account.name,
        "kind": "mailbox" if account.mailbox else "bucket",
        "state": state,
        "step": step,
        "reason": reason,
        "last_check": _iso(fetches[-1].start) if fetches else None,
        "last_success": _iso(success[-1].start) if success else None,
        "due": _iso(inputs.due) if account.mailbox else None,
        "paused_at": _iso(account.halted),
        "paused_by": paused_by,
        "resumes_after": _iso(resumes),
        "last_downloaded": summary.get("last_downloaded"),
        "counted_at": summary.get("as_of"),
        **{key: summary.get(key) for key in _COUNTS},  # type: ignore[typeddict-item]
    }


@dataclass(frozen=True)
class _Outcome:
    """How one run ended: its outcome, when, the reason, and whether the step behind a
    failure or an unended run is an account's (its state then says it, per account)."""

    outcome: JobOutcome
    ended: datetime | None = None
    reason: str | None = None
    step: CronStep | None = None


def _fetch_outcome(
    job: Job, start: datetime, steps: Sequence[CronStep], alive: Callable[[int], bool]
) -> _Outcome:
    """A fetch job's run that started at ``start``: its steps are the cron process's whose
    first step is on or after it; ``not_recorded`` when none is, or its fetches are
    another job's (their args differ). A refusal because the account was halted or busy
    is a skip, never a failure."""
    first = next((s for s in steps if s.start >= start - timedelta(seconds=1)), None)
    if first is None:
        return _Outcome("not_recorded")
    run = [s for s in steps if s.pid == first.pid and s.start >= first.start]
    fetches = [s for s in run if s.verb == FETCH]
    if fetches and fetches[0].args != job.args:
        return _Outcome("not_recorded")
    unended = [s for s in run if s.end is None]
    if unended:
        outcome: JobOutcome = "running" if alive(first.pid) else "interrupted"
        return _Outcome(outcome, step=unended[0])
    ended = max(s.end for s in run if s.end is not None)
    failed = [s for s in run if s.code != 0 and s.reason not in SKIPPED]
    if failed:
        return _Outcome("failed", ended, _why(failed[0]), failed[0])
    return _Outcome("ok", ended)


def _run(job: Job, run: JobRun, inputs: Inputs) -> tuple[HealthRun, bool]:
    """One run's result, and whether its failure is an account's: a fetch job's from its
    steps in wicket.log, any other from the exit code of its own line in cron.log."""
    found = _Outcome("not_recorded")
    if job.kind == "fetch":
        if inputs.evidence is not None:
            found = _fetch_outcome(job, run.start, inputs.evidence.steps, inputs.alive)
    elif run.code is not None:
        found = _Outcome(
            "ok" if run.code == 0 else "failed",
            reason=None if run.code == 0 else f"exit {run.code}",
        )
    ended = found.ended
    seconds = int((ended - run.start).total_seconds()) if ended else None
    row: HealthRun = {
        "object": "health_run",
        "start": _iso(run.start) or "",
        "outcome": found.outcome,
        "ended": _iso(ended),
        "seconds": seconds,
        "step": found.step.verb if found.step else None,
        "account": found.step.account if found.step else None,
        "reason": found.reason,
    }
    return row, bool(found.step and found.step.account)


def _job(job: Job, inputs: Inputs, found: _Found) -> HealthJob:
    """A job's row, adding its problems: its last run failed or never ended (unless an
    account's state already says so), it never ran though a run is owed, it cannot run,
    or it is not set up (a gap)."""
    pairs = [_run(job, r, inputs) for r in (inputs.runs or {}).get(job.name, [])]
    pairs.reverse()
    runs = [row for row, _ in pairs]
    last = runs[0] if runs else None
    if (
        last is not None
        and last["outcome"] in ("failed", "interrupted")
        and not pairs[0][1]
    ):
        found.problem(
            "job_failed",
            job=job.name,
            at=last["ended"] or last["start"],
            reason=last["reason"],
        )
    if last is None and inputs.runs is not None and job.owed_since is not None:
        found.problem("job_never_ran", job=job.name, at=job.owed_since)
    if job.cause in CANNOT_RUN:
        found.problem("job_cannot_run", job=job.name, reason=job.cause)
    elif job.cause in NOT_SET_UP:
        found.gap("job_not_set_up", job=job.name)
    if job.name in inputs.custom:
        found.gap("custom_schedule", job=job.name)
    return {
        "object": "health_job",
        "job": job.name,
        "state": job.state,
        "cause": job.cause,
        "schedule": job.schedule,
        "last_start": last["start"] if last else None,
        "outcome": last["outcome"] if last else "never",
        "ended": last["ended"] if last else None,
        "reason": last["reason"] if last else None,
        "runs": runs,
    }


def _refreshes(evidence: Evidence | None, found: _Found) -> None:
    """A problem for each refresh (`REFRESHES`) whose latest end was not ok."""
    for request in REFRESHES:
        ends = [e for e in (evidence.ends if evidence else []) if e.request == request]
        if ends and ends[-1].outcome != "ok":
            found.problem(
                "refresh_failed",
                job=request,
                at=ends[-1].at,
                reason=ends[-1].reason or ends[-1].outcome,
            )


def assess(inputs: Inputs) -> CheckHealth:
    """The whole assessment of ``inputs``."""
    found = _Found()
    if inputs.log_unreadable:
        found.problem("log_unreadable")
    elif inputs.evidence is None:
        found.gap("no_log")
    if inputs.cron_log_unreadable:
        found.problem("cron_log_unreadable")
    elif inputs.runs is None:
        found.gap("no_cron_log")
    if not inputs.fetch_on and any(a.mailbox for a in inputs.accounts):
        found.gap("not_scheduled")
    accounts = [_account(a, inputs, found) for a in inputs.accounts]
    jobs = [_job(j, inputs, found) for j in inputs.jobs]
    _refreshes(inputs.evidence, found)
    for failure in inputs.failures:
        found.problem(
            "handler_failed",
            app=str(failure["app"]),
            row_index=int(failure["row_index"]),
            at=str(failure["start"]),
            reason=f"exit {failure['code']}",
        )
    checked = any(a["state"] == "checked" for a in accounts)
    if found.problems:
        verdict: Literal["attention", "healthy", "no_failures"] = "attention"
    elif found.gaps or not checked:
        verdict = "no_failures"
    else:
        verdict = "healthy"
    return {
        "object": "health",
        "verdict": verdict,
        "checked_at": inputs.now.isoformat(timespec="seconds"),
        "grace_minutes": inputs.grace_min,
        "resume_after_minutes": inputs.resume_after_min,
        "failures_since": inputs.failures_since,
        "accounts": accounts,
        "jobs": jobs,
        "problems": found.problems,
        "gaps": found.gaps,
    }
