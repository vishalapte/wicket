"""The health views as words: the one home of every sentence the verdict is said in.

``print_check`` writes ``health check`` to the terminal; the admin page calls the same
sentence functions (`verdict`, `status`, `problem`, `gap`, `job_result`), so the CLI and the
page say one assessment in one set of words. Each reads the result types only; it reads no
file and decides nothing. A time in a sentence is an age; the exact time sits beside it.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timezone

from wicket.errors import CODES

from ..results import (
    CheckHealth,
    HealthAccount,
    HealthGap,
    HealthJob,
    HealthProblem,
    HealthRun,
)

logger = logging.getLogger(__name__)

Label = Callable[[str], str]

#: Why a job cannot run as its file stands, by `cron.lib.jobs.plan`'s cause.
CANNOT_RUN = {
    "no_file": "is not set up: it has no job file",
    "no_switch": "is not set up: its job file has no switch line",
    "no_schedule": "is switched on but has no time",
    "no_racecar": "is switched on, but racecar's job files are not installed",
}


def _plain(name: str) -> str:
    return name


def age(seconds: float) -> str:
    """An age in its largest whole unit: ``45 s``, ``12 min``, ``3 h``, ``2 d``."""
    whole = max(int(seconds), 0)
    for size, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if whole >= size:
            return f"{whole // size} {unit}"
    return f"{whole} s"


def _moment(iso: str | None) -> datetime:
    """An ISO time as an aware moment (one written without an offset is UTC); the
    earliest moment for none."""
    if not iso:
        return datetime.min.replace(tzinfo=timezone.utc)
    moment = datetime.fromisoformat(iso)
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def ago(iso: str | None, now: datetime) -> str:
    """``12 min ago``, or ``at an unknown time``."""
    if not iso:
        return "at an unknown time"
    return f"{age((now - _moment(iso)).total_seconds())} ago"


def exact(iso: str | None) -> str:
    """An ISO time as ``YYYY-MM-DD HH:MM UTC``, or an empty string."""
    if not iso:
        return ""
    moment = datetime.fromisoformat(iso)
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return f"{moment:%Y-%m-%d %H:%M} UTC"


def why(reason: str | None) -> str:
    """A recorded reason in words: a refusal code's own ``when`` (error-codes.jsonl), else
    the reason as recorded."""
    if not reason:
        return "no reason recorded"
    found = CODES.get(reason)
    return found.when if found else reason


def _things(n: int) -> str:
    return "1 thing needs you." if n == 1 else f"{n} things need you."


def verdict(result: CheckHealth) -> str:
    """The verdict in one sentence."""
    if result["verdict"] == "attention":
        return _things(len(result["problems"]))
    mailboxes = [a for a in result["accounts"] if a["kind"] == "mailbox"]
    paused = sum(1 for a in mailboxes if a["state"] == "paused")
    if result["verdict"] == "healthy":
        active = len(mailboxes) - paused
        noun = "mailbox" if active == 1 else "mailboxes"
        line = f"All {active} {noun} checked on schedule. Nothing needs you."
        return line + (f" {paused} paused by you." if paused else "")
    gaps = len(result["gaps"])
    unknown = "1 thing is not known." if gaps == 1 else f"{gaps} things are not known."
    return f"No failures recorded. {unknown}" if gaps else "No failures recorded."


# pylint: disable-next=too-many-return-statements
def status(row: HealthAccount, now: datetime) -> str:
    """An account's state in words."""
    state, when = row["state"], ago(row["last_check"], now)
    if state == "bucket":
        return "No fetch scheduled for this bucket."
    if state == "paused":
        who = {"owner": " by you"}.get(
            str(row["paused_by"]), "; who paused it is not recorded"
        )
        return f"Paused {ago(row['paused_at'], now)}{who}. {resume(row)}"
    if state == "stopped":
        return (
            f"Stopped by wicket {ago(row['paused_at'], now)}: {why(row['reason'])}. "
            f"{resume(row)}"
        )
    if state == "running":
        return f"Check running, started {when}."
    if state == "interrupted":
        return f"The check that started {when} never ended."
    if state == "skipped":
        return f"Check skipped {when}: {why(row['reason'])}."
    if state == "fetch_failed":
        return f"Check failed {when}: {why(row['reason'])}."
    if state == "filing_failed":
        return f"Checked {when}. Filing failed: {why(row['reason'])}."
    if state == "late":
        return f"Late. Last check {when}; one was due by {exact(row['due'])}."
    if state == "checked":
        new = _moment(row["last_downloaded"]) >= _moment(row["last_check"])
        return f"Checked {when}." + ("" if new else " No new mail.")
    if state == "not_scheduled":
        return "No fetch job is on."
    return "Last check unknown."


def resume(row: HealthAccount) -> str:
    """When a paused account fetches again, in words."""
    if row["resumes_after"]:
        return (
            "A scheduled fetch resumes it at its first run after "
            f"{exact(row['resumes_after'])}."
        )
    return "It stays paused until you resume it."


# pylint: disable-next=too-many-return-statements
def problem(p: HealthProblem, now: datetime, label: Label = _plain) -> str:
    """One thing that needs you, in one sentence."""
    kind, who, when = p["kind"], p["account"] or "", ago(p["at"], now)
    if kind == "stopped":
        return f"{who}: wicket stopped fetching {when}: {why(p['reason'])}."
    if kind == "interrupted":
        return f"{who}: the check that started {when} never ended."
    if kind == "fetch_failed":
        return f"{who}: check failed {when}: {why(p['reason'])}."
    if kind == "filing_failed":
        return f"{who}: checked, but filing failed {when}: {why(p['reason'])}."
    if kind == "late":
        return f"{who}: no check since {when}, later than its schedule allows."
    if kind == "job_failed":
        if not p["reason"]:
            return f"{label(p['job'] or '')}: its last run never ended."
        return f"{label(p['job'] or '')}: its last run failed: {why(p['reason'])}."
    if kind == "job_cannot_run":
        return (
            f"{label(p['job'] or '')} {CANNOT_RUN.get(str(p['reason']), 'cannot run')}."
        )
    if kind == "refresh_failed":
        what = {"refresh_index": "search index", "refresh_summary": "summary"}.get(
            p["job"] or "", p["job"] or ""
        )
        return f"The {what} refresh failed {when}: {why(p['reason'])}."
    if kind == "handler_failed":
        return (
            f"Mailjobs: a handler of {p['app']} (row {p['row_index']}) failed {when}: "
            f"{p['reason']}."
        )
    if kind == "job_never_ran":
        return (
            f"{label(p['job'] or '')}: switched on {when}, and cron.log records no run "
            "since, though one was due."
        )
    if kind == "cron_log_unreadable":
        return "cron.log cannot be read, so no job's runs can be assessed."
    return "wicket.log cannot be read, so no check can be assessed."


# pylint: disable-next=too-many-return-statements
def gap(g: HealthGap, label: Label = _plain) -> str:
    """One thing the verdict cannot read, in one sentence."""
    kind, who = g["kind"], g["account"] or ""
    if kind == "no_log":
        return "wicket.log does not exist, so no check is recorded."
    if kind == "no_record":
        return f"{who}: no scheduled check is recorded."
    if kind == "running":
        return f"{who}: a check is running now."
    if kind == "skipped":
        return f"{who}: the last check was skipped."
    if kind == "not_scheduled":
        if who:
            return f"{who}: no fetch job is on, so no check is scheduled."
        return "No fetch job is on, so no check is scheduled."
    if kind == "pause_cause":
        return f"{who}: who paused it is not recorded."
    if kind == "custom_schedule":
        return f"{label(g['job'] or '')} runs at a custom time, so lateness is not assessed."
    if kind == "job_not_set_up":
        return f"{label(g['job'] or '')} is not set up, so it never runs. wicket init sets it up."
    return "cron.log does not exist, so no job run is recorded."


def run_reason(run: HealthRun) -> str:
    """What a run's result needs said, in words: for a failed run, the step and account
    that failed, then the reason; for a run that never ended (its process gone, no later
    record), that step and "it never ended"; for a run still running, the step it is at,
    with no failure word; for any other, nothing."""
    where = " ".join(part for part in (run["step"], run["account"]) if part)
    if run["outcome"] == "running":
        return f"now at {where}" if where else ""
    if run["outcome"] == "interrupted":
        return f"{where}: it never ended" if where else "it never ended"
    if run["outcome"] != "failed" or not run["reason"]:
        return ""
    return f"{where}: {why(run['reason'])}" if where else why(run["reason"])


def job_result(job: HealthJob | HealthRun) -> str:
    """A job's or a run's result in a word or two."""
    return {
        "ok": "ok",
        "failed": "failed",
        "running": "running",
        "interrupted": "never ended",
        "never": "never run",
        "not_recorded": "not recorded",
    }[job["outcome"]]


def print_check(result: CheckHealth) -> None:
    """``health check`` as text: the verdict, what needs you, what is not known, then one
    line per account and per job."""
    now = datetime.fromisoformat(result["checked_at"])
    print(verdict(result))
    for p in result["problems"]:
        print(f"  needs you: {problem(p, now)}")
    for g in result["gaps"]:
        print(f"  not known: {gap(g)}")
    for row in result["accounts"]:
        print(f"{row['account']}: {status(row, now)}")
    for job in result["jobs"]:
        result_words = job_result(job)
        last = "never run" if job["outcome"] == "never" else f"last run {result_words}"
        print(f"{job['job']}: {job['state']}, {last}")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
