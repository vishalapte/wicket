"""The shapes the store api returns: one TypedDict per verb, and its rows.

The one home of every store result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. They live in
``lib`` so the api and the renderers can both import them while nothing in ``lib``
imports the api. A result holds JSON types only: a date is an ISO string, an exact
amount a decimal string, never a float.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class StoreRow(TypedDict):
    """One store and what sends mail to it: sender domains (`--from`), your addresses (`--to`)."""

    object: Literal["store"]
    store: str
    domains: list[str]
    addresses: list[str]


class CreateStore(StoreRow):
    """What ``store create`` returns: the store's entries after the addition.
    With ``dry_run`` (no ``--apply``) nothing was written; the entry is what the file
    would hold."""

    dry_run: bool


class DeleteStore(StoreRow):
    """What ``store delete`` returns: the store's entries left after the removal.
    With ``dry_run`` (no ``--apply``) nothing was written; the entry is what the file
    would hold."""

    dry_run: bool


class ListStore(TypedDict):
    """What ``store list`` returns: every store named in either file, as a list object."""

    object: Literal["list"]
    data: list[StoreRow]
    has_more: bool
