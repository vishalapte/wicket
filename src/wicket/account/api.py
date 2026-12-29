"""The account api: the one place a request becomes a decision.

Every surface calls these functions and nothing below them. Each verb is one function
returning one result type from ``lib.results``, plain JSON. A request the api cannot run
raises ``ApiError`` (`LinkRefused`, which carries the error packet's code). No verb
opens an IMAP connection.

An account has two folders of one name, and config and data call it the same thing. Its
config folder, ``~/.config/wicket/accounts/<name>/`` (``env.account_dirs``), holds
``imap.json``, a link to the provider's file (``~/.config/gmail/<name>/imap.json``; a
Fastmail one, made by hand, links into ``~/.config/fastmail/<login>/``); a bucket has
none. Its data folder, ``<mail-root>/accounts/<name>/`` (``env.resolve_account_dir``),
holds its manifest and its mail. ``account create`` is the one explicit act that makes
an account (``wicket init`` makes the data folder only on the owner's yes at its prompt);
no other verb makes one. Nothing else is stored, so folders and a link made
by hand work the same.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.env import CREDENTIALS_FILENAME
from wicket.errors import ApiError, refusals, refusing, require_name
from wicket.log import set_process_account

from .lib import LinkRefused
from .lib.link import checked_name, create_link, link_path, link_target
from .lib.results import AccountRow, CreateAccount, DeleteAccount, ListAccount

# `import wicket.env as env`: `env.MAIL_ROOT` and `env.DEFAULT_STATE_DIR` are read when
# called, so a test's `monkeypatch.setattr(env, ...)` reaches them.


def _row(name: str, config: Path | None, data: Path | None) -> AccountRow:
    """One account's two halves: its ``imap.json`` target and its data folder."""
    return {
        "object": "account",
        "name": name,
        "config": link_target(config / CREDENTIALS_FILENAME) if config else None,
        "data": str(data) if data else None,
    }


@refusals
def list_account() -> ListAccount:
    """List each account: its name, the target of its imap.json link and its data folder.

    An account is a config folder holding ``imap.json`` (``env.account_dirs``) or a data
    folder under ``<mail-root>/accounts/``, or both; a config folder with no ``imap.json``
    and no data folder is none.
    """
    with refusing():
        root = env.require_mail_root() / env.ACCOUNTS_DIRNAME
    configs = {p.name: p for p in env.account_dirs()}
    datas = {
        p.name: p
        for p in sorted(root.iterdir())
        if p.is_dir() and not p.name.startswith(".")
    }
    return {
        "object": "list",
        "data": [
            _row(name, configs.get(name), datas.get(name))
            for name in sorted(set(configs) | set(datas))
        ],
        "has_more": False,
    }


@refusals
def create_account(
    name: str, config: Path | None = None, apply: bool = False
) -> CreateAccount:
    """Make the account: its data folder, <mail-root>/accounts/<name>/, and with
    ``config`` its ~/.config/wicket/accounts/<name>/ folder, whose imap.json links to
    <config>/imap.json; written only with ``apply``.

    A bucket has no config, so ``config`` is optional. The same folder and the same link
    already there change nothing. An absent mail root, a name that is neither an address
    nor a bucket name, a missing ``config`` folder and an ``imap.json`` naming another
    target are refused, and nothing is written. The link's target file need not exist yet:
    the first interactive fetch writes it through the link. A relative ``config`` is made
    absolute from the current directory, as a relative link target would be read from the
    account's folder instead.
    """
    name = checked_name(require_name(name, "the account name"))
    if not env.is_destination(name):
        raise LinkRefused(
            f"account name {name!r} is neither an address nor a bucket name",
            "invalid_param_value",
        )
    set_process_account(name)
    with refusing():
        env.require_mail_root()
    data = env.resolve_account_dir(name)
    linked = create_link(name, config, apply=False) if config is not None else None
    changed = not data.is_dir() or bool(linked and linked["changed"])
    if apply:
        if not data.is_dir():
            data.mkdir()
        if config is not None:
            create_link(name, config, apply=True)
    return {
        "object": "account",
        "name": name,
        "config": linked["config"] if linked else None,
        "data": str(data),
        "changed": changed,
        "dry_run": not apply,
    }


def _take_imap_json(link: Path, apply: bool) -> bool:
    """Take the account's ``imap.json`` out: a link removed, never what it points to; a
    real file renamed ``imap_YYYYMMDD_HHMM.json`` (the local time) in the same folder, so
    the credential survives. True when there is one to take; that name already there is
    refused, and nothing is moved."""
    if link.is_symlink():
        if apply:
            link.unlink()
        return True
    if not link.exists():
        return False
    kept = link.with_name(f"imap_{datetime.now():%Y%m%d_%H%M}.json")
    if not apply:
        if kept.exists() or kept.is_symlink():
            raise LinkRefused(f"{kept.name} exists; nothing moved", "conflict")
        return True
    try:
        os.link(link, kept)  # never replaces a file already there, unlike a rename
    except FileExistsError as exc:
        raise LinkRefused(f"{kept.name} exists; nothing moved", "conflict") from exc
    link.unlink()
    return True


@refusals
def delete_account(name: str, apply: bool = False) -> DeleteAccount:
    """Delete the account: take out the imap.json of ~/.config/wicket/accounts/<name>/
    (a link removed; a real file renamed imap_YYYYMMDD_HHMM.json), remove that folder when
    it is then empty, and remove the empty data folder <mail-root>/accounts/<name>/.
    Written only with ``apply``.

    An archived message is never deleted, so a data folder holding anything refuses the
    whole command and nothing is changed. A config folder still holding a renamed
    credential, or anything else, is kept. An account with neither folder changes nothing.
    """
    name = checked_name(require_name(name, "the account name"))
    set_process_account(name)
    with refusing():
        env.require_mail_root()
    data = env.resolve_account_dir(name)
    if data.is_dir() and any(data.iterdir()):
        raise ApiError(
            f"account {name!r} has a data folder that is not empty ({data})",
            "not_empty",
        )
    link = link_path(name)
    folder = link.parent
    changed = _take_imap_json(link, apply)
    if folder.is_dir() and not any(p for p in folder.iterdir() if p != link):
        changed = True
        if apply:
            folder.rmdir()
    if data.is_dir():
        changed = True
        if apply:
            data.rmdir()
    return {"object": "account", "name": name, "changed": changed, "dry_run": not apply}


# CLI spelling -> the function it binds. A verb spelled like a builtin (`list`) is a key
# here rather than a function name; the lexicon reads this literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "list": list_account,
    "create": create_account,
    "delete": delete_account,
}
