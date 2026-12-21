"""The account api: the one place a request becomes a decision.

Every surface calls these functions and nothing below them. Each verb is one function
returning one result type from ``lib.results``, plain JSON. A request the api cannot run
raises ``ApiError`` (`LinkRefused`, which carries the error packet's code). No verb
opens an IMAP connection or reads the mail root.

An account is a folder ``~/.config/wicket/accounts/<name>/`` (``env.account_dirs``)
holding ``imap.json``, a link to the provider's file (``~/.config/gmail/<name>/imap.json``;
a Fastmail one, made by hand, links into ``~/.config/fastmail/<login>/``). Nothing else is
stored, so a folder and link made by hand work the same.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.env import CREDENTIALS_FILENAME
from wicket.errors import refusals
from wicket.log import set_process_account

from .lib import LinkRefused
from .lib.results import CreateAccount, DeleteAccount, ListAccount


def _checked(name: str) -> str:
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


def _link(name: str) -> Path:
    """The account's ``imap.json``: ``~/.config/wicket/accounts/<name>/imap.json``."""
    return env.resolve_accounts_dir() / name / CREDENTIALS_FILENAME


def _target(link: Path) -> str:
    """What ``imap.json`` names: a link's target, or a real file's own path."""
    return os.readlink(link) if link.is_symlink() else str(link)


@refusals
def list_account() -> ListAccount:
    """List each account: its name and the target of its imap.json link."""
    return {
        "object": "list",
        "data": [
            {
                "object": "account",
                "name": p.name,
                "config": _target(p / CREDENTIALS_FILENAME),
            }
            for p in env.account_dirs()
        ],
        "has_more": False,
    }


@refusals
def create_account(name: str, config: Path, apply: bool = False) -> CreateAccount:
    """Make ~/.config/wicket/accounts/<name>/ and link its imap.json to
    <config>/imap.json; written only with ``apply``.

    The same link already there changes nothing. A missing ``config`` folder and an
    ``imap.json`` naming another target are refused, and nothing is written. The target
    file need not exist yet: the first interactive fetch writes it through the link. A
    relative ``config`` is made absolute from the current directory, the folder checked,
    as a relative link target would be read from the account's folder instead.
    """
    set_process_account(_checked(name))
    folder = config.expanduser().absolute()
    target = folder / CREDENTIALS_FILENAME
    link = _link(name)
    if link.is_symlink() or link.exists():
        current = _target(link)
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


@refusals
def delete_account(name: str, apply: bool = False) -> DeleteAccount:
    """Remove the imap.json link of ~/.config/wicket/accounts/<name>/; a real file is
    renamed imap_YYYYMMDD_HHMM.json. Written only with ``apply``.

    A link is removed, never what it points to. A real file is renamed (the local time
    of the delete) in the same folder, so the credential survives and the folder is no
    account; that name already there is refused, and nothing is moved. No ``imap.json``
    changes nothing; the folder itself is kept.
    """
    set_process_account(_checked(name))
    link = _link(name)
    if link.is_symlink():
        if apply:
            link.unlink()
        return {
            "object": "account",
            "name": name,
            "changed": True,
            "dry_run": not apply,
        }
    if not link.exists():
        return {
            "object": "account",
            "name": name,
            "changed": False,
            "dry_run": not apply,
        }
    kept = link.with_name(f"imap_{datetime.now():%Y%m%d_%H%M}.json")
    if not apply:
        if kept.exists() or kept.is_symlink():
            raise LinkRefused(f"{kept.name} exists; nothing moved", "conflict")
        return {"object": "account", "name": name, "changed": True, "dry_run": True}
    try:
        os.link(link, kept)  # never replaces a file already there, unlike a rename
    except FileExistsError as exc:
        raise LinkRefused(f"{kept.name} exists; nothing moved", "conflict") from exc
    link.unlink()
    return {"object": "account", "name": name, "changed": True, "dry_run": False}


# CLI spelling -> the function it binds. A verb spelled like a builtin (`list`) is a key
# here rather than a function name; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "list": list_account,
    "create": create_account,
    "delete": delete_account,
}
