"""The shapes the contacts api returns: one TypedDict per verb, and its rows.

The one home of every contacts result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. They live in
``lib`` so the api and the renderers can both import them while nothing in ``lib``
imports the api. A result holds JSON types only.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class ContactRow(TypedDict):
    """One address in one account's selected mail (ontology/domain/mail/contact): each
    count is the number of those messages whose field holds the address, once a message.
    """

    object: Literal["contact"]
    email_address: str
    mail_account: str
    from_count: int
    to_count: int
    cc_count: int
    bcc_count: int


class HarvestContacts(TypedDict):
    """What ``contacts harvest`` returns: the census, as a list object, by total count
    (highest first), then ``email_address``, then ``mail_account``."""

    object: Literal["list"]
    data: list[ContactRow]
    has_more: bool
