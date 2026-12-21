"""The shapes the account api returns: one TypedDict per verb.

The one home of every account result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. A result
holds JSON types only.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class AccountRow(TypedDict):
    """One account: its name and its ``imap.json`` link's target (``config``).

    The target is what the ``imap.json`` link points to, or a real file's own path.
    """

    object: Literal["account"]
    name: str
    config: str


class ListAccount(TypedDict):
    """What ``account list`` returns: every account, sorted, as a list object."""

    object: Literal["list"]
    data: list[AccountRow]
    has_more: bool


class CreateAccount(TypedDict):
    """What ``account create`` returns: the account, its ``imap.json`` link's target, and
    whether this call made it.
    With ``dry_run`` (no ``--apply``) nothing was written, and ``changed`` says what
    would change."""

    object: Literal["account"]
    name: str
    config: str
    changed: bool
    dry_run: bool


class DeleteAccount(TypedDict):
    """What ``account delete`` returns: the name, and whether ``imap.json`` was taken out
    (a link removed, or a real file renamed).
    With ``dry_run`` (no ``--apply``) nothing was written, and ``changed`` says what
    would change."""

    object: Literal["account"]
    name: str
    changed: bool
    dry_run: bool
