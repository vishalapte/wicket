"""What the logs already record, read back: each cron step, each request's end, each HALT.

`wicket.cron.lib.run` logs every fetch and staged ingest of a cron job as ``cron.run`` and
``cron.exit`` in ``wicket.log``, under the cron process's PID; the step's own process logs
its ``wicket.end`` (``outcome=refused reason=...``) in between. `wicket.auth` logs each
``halt.set cause=...`` and ``halt.clear``. Each job's run starts with a ``<UTC> <job>``
line in ``cron.log``. This module reads those lines and nothing else; it writes nothing.
Only the current files are read: lines another tool rotated away are not.

Complexity: O(n) in the lines of the two logs.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from wicket.log import caught, parse_line

#: The events this module reads, and ``mailjobs.exit``, which the api hands to
#: `wicket.mailjobs.lib.failures`: a line naming none of them is never parsed.
EVENTS = (
    "cron.run",
    "cron.exit",
    "wicket.end",
    "halt.set",
    "halt.clear",
    "mailjobs.exit",
)
_EVENT = re.compile(r" event=(" + "|".join(re.escape(e) for e in EVENTS) + r")(?: |$)")
_PID = re.compile(r" [^ \[]+\[(\d+)\]: ")
_START = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) (\w+)")
_EXIT = re.compile(r"exit (-?\d+): (.+)")
#: The jobs whose one command another job also runs as a step (the fetch jobs end with
#: ``wicket.summary refresh``).
SHARED = frozenset({"summary"})

#: The cron step each request function's end belongs to (`cron.lib.run`'s verbs).
STEP_OF_REQUEST = {"fetch_root": "fetch", "ingest_root": "ingest --staged"}


def read_lines(path: Path) -> list[str] | None:
    """The lines of ``wicket.log`` at ``path`` that name an event in `EVENTS`, in file
    order; None when the log is absent. Raises ``OSError`` when it cannot be read."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    return [line for line in text.splitlines() if _EVENT.search(line)]


@dataclass
class CronStep:
    """One logged step of a cron job: its account (None for the ``halt clear`` step), its
    verb and args, the cron process's PID, when it started and ended, its exit code, and
    the reason its own process recorded when it refused or crashed."""

    account: str | None
    verb: str
    args: str
    pid: int
    start: datetime
    end: datetime | None = None
    code: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class RequestEnd:
    """One ``wicket.end``: the request function, its account, when, outcome and reason."""

    request: str
    account: str | None
    at: datetime
    outcome: str
    reason: str | None


@dataclass(frozen=True)
class HaltMark:
    """One ``halt.set`` (with its cause) or ``halt.clear`` (cause None) of an account."""

    account: str
    at: datetime
    cause: str | None
    cleared: bool


@dataclass
class Evidence:
    """Everything `read` found, each list in file order."""

    steps: list[CronStep]
    ends: list[RequestEnd]
    halts: list[HaltMark]


def _parsed(lines: Iterable[str]) -> Iterable[tuple[int, datetime, dict[str, str]]]:
    for line in lines:
        try:
            when, fields = parse_line(line)
        except ValueError as exc:
            caught(exc, read="wicket.log")
            continue
        pid = _PID.search(line)
        yield (int(pid.group(1)) if pid else 0), when, fields


def read(lines: Iterable[str]) -> Evidence:
    """The steps, request ends and HALT marks in ``lines`` (`read_lines`). A ``cron.run``
    is closed by the next ``cron.exit`` of the same PID, account and verb; one never
    closed keeps ``end`` None. A failed fetch or staged ingest takes its reason from the
    last refused or crashed ``wicket.end`` of its request and account inside it."""
    steps: list[CronStep] = []
    open_steps: dict[tuple[int, str | None, str], CronStep] = {}
    ends: list[RequestEnd] = []
    halts: list[HaltMark] = []
    for pid, when, fields in _parsed(lines):
        event, account = fields.get("event"), fields.get("account")
        if event == "cron.run":
            step = CronStep(
                account, fields.get("verb", ""), fields.get("args", ""), pid, when
            )
            steps.append(step)
            open_steps[(pid, account, step.verb)] = step
        elif event == "cron.exit":
            found = open_steps.pop((pid, account, fields.get("verb", "")), None)
            if found is not None and fields.get("code", "").lstrip("-").isdigit():
                found.end, found.code = when, int(fields["code"])
        elif event == "wicket.end" and fields.get("request"):
            ends.append(
                RequestEnd(
                    fields["request"],
                    account,
                    when,
                    fields.get("outcome", ""),
                    fields.get("reason"),
                )
            )
        elif event in ("halt.set", "halt.clear") and account:
            halts.append(
                HaltMark(account, when, fields.get("cause"), event == "halt.clear")
            )
    _give_reasons(steps, ends)
    return Evidence(steps, ends, halts)


def _give_reasons(steps: Sequence[CronStep], ends: Sequence[RequestEnd]) -> None:
    """Each failed fetch or staged ingest gets the reason of the last refused or crashed
    ``wicket.end`` of its request and account inside its own start and end."""
    verbs = {verb: request for request, verb in STEP_OF_REQUEST.items()}
    by_key: dict[tuple[str, str | None], list[RequestEnd]] = {}
    for end in ends:
        if end.request in STEP_OF_REQUEST and end.outcome != "ok":
            by_key.setdefault((end.request, end.account), []).append(end)
    for step in steps:
        request = verbs.get(step.verb)
        if request is None or step.end is None or step.code in (None, 0):
            continue
        found = by_key.get((request, step.account), [])
        times = [e.at for e in found]
        i = bisect.bisect_right(times, step.end)
        if i and found[i - 1].at >= step.start:
            step.reason = found[i - 1].reason or found[i - 1].outcome


@dataclass(frozen=True)
class JobRun:
    """One run of a cron job by its ``cron.log`` start line: when it started, and the exit
    code of its own ``exit N: <command>`` line, None when none is found."""

    start: datetime
    code: int | None


def _exit_line(line: str) -> tuple[int, str] | None:
    match = _EXIT.fullmatch(line)
    return (int(match.group(1)), match.group(2)) if match else None


def job_runs(
    path: Path,
    names: Sequence[str],
    commands: Mapping[str, re.Pattern[str]],
    last: int = 5,
) -> dict[str, list[JobRun]] | None:
    """Each job's ``last`` runs in ``cron.log`` at ``path``, oldest first; None when it is
    absent.

    A run is a ``<UTC> <job>`` line. The cron CLI appends ``exit N: <command>`` for each
    step when the job ends, so a job named in ``commands`` takes the code of the first
    such line after its start, before its next start, whose command the pattern finds. A
    command more than one job runs (the summary refresh, which the fetch jobs end with)
    is taken only from a line that does not follow another ``exit`` line: the fetch jobs
    print theirs in one block. Raises ``OSError`` when the file cannot be read.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None
    lines = text.splitlines()
    starts: list[tuple[int, str, datetime]] = []
    for i, line in enumerate(lines):
        match = _START.fullmatch(line)
        if match and match.group(2) in names:
            when = datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%SZ")
            starts.append((i, match.group(2), when.replace(tzinfo=timezone.utc)))
    by_job: dict[str, list[tuple[int, datetime]]] = {}
    for i, job, when in starts:
        by_job.setdefault(job, []).append((i, when))
    found: dict[str, list[JobRun]] = {}
    for job, runs in by_job.items():
        kept = runs[-last:]
        stops = [i for i, _ in kept[1:]] + [len(lines)]
        found[job] = [
            JobRun(when, _code(lines, i, stop, job, commands.get(job)))
            for (i, when), stop in zip(kept, stops)
        ]
    return found


def _code(
    lines: Sequence[str], i: int, stop: int, job: str, pattern: re.Pattern[str] | None
) -> int | None:
    """The code of the run that starts at line ``i``: its own exit line before ``stop``."""
    code = None
    if pattern is None:
        return None
    for k in range(i + 1, stop):
        parsed = _exit_line(lines[k])
        if parsed is None or not pattern.search(parsed[1]):
            continue
        if job in SHARED and _exit_line(lines[k - 1]) is not None:
            continue
        code = parsed[0]
        break
    return code
