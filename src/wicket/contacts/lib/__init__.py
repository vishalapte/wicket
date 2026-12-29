"""The contacts worker: the census, with no knowledge of who calls it.

No argument parsing, no printing, no default chosen on a caller's behalf. ``api`` imports
from here and reaches no deeper; the renderers under ``lib/renderer/`` import only
``lib.results``. The messages are `wicket.search.held`'s, the search ``wicket filter``
runs, and each field's addresses are `wicket.message.addresses`', the parser the search's
address tags read. Read-only: no IMAP, no credentials, no write.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from wicket.message import addresses
from wicket.search import ADDRESS_FIELDS, Query, held

from .results import ContactRow


def census(accounts: Iterable[str], tree: Query | None) -> list[ContactRow]:
    """One row per (address, account) pair in the ``from``, ``to``, ``cc`` and ``bcc`` of
    each account's stored messages that ``tree`` matches (every one when None). A count
    is the number of those messages whose field holds the address: an address twice in
    one field of one message counts once. By total count, highest first, then address,
    then account."""
    counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: dict.fromkeys(ADDRESS_FIELDS, 0)
    )
    for account in accounts:
        for row, _path in held(account, tree):
            for field in ADDRESS_FIELDS:
                for address in set(addresses(row.get(field))):
                    counts[(address, account)][field] += 1
    rows: list[ContactRow] = [
        {
            "object": "contact",
            "email_address": address,
            "mail_account": account,
            "from_count": seen["from"],
            "to_count": seen["to"],
            "cc_count": seen["cc"],
            "bcc_count": seen["bcc"],
        }
        for (address, account), seen in counts.items()
    ]
    return sorted(rows, key=_order)


def _order(row: ContactRow) -> tuple[int, str, str]:
    total = row["from_count"] + row["to_count"] + row["cc_count"] + row["bcc_count"]
    return (-total, row["email_address"], row["mail_account"])
