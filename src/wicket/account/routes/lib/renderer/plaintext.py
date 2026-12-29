"""The routes views as terminal text.

Every line this noun's cli prints is written here. Each ``print_<verb>`` takes that verb's
result and writes it; it reads no file and decides nothing, and it reads the same types
the api returns, so what it prints cannot drift from them.
"""

from __future__ import annotations

import logging

from wicket.lib.apply import print_dry_run

from ..results import CreateRoutes, DeleteRoutes, ListRoutes

logger = logging.getLogger(__name__)


def _routes(account: str, domains: list[str], addresses: list[str]) -> None:
    print(account)
    print(f"  from: {', '.join(domains) if domains else '(none)'}")
    print(f"  to:   {', '.join(addresses) if addresses else '(none)'}")


def print_create(result: CreateRoutes) -> None:
    """``account routes create`` as text: the account's routes after the addition."""
    _routes(result["account"], result["domains"], result["addresses"])
    print_dry_run(result)


def print_delete(result: DeleteRoutes) -> None:
    """``account routes delete`` as text: the account's routes left after the removal."""
    _routes(result["account"], result["domains"], result["addresses"])
    print_dry_run(result)


def print_list(result: ListRoutes) -> None:
    """``account routes list`` as text: each account, its sender domains and your
    addresses."""
    for entry in result["data"]:
        _routes(entry["account"], entry["domains"], entry["addresses"])


def error(message: str) -> None:
    """A refusal the api raised, on stderr, so stdout stays empty: a message-only record
    (the api logged its event, `errors.refusals`)."""
    logger.error(message)
