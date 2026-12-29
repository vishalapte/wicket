"""The routes worker: the computation, with no knowledge of who calls it.

No argument parsing, no printing, no default chosen on a caller's behalf. ``api`` imports
from here and reaches no deeper; the renderers under ``lib/renderer/`` import only
``lib.results``.
"""

from __future__ import annotations

from wicket.maps import Map

from .results import RoutesRow


def row(account: str, routes: Map, accounts: Map) -> RoutesRow:
    """One account's sender domains (domain-routes.json) and your addresses
    (account-aliases.json)."""
    return {
        "object": "routes",
        "account": account,
        "domains": sorted(routes.get(account, [])),
        "addresses": sorted(accounts.get(account, [])),
    }


def rows(routes: Map, accounts: Map) -> list[RoutesRow]:
    """Every account named in either map, sorted."""
    return [
        row(account, routes, accounts)
        for account in sorted(set(routes) | set(accounts))
    ]
