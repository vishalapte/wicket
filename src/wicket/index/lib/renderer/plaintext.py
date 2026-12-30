"""The index views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing.
"""

from __future__ import annotations

import logging

from ..results import CheckIndex, RefreshIndex

logger = logging.getLogger(__name__)


def print_refresh(result: RefreshIndex) -> None:
    """``index refresh`` as text: what was written, then each manifest left out."""
    if result["built"] == "unchanged":
        print(
            f"{result['database']}: unchanged, {result['manifests']} manifests current"
        )
    else:
        why = f" ({result['rebuilt']})" if result["rebuilt"] else ""
        print(
            f"{result['database']}: {result['built']}{why}, {result['indexed']} of "
            f"{result['manifests']} manifests indexed, {result['removed']} removed, "
            f"{result['ms']} ms"
        )
    for skip in result["skipped"]:
        print(f"  left out {skip['account']} {skip['year']}: {skip['reason']}")


def print_check(result: CheckIndex) -> None:
    """``index check`` as text: the database's state and the manifests' counts."""
    print(f"{result['database']}: {result['state']}")
    if result["state"] == "ok":
        print(
            f"  {result['current']} current, {result['stale']} stale, "
            f"{result['not_indexed']} not indexed, {result['gone']} gone"
        )
        if result["deep"] is not None:
            print(f"  {result['deep']} current manifests match their rows")


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
