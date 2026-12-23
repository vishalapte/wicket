"""The filter worker: the stored messages a search matches, as ``message`` rows.

The rule of what is stored and matches is `wicket.search.held`'s; this module only
shapes each answer as a `MessageRow` (the row as stored, its store and its file) and
orders the verb's answer newest first. ``report --subjects`` shapes its rows here too.
Read-only: no IMAP, no credentials, no write.
"""

from __future__ import annotations

from collections.abc import Iterable

from wicket.search import Query, held

from .results import MessageRow


def rows(stores: Iterable[str], tree: Query | None) -> list[MessageRow]:
    """Every stored message of each store that ``tree`` matches (every one when None),
    in store order."""
    return [
        {**row, "object": "message", "account": store, "file": str(path)}
        for store in stores
        for row, path in held(store, tree)
    ]


def newest_first(found: list[MessageRow]) -> list[MessageRow]:
    """``found`` ordered by ``date``, newest first; a row with no date last."""
    return sorted(found, key=lambda row: row.get("date") or "", reverse=True)
