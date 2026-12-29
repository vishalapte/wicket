"""The shapes the routes api returns: one TypedDict per verb, and its rows.

The one home of every routes result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. They live in
``lib`` so the api and the renderers can both import them while nothing in ``lib``
imports the api. A result holds JSON types only: a date is an ISO string, an exact
amount a decimal string, never a float.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class RoutesRow(TypedDict):
    """One account and what sends mail to it: sender domains (`--from`), your addresses
    (`--to`)."""

    object: Literal["routes"]
    account: str
    domains: list[str]
    addresses: list[str]


class CreateRoutes(RoutesRow):
    """What ``account routes create`` returns: the account's routes after the addition.
    With ``dry_run`` (no ``--apply``) nothing was written; the entry is what the file
    would hold."""

    dry_run: bool


class DeleteRoutes(RoutesRow):
    """What ``account routes delete`` returns: the account's routes left after the
    removal. With ``dry_run`` (no ``--apply``) nothing was written; the entry is what the
    file would hold."""

    dry_run: bool


class ListRoutes(TypedDict):
    """What ``account routes list`` returns: every account named in either file, as a list
    object."""

    object: Literal["list"]
    data: list[RoutesRow]
    has_more: bool
