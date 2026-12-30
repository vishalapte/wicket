"""The shapes the index api returns: one TypedDict per verb, and its rows.

The one home of every index result shape. The api returns them, the renderers read them,
and ``output()`` publishes them as JSON Schema; nothing restates them.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class SkippedShard(TypedDict):
    """One manifest a refresh left out, and why: ``changed`` while it was read, or
    ``unreadable`` (a line that is no row, a raw CR, or an id that is no string)."""

    object: Literal["index_skip"]
    account: str
    year: int
    reason: Literal["changed", "unreadable"]


class RefreshIndex(TypedDict):
    """What ``index refresh`` returns. ``built`` is ``new`` (a new database, every manifest
    indexed; ``rebuilt`` says why: ``absent``, ``incompatible`` or ``damaged``),
    ``updated`` (the changed and removed manifests) or ``unchanged`` (nothing written).
    """

    object: Literal["index_refresh"]
    database: str
    built: Literal["new", "updated", "unchanged"]
    rebuilt: Literal["absent", "incompatible", "damaged"] | None
    manifests: int
    indexed: int
    removed: int
    skipped: list[SkippedShard]
    ms: int


class CheckIndex(TypedDict):
    """What ``index check`` returns. ``state`` is ``absent``, ``incompatible`` (another
    schema, mail root or derivation: the next refresh rebuilds it) or ``ok``; a damaged
    database is a refusal (``index_damaged``). The counts compare every manifest on disk
    with the database: ``current``, ``stale`` (changed since it was indexed),
    ``not_indexed`` (no rows) and ``gone`` (rows, no manifest). ``deep`` is, with
    ``--deep``, how many current manifests were compared row by row and matched; None
    without it."""

    object: Literal["index_check"]
    database: str
    state: Literal["absent", "incompatible", "ok"]
    current: int
    stale: int
    not_indexed: int
    gone: int
    deep: int | None
