"""The summary views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing.
"""

from __future__ import annotations

import logging

from ..results import RefreshSummary

logger = logging.getLogger(__name__)


def print_refresh(result: RefreshSummary) -> None:
    """``summary refresh`` as text: each summary written, or the account with no data folder."""
    for row in result["data"]:
        if row["summary"] is None:
            print(f"{row['account']}: no data folder, nothing written")
        else:
            print(f"{row['account']}: wrote {row['summary']}")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
