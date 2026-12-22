"""The pin api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``. No verb
opens an IMAP connection. set and clear act at once, as halt's do: each is undone by the
other, and ``check`` writes nothing.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable

from wicket.errors import ApiError, refusals, refusing

from .lib import lock, pin_rows, unlock
from .lib.results import CheckPin, ClearPin, SetPin


def _require_file_flags() -> None:
    """Refuse when this system has no user-settable immutable flag (Linux has none)."""
    if not (hasattr(os, "chflags") and hasattr(stat, "UF_IMMUTABLE")):
        raise ApiError("this system has no user-immutable file flag", "no_file_flags")


@refusals
def set_pin(ids: list[str]) -> SetPin:
    """Lock each Message-ID's stored file against deletion, keeping its other flags, and
    read the flag back."""
    _require_file_flags()
    with refusing():
        rows = pin_rows(ids, lock)
    return {"object": "list", "data": rows, "has_more": False}


@refusals
def clear_pin(ids: list[str]) -> ClearPin:
    """Unlock each Message-ID's stored file, keeping its other flags, and read the flag
    back."""
    _require_file_flags()
    with refusing():
        rows = pin_rows(ids, unlock)
    return {"object": "list", "data": rows, "has_more": False}


@refusals
def check_pin(ids: list[str]) -> CheckPin:
    """List each Message-ID with its stored file and whether it is locked; write nothing."""
    _require_file_flags()
    with refusing():
        rows = pin_rows(ids, None)
    return {"object": "list", "data": rows, "has_more": False}


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "set": set_pin,
    "clear": clear_pin,
    "check": check_pin,
}
