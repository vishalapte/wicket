"""The routes api: the one place a request becomes a decision.

Every surface (this noun's cli, an MCP tool, a REST route) calls these functions and
nothing below them. Each verb is one function returning one result type from
``lib.results``, plain JSON. A request the api cannot run raises ``ApiError``. A verb
``racecar.surface`` adds arrives as a stub: its signature is the params the lexicon
declares for it, and what it computes, and the fields its result carries, are the
author's.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import wicket.env as env  # pylint: disable=consider-using-from-import
from wicket.domains import domain_routes_path, parse_domain_routes
from wicket.env import account_aliases_path, parse_account_aliases
from wicket.errors import ApiError, refusals, refusing, require_name
from wicket.maps import (
    Map,
    add_items,
    check_edit,
    read_map,
    remove_items,
    write_maps,
)

from .lib import row, rows
from .lib.results import CreateRoutes, DeleteRoutes, ListRoutes

# `import wicket.env as env`: `env.require_mail_root` and `env.MAIL_ROOT` are read when
# called, so a test's `monkeypatch.setattr(env, "MAIL_ROOT", ...)` reaches them.

Edit = Callable[[Map, str, list[str]], Map]


def _paths() -> tuple[Path, Path]:
    """(domain-routes.json, account-aliases.json) under a mail root that exists."""
    root = env.require_mail_root()
    return domain_routes_path(root), account_aliases_path(root)


def _change(
    mail_account: str,
    from_: list[str] | None,
    to: list[str] | None,
    edit: Edit,
    apply: bool,
) -> tuple[Map, Map]:
    """Apply ``edit`` to each file a flag names, check both, then with ``apply`` write both
    or neither. Without ``apply`` nothing is written.

    `--from` edits domain-routes.json and `--to` account-aliases.json. Each result is
    checked with its reader's own rule, so a domain or address already sent to another
    account, a bad domain or a bad account name refuses the whole command before any file is
    written. Naming neither flag refuses too.
    """
    if not from_ and not to:
        raise ApiError("name at least one --from domain or --to address")
    changes: dict[Path, Map] = {}
    with refusing():
        routes_path, accounts_path = _paths()
        routes, accounts = read_map(routes_path), read_map(accounts_path)
        if from_:
            before, routes = routes, edit(routes, mail_account, from_)
            check_edit(parse_domain_routes, before, routes, routes_path)
            changes[routes_path] = routes
        if to:
            known = env.known_accounts()
            before, accounts = accounts, edit(accounts, mail_account, to)
            check_edit(
                lambda m, p: parse_account_aliases(m, p, known),
                before,
                accounts,
                accounts_path,
            )
            changes[accounts_path] = accounts
    if apply:
        write_maps(changes)
    return routes, accounts


#: A route's kind, as ``create_routes`` takes it: the flag that names it.
ROUTE_KINDS = ("from", "to")


@refusals
def create_routes(  # pylint: disable=too-many-arguments
    mail_account: str,
    from_: list[str] | None = None,
    to: list[str] | None = None,
    apply: bool = False,
    *,
    kind: str | None = None,
    value: str | None = None,
) -> CreateRoutes:
    """Add sender domains and your addresses to an account's routes; written only with
    ``apply``.

    ``kind`` and ``value`` add one more: ``value`` as a sender domain (``from``) or one of
    your addresses (``to``). Any other kind is refused."""
    require_name(mail_account, "the account")
    if kind is not None:
        if kind not in ROUTE_KINDS:
            raise ApiError(f"the kind {kind!r} is neither from nor to")
        if not value:
            raise ApiError(f"a {kind} route needs a value")
        if kind == "from":
            from_ = [*(from_ or []), value]
        else:
            to = [*(to or []), value]
    return {
        **row(mail_account, *_change(mail_account, from_, to, add_items, apply)),
        "dry_run": not apply,
    }


@refusals
def delete_routes(
    mail_account: str,
    from_: list[str] | None = None,
    to: list[str] | None = None,
    apply: bool = False,
) -> DeleteRoutes:
    """Remove the named domains and addresses from an account's routes; refuses when none
    are named. Written only with ``apply``."""
    require_name(mail_account, "the account")
    return {
        **row(mail_account, *_change(mail_account, from_, to, remove_items, apply)),
        "dry_run": not apply,
    }


@refusals
def list_routes() -> ListRoutes:
    """List every account the routes name, with its sender domains and owner addresses."""
    with refusing():
        routes_path, accounts_path = _paths()
        routes, accounts = read_map(routes_path), read_map(accounts_path)
    return {"object": "list", "data": rows(routes, accounts), "has_more": False}


# CLI spelling -> the function it binds. A verb spelled like a keyword or a builtin
# (`import`, `list`) is a key here rather than a function name; the lexicon reads this
# literal to find each verb.
VERBS: dict[str, Callable[..., object]] = {
    "create": create_routes,
    "delete": delete_routes,
    "list": list_routes,
}
