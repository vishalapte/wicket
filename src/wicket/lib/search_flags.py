"""The search flags: ``--mail-account``, ``--query`` and the field flags of a stored-mail
search (docs/SEARCH.md), which ``wicket filter`` and ``wicket contacts harvest`` both take.

The one home of the flags and their help. Each field flag is the shorthand for its tag
(``--from x`` is ``from:x``); `wicket.search.flag_fields` reads them back in the order of
`wicket.search.FLAG_TAGS`.
"""

from __future__ import annotations

import argparse


def add_search_flags(verb: argparse.ArgumentParser) -> None:
    """``--mail-account``, ``--query``, ``--from``/``--to``/``--cc``/``--bcc``,
    ``--subject``, ``--attachment [EXT]``, ``--after`` and ``--before`` on ``verb``."""
    verb.add_argument(
        "--mail-account",
        action="append",
        default=None,
        help="Search only this account (a mailbox or a bucket); repeatable (any of "
        "them). Absent: every account.",
    )
    verb.add_argument(
        "--query",
        default=None,
        help='A search in the archive grammar (docs/SEARCH.md): "from:example.com '
        'subject:invoice", "has:attachment", "attachment:pdf", "a OR b", "NOT x".',
    )
    for flag, dest, what in (
        ("--from", "from_", "A sender address, domain or *.domain (from:)"),
        ("--to", "to", "A to address, domain or *.domain (to:)"),
        ("--cc", "cc", "A cc address, domain or *.domain (cc:)"),
        ("--bcc", "bcc", "A bcc address, domain or *.domain (bcc:)"),
        ("--subject", "subject", "Text the subject contains, case ignored (subject:)"),
    ):
        verb.add_argument(
            flag,
            dest=dest,
            action="append",
            default=None,
            metavar="TEXT" if dest == "subject" else "ADDRESS",
            help=f"{what}; repeatable.",
        )
    verb.add_argument(
        "--attachment",
        action="append",
        nargs="?",
        const=None,
        default=None,
        metavar="EXT",
        help="With no value, a message with any attachment (has:attachment); with an "
        "extension (pdf or .pdf), one with an attachment of that type "
        "(attachment:pdf); repeatable.",
    )
    for flag, what in (("--after", "at or after"), ("--before", "before")):
        verb.add_argument(
            flag,
            default=None,
            metavar="TIME",
            help=f"Received {what} TIME ({flag[2:]}:TIME): an ISO 8601 date-time with "
            "its offset (2026-12-29T09:00+05:30, or Z), or a date (2026-12-29 or "
            "2026/12/29), the start of that day in UTC. A date-time with no offset "
            "exits 2.",
        )
