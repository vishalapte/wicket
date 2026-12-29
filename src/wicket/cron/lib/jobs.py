"""The cron jobs, and the one rule that reads each job's own file.

Six jobs. wicket's own four (``fetch_last2d``, ``fetch_full``, ``mailjobs``, ``summary``) run
inside the package (`run`). racecar's two (``snapshot``, ``syncdata``) stay racecar's code:
`racecar_dir` finds its job files in the checkout's ``.racecar/scripts/``, else in
``<sys.prefix>/share/wicket/racecar/`` (`INSTALLED_RACECAR`), where an installed wicket holds
the files `RACECAR_FILES` names (pyproject's data-files install them). Where neither holds
them, both jobs are unavailable.

A job is on where ``~/.config/wicket/cronjobs/<job>`` holds ``switch = on`` and a
``schedule``; every other state is off, with its reason. The file is read by `read_settings`,
the same rule as racecar's ``lib/shared/_job_settings.py`` (``install_cron.sh`` and
``snapshot.py`` read it so): a comment is cut first, an empty value is skipped, and a reader
that wants one value takes the last.

Complexity: O(n) in the lines of the job files.
"""

from __future__ import annotations

import re
import stat
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from wicket.manifest import write_atomic

from .results import CronCause, CronJob, CronOwner, CronState


class Job(NamedTuple):
    """One job: its name (its file's and its command's), whose code it runs (``wicket`` or
    ``racecar``), and the name a person reads (the admin page's)."""

    name: str
    owner: CronOwner
    label: str


#: Every job, in listing order: the one list of the jobs.
JOBS: tuple[Job, ...] = (
    Job("fetch_last2d", "wicket", "Hourly fetch"),
    Job("fetch_full", "wicket", "Daily full fetch"),
    Job("mailjobs", "wicket", "Mail jobs"),
    Job("summary", "wicket", "Account summaries"),
    Job("snapshot", "racecar", "Backup snapshot"),
    Job("syncdata", "racecar", "Backup copy from another machine"),
)

#: Each job's name, in listing order.
NAMES: tuple[str, ...] = tuple(job.name for job in JOBS)

_EDIT = (
    "# Written by wicket where no file was; change it with wicket cron set, then run "
    "wicket cron install --apply.\n"
)

#: Each job's file as ``wicket init`` writes it where none exists, from the owner's own
#: schedule (2026-12-27). snapshot and syncdata start off: each needs a location or a host
#: that only the owner can name. The one home of the defaults; init never changes a file.
DEFAULTS: dict[str, str] = {
    "fetch_last2d": f"{_EDIT}switch = on\nschedule = 0 * * * *\n",
    "fetch_full": f"{_EDIT}switch = on\nschedule = 30 7 * * *\n",
    "mailjobs": f"{_EDIT}switch = on\nschedule = 30 * * * *\n",
    "summary": f"{_EDIT}switch = on\nschedule = 40 * * * *\n",
    "snapshot": (
        f"{_EDIT}# Off: add one location = <folder> line per folder to commit (a folder only\n"
        "# you can name, such as the mail root), then set switch = on.\n"
        "switch = off\nschedule = 50 * * * *\n"
    ),
    "syncdata": (
        f"{_EDIT}# Off: add a host = <ssh destination> line and the folders to copy (a host only\n"
        "# you can name), then set switch = on and a schedule.\n"
        "switch = off\n"
    ),
}

#: The keys racecar's two jobs read besides their switch and schedule, each a line the job's
#: file must hold before ``cron set`` switches it on: snapshot commits each ``location``,
#: syncdata copies each ``location`` from its ``host`` (racecar's snapshot.py, syncdata.py).
NEEDS: dict[str, tuple[str, ...]] = {
    "snapshot": ("location",),
    "syncdata": ("host", "location"),
}

#: The line each key ``NEEDS`` names, as the owner is told to add it (no angle brackets:
#: a refusal's text never carries one).
NEEDS_LINE: dict[str, str] = {
    "location": "a 'location = ' line naming a folder",
    "host": "a 'host = ' line naming an ssh destination",
}


def _key_of(line: str) -> str | None:
    """The key `parse_settings` reads from ``line``, or None when it reads none."""
    found = parse_settings(line)
    return next(iter(found)) if found else None


def set_keys(text: str, changes: Mapping[str, str]) -> str:
    """``text`` with each key of ``changes`` set: the last line `parse_settings` reads that
    key from (the value that wins) rewritten as ``key = value``, or the line appended where
    none reads it. Every other line is kept as written, its newline included."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    for key, value in changes.items():
        found = [i for i, line in enumerate(lines) if _key_of(line) == key]
        if found:
            lines[found[-1]] = f"{key} = {value}\n"
        else:
            lines.append(f"{key} = {value}\n")
    return "".join(lines)


#: A crontab schedule: five fields, minute hour day-of-month month day-of-week.
_SCHEDULE_FIELDS = 5


def is_schedule(value: str) -> bool:
    """Whether ``value`` is five space-separated crontab fields, none of them a comment."""
    fields = value.split()
    return len(fields) == _SCHEDULE_FIELDS and not any("#" in f for f in fields)


def write_job(file: Path, text: str) -> None:
    """Write ``text`` as ``file`` whole (`write_atomic`), keeping an existing file's mode,
    else ``0644``; its folder is made when absent (config, never an account)."""
    mode = stat.S_IMODE(file.stat().st_mode) if file.is_file() else 0o644
    file.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(file, text.encode("utf-8"), mode)


def missing_needs(job: str, text: str) -> list[str]:
    """The lines ``text`` lacks before ``job`` can run: each key `NEEDS` names that
    `parse_settings` reads no value for, as `NEEDS_LINE` writes it."""
    settings = parse_settings(text)
    return [NEEDS_LINE[key] for key in NEEDS.get(job, ()) if key not in settings]


#: racecar's job files an installed wicket holds, relative to the racecar folder: the two
#: job scripts, what they import, and their two cron wrappers. pyproject.toml's data-files
#: install exactly these; ``tests/test_racecar_jobs.py`` holds the two lists equal.
RACECAR_FILES: tuple[str, ...] = (
    "snapshot.py",
    "syncdata.py",
    "lib/__init__.py",
    "lib/shared/__init__.py",
    "lib/shared/_job_settings.py",
    "cron/snapshot.sh",
    "cron/syncdata.sh",
)

#: Where a release holds racecar's job files, under the running Python's prefix.
INSTALLED_RACECAR = Path("share") / "wicket" / "racecar"

#: The characters bash's `[[:space:]]` matches, which it trims from a line and its parts.
_SPACE = " \t\n\v\f\r"
#: A comment that starts inside a line: `#` after one of them, as bash reads it.
_COMMENT = re.compile(r"[ \t\n\v\f\r]#")


def read_settings(path: Path) -> dict[str, list[str]]:
    """Every ``key = value`` line of a job's file, each key's values in file order.

    racecar's rule (``lib/shared/_job_settings.py``), so ``make cron`` and this noun read a
    file alike: a line ends at a newline only; a line whose first non-space character is
    ``#``, and a ``#`` after a space or a tab, start a comment; a line with no ``=``, no key
    or no value is skipped. A reader that wants one value takes the last.
    """
    return parse_settings(path.read_bytes().decode("utf-8"))


def parse_settings(text: str) -> dict[str, list[str]]:
    """`read_settings` over a job file's text rather than its path."""
    found: dict[str, list[str]] = {}
    for line in text.split("\n"):
        line = line.strip(_SPACE)
        if line.startswith("#"):
            continue
        key, sep, value = _COMMENT.split(line, maxsplit=1)[0].partition("=")
        key, value = key.strip(_SPACE), value.strip(_SPACE)
        if sep and key and value:
            found.setdefault(key, []).append(value)
    return found


def racecar_dirs() -> list[Path]:
    """Where racecar's job files may be, first first: the checkout this package runs from
    (``<repo>/.racecar/scripts/``), then the running Python's ``share/wicket/racecar/``.
    """
    # src/wicket/cron/lib/jobs.py: four folders up is the checkout.
    checkout = Path(__file__).resolve().parents[4] / ".racecar" / "scripts"
    return [checkout, Path(sys.prefix) / INSTALLED_RACECAR]


def racecar_dir(candidates: Sequence[Path] | None = None) -> Path | None:
    """The first folder that holds every one of `RACECAR_FILES`, or None."""
    for folder in racecar_dirs() if candidates is None else candidates:
        if all((folder / name).is_file() for name in RACECAR_FILES):
            return folder
    return None


@dataclass(frozen=True)
class Planned:
    """One job as the files say: its row, its crontab line when it is on, and whether the
    block notes it off (``# off:``): its file names it, and it is not on."""

    row: CronJob
    line: str | None
    noted: bool


def _last(settings: dict[str, list[str]], key: str) -> str | None:
    """The last value ``key`` has in ``settings`` (the last one wins), or None."""
    values = settings.get(key)
    return values[-1] if values else None


def plan(
    cronjobs: Path,
    racecar: Path | None,
    command: Callable[[str], str],
    pending: Mapping[str, str] | None = None,
) -> list[Planned]:
    """Each job in `JOBS` order: on (``switch = on`` and a ``schedule``), off with its
    reason, or unavailable (a racecar job with no racecar folder). ``command`` gives what
    cron runs for a job; an on job's line is ``<schedule> <command(job)>``. An
    ``# off:`` comment goes in the block for a file that names the job but does not switch
    it on, as ``install_cron.sh`` writes one. ``pending`` holds the text of job files as a
    dry run would write them (``init``'s defaults, ``switch``'s switched file): a job in it
    is planned from that text, not its file, so a dry run shows the block ``--apply`` would
    install."""
    planned: list[Planned] = []
    for job, owner, _ in JOBS:
        file = cronjobs / job
        text = (pending or {}).get(job)
        if text is not None:
            settings = parse_settings(text)
        else:
            settings = read_settings(file) if file.is_file() else {}
        switch = _last(settings, "switch")
        schedule = _last(settings, "schedule")
        state: CronState = "off"
        reason: str | None = None
        cause: CronCause | None = None
        line: str | None = None
        noted = True
        if not file.is_file() and text is None:
            reason, cause, noted = f"no {file}", "no_file", False
        elif switch is None:
            reason, cause, noted = f"no 'switch = on' in {file}", "no_switch", False
        elif switch != "on":
            reason, cause = f"switch = {switch} in {file}", "switched_off"
        elif schedule is None:
            reason, cause = f"no schedule in {file}", "no_schedule"
        elif owner == "racecar" and racecar is None:
            state, reason = "unavailable", "racecar's job files are not installed"
            cause = "no_racecar"
        else:
            state, line, noted = "on", f"{schedule} {command(job)}", False
        row: CronJob = {
            "object": "cron_job",
            "job": job,
            "owner": owner,
            "state": state,
            "schedule": schedule,
            "reason": reason,
            "cause": cause,
        }
        planned.append(Planned(row, line, noted))
    return planned
