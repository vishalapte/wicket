"""The index api: the one place a request becomes a decision.

Every surface (this noun's cli, a cron job) calls these functions and nothing below them.
Each verb is one function returning one result type from ``lib.results``, plain JSON. A
request the api cannot run raises ``ApiError``. No verb opens an IMAP connection; the work
is `wicket.sqlindex`'s (docs/INDEX.md).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from wicket.errors import ApiError, refusals, refusing
from wicket.sqlindex import IndexBusy, check, refresh

from .lib.results import CheckIndex, RefreshIndex, SkippedShard


@refusals
def refresh_index() -> RefreshIndex:
    """Bring the search index up to date with every account's manifests: index each new or
    changed one, drop each one gone, and publish by rename; write nothing when every one is
    current. Refuses when the mail root is absent (a locked vault), when the database's
    folder has no parent, and when another refresh is running."""
    with refusing(ValueError, FileNotFoundError, IndexBusy):
        done = refresh()
    skipped = [
        cast(
            SkippedShard,
            {"object": "index_skip", "account": a, "year": y, "reason": r},
        )
        for a, y, r in done.skipped
    ]
    return cast(
        RefreshIndex,
        {
            "object": "index_refresh",
            "database": str(done.database),
            "built": done.built,
            "rebuilt": done.rebuilt,
            "manifests": done.manifests,
            "indexed": done.indexed,
            "removed": done.removed,
            "skipped": skipped,
            "ms": done.ms,
        },
    )


@refusals
def check_index(deep: bool = False) -> CheckIndex:
    """Check the search index: SQLite's integrity_check and foreign_key_check, each
    manifest's row count, and each manifest's generation against its file; with ``deep``,
    also each current manifest's rows, re-derived from the manifest and compared with the
    ones the index holds (never inside a search). Read-only. Refuses ``index_damaged``
    when a check fails, and when the mail root is absent."""
    with refusing():
        done = check(deep=deep)
    if done.state == "damaged":
        raise ApiError(
            f"the search index at {done.database} is damaged: "
            + "; ".join(done.problems),
            "index_damaged",
        )
    return cast(
        CheckIndex,
        {
            "object": "index_check",
            "database": str(done.database),
            "state": done.state,
            "current": done.current,
            "stale": done.stale,
            "not_indexed": done.not_indexed,
            "gone": done.gone,
            "deep": done.deep,
        },
    )


# CLI spelling -> the function it binds; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "refresh": refresh_index,
    "check": check_index,
}
