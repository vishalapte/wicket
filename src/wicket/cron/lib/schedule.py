"""The plain crontab times: their words, the newest time one fired, and how one is written.

A plain time is one of four patterns: every N minutes (``*/15 * * * *``), every hour at a
minute (``0 * * * *``), daily at a time (``30 7 * * *``) or weekly on a day at a time
(``0 6 * * 1``). Any other five fields are a custom time: it has no words and no fire time
here, and a reader says so. cron reads a time in the machine's local time, so `last_fire`
works in the zone of the moment it is given.

Complexity: O(1) per time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

#: The days of the week, as cron numbers them: 0 (and 7) is Sunday.
DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

Repeat = Literal["minutes", "hourly", "daily", "weekly"]


@dataclass(frozen=True)
class Plain:
    """A plain time: how it repeats, its minute (or its step, for ``minutes``), and its hour
    and day where it has them."""

    repeat: Repeat
    minute: int
    hour: int | None = None
    day: int | None = None


def _number(field: str, top: int) -> int | None:
    return int(field) if field.isdigit() and int(field) <= top else None


# pylint: disable-next=too-many-return-statements
def plain(schedule: object) -> Plain | None:
    """``schedule`` as a plain time, or None for a custom one or no time at all."""
    if not isinstance(schedule, str):
        return None
    fields = schedule.split()
    if len(fields) != 5:
        return None
    minute, hour, dom, month, dow = fields
    if dom != "*" or month != "*":
        return None
    if minute.startswith("*/") and hour == dow == "*":
        step = _number(minute[2:], 59)
        return Plain("minutes", step) if step else None
    at = _number(minute, 59)
    if at is None:
        return None
    if hour == "*":
        return Plain("hourly", at) if dow == "*" else None
    hours = _number(hour, 23)
    if hours is None:
        return None
    if dow == "*":
        return Plain("daily", at, hours)
    day = _number(dow, 7)
    return None if day is None else Plain("weekly", at, hours, day % 7)


def words(schedule: object) -> str | None:
    """A plain time in words (``every hour at :30``, ``daily at 07:30``, ``every 15
    minutes``, ``weekly on Monday at 06:00``), or None for a custom one."""
    found = plain(schedule)
    if found is None:
        return None
    if found.repeat == "minutes":
        return f"every {found.minute} minutes"
    if found.repeat == "hourly":
        return f"every hour at :{found.minute:02d}"
    at = f"{found.hour:02d}:{found.minute:02d}"
    if found.repeat == "daily":
        return f"daily at {at}"
    return f"weekly on {DAYS[found.day or 0]} at {at}"


def last_fire(schedule: object, moment: datetime) -> datetime | None:
    """The newest time on or before ``moment`` at which ``schedule`` fired, in
    ``moment``'s zone; None for a custom time."""
    found = plain(schedule)
    if found is None:
        return None
    top = moment.replace(second=0, microsecond=0)
    if found.repeat == "minutes":
        return top.replace(minute=top.minute - top.minute % found.minute)
    if found.repeat == "hourly":
        fired = top.replace(minute=found.minute)
        return fired if fired <= moment else fired - timedelta(hours=1)
    fired = top.replace(hour=found.hour or 0, minute=found.minute)
    if found.repeat == "daily":
        return fired if fired <= moment else fired - timedelta(days=1)
    # cron's Sunday is 0; Python's Monday is 0.
    back = (fired.weekday() + 1 - (found.day or 0)) % 7
    fired -= timedelta(days=back)
    return fired if fired <= moment else fired - timedelta(days=7)


def compose(repeat: str, at: str, day: str = "") -> str:
    """The five fields of a plain time from a picker: ``hourly`` with ``:MM`` or ``HH:MM``
    (its minute is used), ``daily`` with ``HH:MM``, ``weekly`` with ``HH:MM`` and a day
    (``0``-``6``, 0 Sunday). Raises ``ValueError`` for anything else."""
    hour, sep, minute = at.strip().rpartition(":")
    if not sep or not minute.isdigit() or int(minute) > 59:
        raise ValueError(f"the time {at!r} is not HH:MM")
    if repeat == "hourly":
        return f"{int(minute)} * * * *"
    if not hour.isdigit() or int(hour) > 23:
        raise ValueError(f"the time {at!r} is not HH:MM")
    if repeat == "daily":
        return f"{int(minute)} {int(hour)} * * *"
    if repeat == "weekly":
        if not day.isdigit() or int(day) > 6:
            raise ValueError(f"the day {day!r} is not one of 0 to 6")
        return f"{int(minute)} {int(hour)} * * {int(day)}"
    raise ValueError(f"repeat {repeat!r} is not hourly, daily or weekly")
