"""The pin worker: the computation, with no knowledge of who calls it.

No argument parsing, no printing, no default chosen on a caller's behalf. ``api`` imports
from here and reaches no deeper; the renderers under ``lib/renderer/`` import only
``lib.results``. Each ID's file is `wicket.lookup`'s answer. A change of flags keeps every
other flag the file carries: it reads ``st_flags``, adds or removes ``UF_IMMUTABLE``, and
writes the word back with ``os.chflags``; then the flag is read back. Only the flags
change, never a byte of the file. pin logs no event of its own: a call that raises is
``wicket.caught``, and the request ends in ``wicket.end`` (`errors.refusals`).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Sequence
from pathlib import Path

from wicket.log import caught
from wicket.lookup import resolve

from .results import PinRow

#: A change of a file's flags word: the word read, to the word written.
Change = Callable[[int], int]


def lock(flags: int) -> int:
    """``flags`` with the user-immutable flag added (``chflags uchg``)."""
    return flags | stat.UF_IMMUTABLE


def unlock(flags: int) -> int:
    """``flags`` with the user-immutable flag removed (``chflags nouchg``)."""
    return flags & ~stat.UF_IMMUTABLE


def _flag(path: Path, change: Change | None) -> bool | None:
    """Apply ``change`` to the file's flags, when given, then read the lock back; None
    when a call raised (logged, and the run goes on)."""
    try:
        if change is not None:
            os.chflags(path, change(os.stat(path).st_flags))
        return bool(os.stat(path).st_flags & stat.UF_IMMUTABLE)
    except OSError as exc:
        caught(exc)
        return None


def pin_rows(ids: Sequence[str], change: Change | None) -> list[PinRow]:
    """One row per ID (`lookup.resolve`): each stored file's flags changed by ``change``,
    or only read when it is None, and the lock read back."""
    return [
        {
            "object": "pin",
            "given": ref.given,
            "id": ref.id,
            "file": str(ref.file) if ref.file else None,
            "locked": _flag(ref.file, change) if ref.file else None,
        }
        for ref in resolve(ids)
    ]
