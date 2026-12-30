"""The filter worker: the stored messages a search matches, as ``message`` rows.

The rule of what is stored and matches is `wicket.search.held`'s; this module only
shapes each answer as a `search.MessageRow` (`search.message_row`: the row as stored,
its account and its file) and orders the verb's answer newest first. ``report --subjects``
shapes its rows here too. Read-only: no IMAP, no credentials, no write.
"""

from __future__ import annotations

from collections.abc import Iterable

from wicket.search import MessageRow, Query, held, message_row
from wicket.sqlindex import Search


def rows(
    accounts: Iterable[str], tree: Query | None, index: Search | None = None
) -> list[MessageRow]:
    """Every stored message of each account that ``tree`` matches (every one when None),
    in account order; with ``index``, each shard it vouches for read by its candidates.
    """
    return [
        message_row(account, row, path)
        for account in accounts
        for row, path in held(account, tree, index=index)
    ]


def newest_first(found: list[MessageRow]) -> list[MessageRow]:
    """``found`` ordered by ``date``, newest first; a row with no date last."""
    return sorted(found, key=lambda row: row.get("date") or "", reverse=True)
