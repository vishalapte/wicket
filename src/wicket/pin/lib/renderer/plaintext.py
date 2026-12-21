"""The pin views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no store and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them.
"""

from __future__ import annotations

import logging

from ..results import CheckPin, ClearPin, PinRow, SetPin

logger = logging.getLogger(__name__)


def _line(row: PinRow) -> str:
    """One ID: ``locked``, ``unlocked`` or ``failed`` and its file, or ``dangling`` and
    the ID as given."""
    if row["file"] is None:
        return f"dangling  {row['given']}"
    if row["locked"] is None:
        return f"failed    {row['file']}"
    return f"{'locked' if row['locked'] else 'unlocked':<9} {row['file']}"


def print_set(result: SetPin) -> None:
    """``pin set`` as text: one line per ID."""
    for row in result["data"]:
        print(_line(row))


def print_clear(result: ClearPin) -> None:
    """``pin clear`` as text: one line per ID."""
    for row in result["data"]:
        print(_line(row))


def print_check(result: CheckPin) -> None:
    """``pin check`` as text: one line per ID."""
    for row in result["data"]:
        print(_line(row))


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
