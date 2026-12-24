"""The handlers that failed: ``wicket.log``'s ``mailjobs.exit`` lines whose code was not 0.

`wicket.mailjobs.exit` logs one ``mailjobs.exit`` line per handler it waited for. `failures`
reads them back (`log.parse_line`, the formatter's inverse) and keeps, per row, the exits in
the window whose code was not 0. Only the current ``wicket.log`` is read: lines another tool
rotated away are not.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import timezone
from pathlib import Path

from wicket.log import parse_line

from .results import Failure

EXIT_EVENT = "mailjobs.exit"


def exit_lines(path: Path) -> list[str]:
    """Each ``mailjobs.exit`` line of the log at ``path``, in file order; none when the
    log is absent. Raises ``OSError`` when it exists and cannot be read."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    marker = f" event={EXIT_EVENT} "
    return [line for line in text.splitlines() if marker in line]


def failures(lines: Iterable[str], first: str) -> list[Failure]:
    """Each row whose ``mailjobs.exit`` on or after the day ``first`` (``YYYY-MM-DD``, the
    line's time in UTC) had a code that was not 0, in the order each first failed; its count,
    and the last one's code and start. Raises ``ValueError`` for a line that is not one.
    """
    found: dict[tuple[str, int, int], Failure] = {}
    for line in lines:
        when, fields = parse_line(line)
        if fields.get("event") != EXIT_EVENT:
            continue
        if when.astimezone(timezone.utc).date().isoformat() < first:
            continue
        try:
            code = int(fields["code"])
            key = (fields["app"], int(fields["file"]), int(fields["row"]))
            start = fields["start"]
        except KeyError as exc:
            raise ValueError(f"a {EXIT_EVENT} line lacks {exc}") from exc
        if code == 0:
            continue
        failure = found.setdefault(
            key,
            {
                "object": "mailjobs_failure",
                "app": key[0],
                "file": key[1],
                "row_index": key[2],
                "failed": 0,
                "code": code,
                "start": start,
            },
        )
        failure["failed"] += 1
        failure["code"], failure["start"] = code, start
    return list(found.values())
