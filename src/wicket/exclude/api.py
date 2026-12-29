"""The exclude api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``.

It edits ``excluded-lists.json`` in the mail root's ``mappings/``: no ``mail_account`` is
``"*"``, every account (owner, 2026-10-29); an account is a folder holding ``imap.json`` in
``~/.config/wicket/accounts``. Each edit is checked with the reader's own rule
(`exclusions.parse_excluded_lists`) before it is written, so a file this writes is one
``fetch`` and ``ingest`` accept. An account's entry goes under the key that already names
it, in whatever case the file writes it (`_key`), never beside it.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.errors import refusals, refusing, require_name
from wicket.exclusions import (
    EVERY_ACCOUNT,
    excluded_lists_path,
    normalize_list_id,
    parse_excluded_lists,
)
from wicket.log import set_process_account
from wicket.maps import Map, add_items, edit, read_map, remove_items

from .lib import rows
from .lib.results import CreateExclude, DeleteExclude, ListExclude

# `import wicket.env as env`: `env.require_mail_root` reads `env.MAIL_ROOT` when called, so
# a test's `monkeypatch.setattr(env, "MAIL_ROOT", ...)` reaches it.


def _path() -> Path:
    """excluded-lists.json under a mail root that exists (a locked vault refuses)."""
    return excluded_lists_path(env.require_mail_root())


def _account(mail_account: str | None) -> str:
    """The account a request names: ``"*"`` with no account or with ``"*"``, else the
    account, which is the process account (`env`)."""
    if mail_account is None or mail_account == EVERY_ACCOUNT:
        return EVERY_ACCOUNT
    require_name(mail_account, "the account")
    account = env.normalize_account(mail_account)
    set_process_account(account)
    return account


def _key(account: str, mapping: Map) -> str:
    """The key in ``mapping`` that already names ``account``, in any case or ``+tag``,
    else ``account``. Keys are one per account (`exclusions._one_key_per_account`).
    """
    return next(
        (key for key in mapping if env.normalize_account(key) == account), account
    )


def _check(mapping: Map, path: Path) -> None:
    """The reader's rule, against the accounts that exist now."""
    parse_excluded_lists(mapping, path, [p.name for p in env.account_dirs()])


@refusals
def create_exclude(
    list_: str, mail_account: str | None = None, apply: bool = False
) -> CreateExclude:
    """Exclude a mailing list, for every account, or for --mail-account alone; written
    only with ``apply``."""
    require_name(list_, "the List-Id")
    account, item = _account(mail_account), normalize_list_id(list_)
    with refusing():
        path = _path()
        key = _key(account, read_map(path))
        after = edit(path, lambda m: add_items(m, key, [item]), _check, apply=apply)
    return {
        "object": "exclusion",
        "account": key,
        "lists": after[key],
        "dry_run": not apply,
    }


@refusals
def delete_exclude(
    list_: str, mail_account: str | None = None, apply: bool = False
) -> DeleteExclude:
    """Stop excluding a mailing list, for every account, or for --mail-account alone;
    written only with ``apply``."""
    require_name(list_, "the List-Id")
    account, item = _account(mail_account), normalize_list_id(list_)
    with refusing():
        path = _path()
        key = _key(account, read_map(path))
        after = edit(path, lambda m: remove_items(m, key, [item]), _check, apply=apply)
    return {
        "object": "exclusion",
        "account": key,
        "lists": after.get(key, []),
        "dry_run": not apply,
    }


@refusals
def list_exclude() -> ListExclude:
    """List every excluded mailing list, by account (* is every account)."""
    with refusing():
        mapping = read_map(_path())
    return {"object": "list", "data": rows(mapping), "has_more": False}


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "create": create_exclude,
    "delete": delete_exclude,
    "list": list_exclude,
}
