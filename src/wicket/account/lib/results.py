"""The shapes the account api returns: one TypedDict per verb.

The one home of every account result shape. The api returns them, the renderers read
them, and ``output()`` publishes them as JSON Schema; nothing restates them. A result
holds JSON types only.
"""

from __future__ import annotations

from typing import Literal, TypedDict


class AccountRow(TypedDict):
    """One account: its name, its ``imap.json`` link's target (``config``) and its data
    folder (``data``).

    ``config`` is what the ``imap.json`` link points to, or a real file's own path, and
    None when the account has no config folder holding one (a bucket). ``data`` is the
    account's folder under ``<mail-root>/accounts/``, None when it has none.
    """

    object: Literal["account"]
    name: str
    config: str | None
    data: str | None


class ListAccount(TypedDict):
    """What ``account list`` returns: every account either half names, sorted, as a list
    object."""

    object: Literal["list"]
    data: list[AccountRow]
    has_more: bool


class Link(TypedDict):
    """What making an account's ``imap.json`` link returns (`link.create_link`, which
    ``account create`` and ``wicket init`` both call): the account, the link's target, and
    whether this call made it, or with ``dry_run`` would."""

    object: Literal["account"]
    name: str
    config: str
    changed: bool
    dry_run: bool


class CreateAccount(TypedDict):
    """What ``account create`` returns: the account, its ``imap.json`` link's target (None
    without ``--config``), its data folder, and whether this call made either.
    With ``dry_run`` (no ``--apply``) nothing was written, and ``changed`` says what
    would change."""

    object: Literal["account"]
    name: str
    config: str | None
    data: str
    changed: bool
    dry_run: bool


class DeleteAccount(TypedDict):
    """What ``account delete`` returns: the name, and whether anything was taken out (the
    ``imap.json`` link removed or a real file renamed, the emptied config folder, the
    empty data folder).
    With ``dry_run`` (no ``--apply``) nothing was written, and ``changed`` says what
    would change."""

    object: Literal["account"]
    name: str
    changed: bool
    dry_run: bool
