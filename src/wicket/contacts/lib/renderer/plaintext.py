"""The contacts views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them.
"""

from __future__ import annotations

import logging

from ..results import HarvestContacts

logger = logging.getLogger(__name__)

# The header: each row's keys but ``object``, in the order `print_harvest` prints them.
COLUMNS = (
    "email_address",
    "mail_account",
    "from_count",
    "to_count",
    "cc_count",
    "bcc_count",
)


def print_harvest(result: HarvestContacts) -> None:
    """``contacts harvest`` as text: a header naming the columns, then one row per line,
    tab-separated, in the result's order."""
    print("\t".join(COLUMNS))
    for row in result["data"]:
        cells = (
            row["email_address"],
            row["mail_account"],
            row["from_count"],
            row["to_count"],
            row["cc_count"],
            row["bcc_count"],
        )
        print("\t".join(str(cell) for cell in cells))


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
