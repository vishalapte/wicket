"""An account's ``imap.json`` link: the one home of the rule that names and makes it.

``account create`` and ``wicket init`` both make the link here, so neither restates the
rule. No argument parsing, no printing.
"""

from __future__ import annotations

import os
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.env import CREDENTIALS_FILENAME
from wicket.log import set_process_account

from . import LinkRefused
from .results import CreateAccount


def checked_name(name: str) -> str:
    """``name``, when it is one folder name in canonical form; refused otherwise.

    A name holding ``/``, or ``.``, ``..`` or empty, would put the link outside its own
    folder under the accounts dir. A name that is not `env.normalize_account`'s form
    makes a folder no verb looks up. Refused, never rewritten, so the folder made is
    always the name typed.
    """
    if "/" in name or name in {"", ".", ".."}:
        raise LinkRefused(
            f"account name {name!r} is not one folder name", "invalid_param_value"
        )
    canonical = env.normalize_account(name)
    if name != canonical:
        raise LinkRefused(
            f"account name {name!r} is not in canonical form, which is {canonical!r}",
            "invalid_param_value",
        )
    return name


def link_path(name: str) -> Path:
    """The account's ``imap.json``: ``~/.config/wicket/accounts/<name>/imap.json``."""
    return env.resolve_accounts_dir() / name / CREDENTIALS_FILENAME


def link_target(link: Path) -> str:
    """What ``imap.json`` names: a link's target, or a real file's own path."""
    return os.readlink(link) if link.is_symlink() else str(link)


def create_link(name: str, config: Path, apply: bool = False) -> CreateAccount:
    """Make ~/.config/wicket/accounts/<name>/ and link its imap.json to
    <config>/imap.json; written only with ``apply``.

    The same link already there changes nothing. A missing ``config`` folder and an
    ``imap.json`` naming another target are refused, and nothing is written. The target
    file need not exist yet: the first interactive fetch writes it through the link. A
    relative ``config`` is made absolute from the current directory, the folder checked,
    as a relative link target would be read from the account's folder instead.
    """
    set_process_account(checked_name(name))
    folder = config.expanduser().absolute()
    target = folder / CREDENTIALS_FILENAME
    link = link_path(name)
    if link.is_symlink() or link.exists():
        current = link_target(link)
        if current == str(target):
            return {
                "object": "account",
                "name": name,
                "config": current,
                "changed": False,
                "dry_run": not apply,
            }
        raise LinkRefused(f"link exists with different target ({current})", "conflict")
    if not folder.exists():
        raise LinkRefused("--config path does not exist", "not_found")
    if apply:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
    return {
        "object": "account",
        "name": name,
        "config": str(target),
        "changed": True,
        "dry_run": not apply,
    }
